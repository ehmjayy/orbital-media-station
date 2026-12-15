#!/usr/bin/env python3
"""Store the Cloudflare Tunnel token from the clipboard, without echoing it.

Why this exists in addition to set-cloudflare-tunnel-token.ps1: the Cloudflare
dashboard's copy button copies the whole `docker run ... --token <TOKEN>`
command, not just the token. This script extracts the token from that clipboard
text, validates it, and writes only `CLOUDFLARE_TUNNEL_TOKEN=<token>` into
.env.config (or .env.secrets with --target secret). Nothing is printed except a
character count, so the value never lands in terminal scrollback.

Usage:
    python scripts/set-cloudflare-tunnel-token.py            # .env.config
    python scripts/set-cloudflare-tunnel-token.py --target secret
    python scripts/set-cloudflare-tunnel-token.py --stdin    # type/paste token (hidden)

Safety:
    * refuses anything that is not a real tunnel token (JWT-ish, 100+ chars,
      starts with eyJ, no '*' mask characters, no whitespace);
    * rewrites exactly one key, keeps BOM and line endings, atomic replace;
    * prints only the key name, target file and token length.
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import sys

KEY = "CLOUDFLARE_TUNNEL_TOKEN"
TOKEN_RE = re.compile(r"eyJ[A-Za-z0-9._\-]{80,}")


def read_clipboard() -> str:
    try:
        import tkinter  # stdlib, ships with CPython on Windows

        root = tkinter.Tk()
        root.withdraw()
        try:
            return root.clipboard_get()
        finally:
            root.destroy()
    except Exception as exc:  # noqa: BLE001 - any failure means "use --stdin"
        sys.exit(f"Could not read the clipboard ({exc}). Re-run with --stdin.")


def extract_token(raw: str) -> str:
    raw = raw.strip()
    if "*" in raw:
        sys.exit("Clipboard holds a masked token (from the screenshot view). Use the dashboard copy button.")
    match = TOKEN_RE.search(raw)
    if not match:
        sys.exit(f"No tunnel token found in clipboard text ({len(raw)} characters). Expected something starting with eyJ.")
    token = match.group(0)
    if len(token) < 100:
        sys.exit(f"Token looks too short ({len(token)} characters); refusing to store it.")
    return token


def write_key(path: str, key: str, value: str) -> None:
    with open(path, "rb") as fh:
        raw = fh.read()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)

    replaced = False
    for i, line in enumerate(lines):
        if re.match(rf"^\s*{re.escape(key)}\s*=", line):
            lines[i] = f"{key}={value}"
            replaced = True

    if not replaced:
        while lines and lines[-1].strip() == "":
            lines.pop()
        lines += ["", "# Cloudflare Tunnel (advanced profile) - set by scripts/set-cloudflare-tunnel-token.py", f"{key}={value}", ""]

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as fh:
        fh.write(nl.join(lines))
    os.replace(tmp, path)


def main() -> int:
    ap = argparse.ArgumentParser(description="Store CLOUDFLARE_TUNNEL_TOKEN from the clipboard.")
    ap.add_argument("--target", choices=("config", "secret"), default="config")
    ap.add_argument("--stdin", action="store_true", help="read the token from a hidden prompt instead of the clipboard")
    ap.add_argument("--env-file", help="explicit env file path")
    args = ap.parse_args()

    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_file = args.env_file or os.path.join(repo, ".env.secrets" if args.target == "secret" else ".env.config")
    if not os.path.exists(env_file):
        sys.exit(f"Missing {env_file}")
    if not os.path.exists(os.path.join(repo, ".gitignore")) or not re.search(
        r"^\*\*/\*\.env\*", open(os.path.join(repo, ".gitignore"), encoding="utf-8").read(), re.M
    ):
        sys.exit("Refusing to write: .env files do not look gitignored.")

    raw = getpass.getpass("Paste the tunnel token (hidden), then Enter: ") if args.stdin else read_clipboard()
    token = extract_token(raw)
    write_key(env_file, KEY, token)
    print(f"Saved {KEY} to {os.path.basename(env_file)} ({len(token)} characters). Value not shown.")
    print("Next: make tunnel-up")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
