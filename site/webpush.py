"""Minimal RFC 8291 (aes128gcm) + RFC 8292 (VAPID) Web Push helper.

Depends only on Python stdlib + `cryptography` (Alpine `py3-cryptography`),
avoiding pip installs or heavy HTTP/ECE dependency trees in the `site` image.

CLI:
    python3 /site/webpush.py --generate
"""

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

RECORD_SIZE = 4096
MAX_PAYLOAD_BYTES = RECORD_SIZE - 16 - 1  # AES-GCM tag + 0x02 delimiter
MAX_ENDPOINT_LEN = 2048
USER_AGENT = "StackSiteWebPush/1.0"


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    if not isinstance(text, str) or not text:
        raise ValueError("Empty base64url value")
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _hkdf_extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt, ikm, hashlib.sha256).digest()


def _hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    if length > 32:
        raise ValueError("HKDF output length > 32 unsupported")
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]


def generate_vapid_keypair():
    """Generate a new P-256 VAPID key pair in standard base64url raw format."""
    priv = ec.generate_private_key(ec.SECP256R1())
    priv_bytes = priv.private_numbers().private_value.to_bytes(32, "big")
    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return _b64u_encode(pub_bytes), _b64u_encode(priv_bytes)


def load_vapid_config():
    """Return (public_key_b64, private_key_obj, subject) or None if unset/invalid."""
    pub_b64 = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    priv_b64 = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    subject = os.environ.get("VAPID_SUBJECT", "").strip()
    if not pub_b64 or not priv_b64 or not subject:
        return None
    if not (subject.startswith("https://") or subject.startswith("mailto:")):
        sys.stderr.write("webpush: VAPID_SUBJECT must start with https:// or mailto:\n")
        return None
    try:
        pub_bytes = _b64u_decode(pub_b64)
        if len(pub_bytes) != 65 or pub_bytes[0] != 0x04:
            raise ValueError("VAPID_PUBLIC_KEY must be 65-byte uncompressed P-256 point")
        expected_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub_bytes)

        priv_bytes = _b64u_decode(priv_b64)
        if len(priv_bytes) != 32:
            raise ValueError("VAPID_PRIVATE_KEY must be 32-byte raw P-256 scalar")
        priv_val = int.from_bytes(priv_bytes, "big")
        priv_key = ec.derive_private_key(priv_val, ec.SECP256R1())

        derived_pub = priv_key.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        expected_bytes = expected_pub.public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        if not hmac.compare_digest(derived_pub, expected_bytes):
            raise ValueError("VAPID_PUBLIC_KEY does not match VAPID_PRIVATE_KEY")
    except Exception as exc:
        sys.stderr.write(f"webpush: invalid VAPID configuration: {exc}\n")
        return None
    return pub_b64, priv_key, subject


def validate_endpoint(endpoint: str) -> str:
    """Validate that a push subscription endpoint is a public HTTPS URL."""
    if not isinstance(endpoint, str):
        raise ValueError("Endpoint must be a string")
    endpoint = endpoint.strip()
    if not endpoint or len(endpoint) > MAX_ENDPOINT_LEN:
        raise ValueError("Endpoint missing or too long")
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme != "https":
        raise ValueError("Endpoint must use https://")
    if parsed.username or parsed.password:
        raise ValueError("Endpoint must not include credentials")
    host = (parsed.hostname or "").strip().lower()
    if not host or "." not in host:
        raise ValueError("Endpoint host is invalid")
    if host.endswith((".local", ".internal", ".invalid", ".localhost")):
        raise ValueError("Endpoint host is not permitted")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("IP literal endpoints are not permitted")
    return endpoint


def validate_subscription(raw) -> dict:
    """Validate and normalize a PushSubscription JSON object."""
    if not isinstance(raw, dict):
        raise ValueError("Subscription must be a JSON object")
    endpoint = validate_endpoint(raw.get("endpoint", ""))
    keys = raw.get("keys")
    if not isinstance(keys, dict):
        raise ValueError("Subscription keys must be an object")
    p256dh = keys.get("p256dh", "")
    auth = keys.get("auth", "")
    if not isinstance(p256dh, str) or not isinstance(auth, str):
        raise ValueError("Subscription keys must be strings")
    try:
        pub_bytes = _b64u_decode(p256dh)
        auth_bytes = _b64u_decode(auth)
    except Exception as exc:
        raise ValueError("Subscription keys are not valid base64url") from exc
    if len(pub_bytes) != 65 or pub_bytes[0] != 0x04:
        raise ValueError("p256dh key must be a 65-byte uncompressed P-256 point")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub_bytes)
    except Exception as exc:
        raise ValueError("p256dh is not a valid P-256 public key") from exc
    if len(auth_bytes) != 16:
        raise ValueError("auth secret must be 16 bytes")
    return {
        "endpoint": endpoint,
        "keys": {
            "p256dh": _b64u_encode(pub_bytes),
            "auth": _b64u_encode(auth_bytes),
        },
    }


def encrypt_payload(payload_bytes: bytes, p256dh_b64: str, auth_b64: str) -> bytes:
    """Encrypt payload using RFC 8291 (aes128gcm content encoding)."""
    if len(payload_bytes) > MAX_PAYLOAD_BYTES:
        raise ValueError(f"Payload exceeds {MAX_PAYLOAD_BYTES} bytes")
    ua_pub_bytes = _b64u_decode(p256dh_b64)
    auth_secret = _b64u_decode(auth_b64)
    ua_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_bytes)

    as_priv = ec.generate_private_key(ec.SECP256R1())
    as_pub_bytes = as_priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    salt = os.urandom(16)
    ecdh_secret = as_priv.exchange(ec.ECDH(), ua_pub)

    # RFC 8291 Section 3.4 key derivation
    prk_key = _hkdf_extract(auth_secret, ecdh_secret)
    key_info = b"WebPush: info\x00" + ua_pub_bytes + as_pub_bytes
    ikm = _hkdf_expand(prk_key, key_info, 32)

    # RFC 8188 content encryption key & nonce derivation
    prk = _hkdf_extract(salt, ikm)
    cek = _hkdf_expand(prk, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf_expand(prk, b"Content-Encoding: nonce\x00", 12)

    padded = payload_bytes + b"\x02"
    ciphertext = AESGCM(cek).encrypt(nonce, padded, None)
    header = salt + struct.pack("!I", RECORD_SIZE) + bytes([len(as_pub_bytes)]) + as_pub_bytes
    return header + ciphertext


def build_vapid_header(endpoint: str, public_key_b64: str, private_key, subject: str, ttl_sec: int = 12 * 3600) -> str:
    """Build RFC 8292 Authorization header value (`vapid t=<jwt>, k=<pub>`)."""
    parsed = urllib.parse.urlparse(endpoint)
    aud = f"{parsed.scheme}://{parsed.netloc}"
    header = _b64u_encode(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode("utf-8"))
    claims = {
        "aud": aud,
        "exp": int(time.time()) + ttl_sec,
        "sub": subject,
    }
    payload = _b64u_encode(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    der_sig = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    token = f"{header}.{payload}.{_b64u_encode(raw_sig)}"
    return f"vapid t={token}, k={public_key_b64}"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def send_push(subscription: dict, payload_obj: dict, vapid_config, timeout: float = 10.0):
    """Send one encrypted Web Push message.

    Returns (outcome, detail) where outcome is one of:
      - "ok":   accepted by push service (HTTP 2xx)
      - "gone": subscription expired/invalid (HTTP 404 or 410) — safe to prune
      - "err":  transient or unexpected failure
    """
    pub_b64, priv_key, subject = vapid_config
    endpoint = validate_endpoint(subscription["endpoint"])
    payload_bytes = json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    body = encrypt_payload(payload_bytes, subscription["keys"]["p256dh"], subscription["keys"]["auth"])
    auth_header = build_vapid_header(endpoint, pub_b64, priv_key, subject)

    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Authorization": auth_header,
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": "86400",
            "Urgency": "normal",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            status = resp.status
        if 200 <= status < 300:
            return "ok", status
        return "err", f"HTTP {status}"
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            return "gone", exc.code
        return "err", f"HTTP {exc.code}"
    except Exception as exc:
        return "err", str(exc)[:120]


if __name__ == "__main__":
    if "--generate" in sys.argv[1:]:
        pub, priv = generate_vapid_keypair()
        print(f"VAPID_PUBLIC_KEY={pub}")
        print(f"VAPID_PRIVATE_KEY={priv}")
        sys.exit(0)
    print("Usage: python3 webpush.py --generate", file=sys.stderr)
    sys.exit(2)
