#!/usr/bin/env python3
"""Unit tests for Phase 6 Cloudflare Edge IaC reconciler (stdlib only)."""
from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cf_edge = _load_module("cloudflare_edge", REPO_ROOT / "scripts" / "cloudflare-edge.py")
bootstrap = _load_module("bootstrap", REPO_ROOT / "scripts" / "bootstrap.py")


class FakeCloudflareClient:
    """In-memory mock of Cloudflare API v4 Tunnel, DNS, and Access endpoints."""

    def __init__(self, *, reusable_policies: bool = True) -> None:
        self.reusable_policies = reusable_policies
        self.calls: list[tuple[str, str]] = []
        self.tunnel_ingress: list[dict[str, Any]] = [
            {"hostname": "cooperstation.stream", "service": "http://site:8080", "originRequest": {}},
            {"service": "http_status:404"},
        ]
        self.dns_records: list[dict[str, Any]] = []
        self.idps: list[dict[str, Any]] = [
            {"id": "idp-google-1", "name": "Google", "type": "google"},
        ]
        self.reusable_pols: list[dict[str, Any]] = []
        self.apps: list[dict[str, Any]] = []
        self.app_policies: dict[str, list[dict[str, Any]]] = {}
        self._next_id = 1

    def _alloc(self, prefix: str) -> str:
        val = f"{prefix}-{self._next_id}"
        self._next_id += 1
        return val

    def get(self, path: str, *, query: dict[str, Any] | None = None) -> Any:
        self.calls.append(("GET", path))
        if path.endswith("/configurations"):
            return {"config": {"ingress": list(self.tunnel_ingress)}}
        if path.endswith("/access/organizations"):
            return {"auth_domain": "summer-wood-3429.cloudflareaccess.com"}
        raise AssertionError(f"Unexpected GET {path}")

    def get_paginated(self, path: str, *, query: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        self.calls.append(("GET", path))
        if path.endswith("/dns_records"):
            return [dict(r) for r in self.dns_records]
        if path.endswith("/access/identity_providers"):
            return [dict(p) for p in self.idps]
        if path.endswith("/access/policies"):
            if not self.reusable_policies:
                raise cf_edge.CloudflareEdgeError("reusable policies disabled")
            return [dict(p) for p in self.reusable_pols]
        if path.endswith("/access/apps"):
            return [dict(a) for a in self.apps]
        if "/access/apps/" in path and path.endswith("/policies"):
            app_id = path.split("/access/apps/", 1)[1].split("/", 1)[0]
            return [dict(p) for p in self.app_policies.get(app_id, [])]
        raise AssertionError(f"Unexpected paginated GET {path}")

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, path))
        if method == "PUT" and path.endswith("/configurations"):
            self.tunnel_ingress = list((payload or {}).get("config", {}).get("ingress", []))
            return {"success": True, "result": {"config": {"ingress": self.tunnel_ingress}}}
        if method == "POST" and path.endswith("/dns_records"):
            rec = dict(payload or {}, id=self._alloc("dns"))
            self.dns_records.append(rec)
            return {"success": True, "result": rec}
        if method == "PATCH" and "/dns_records/" in path:
            rid = path.rsplit("/", 1)[-1]
            for rec in self.dns_records:
                if rec["id"] == rid:
                    rec.update(payload or {})
                    return {"success": True, "result": rec}
            raise AssertionError(f"Unknown DNS id {rid}")
        if method == "POST" and path.endswith("/access/policies"):
            pol = dict(payload or {}, id=self._alloc("pol"), reusable=True)
            self.reusable_pols.append(pol)
            return {"success": True, "result": pol}
        if method == "PUT" and "/access/policies/" in path:
            pid = path.rsplit("/", 1)[-1]
            for pol in self.reusable_pols:
                if pol["id"] == pid:
                    pol.update(payload or {})
                    return {"success": True, "result": pol}
            raise AssertionError(f"Unknown policy id {pid}")
        if method == "POST" and path.endswith("/access/apps"):
            app = dict(payload or {}, id=self._alloc("app"))
            self.apps.append(app)
            return {"success": True, "result": app}
        if method == "PUT" and "/access/apps/" in path and not path.endswith("/policies"):
            aid = path.rsplit("/", 1)[-1]
            for app in self.apps:
                if app["id"] == aid:
                    app.update(payload or {})
                    return {"success": True, "result": app}
            raise AssertionError(f"Unknown app id {aid}")
        if method == "POST" and "/access/apps/" in path and path.endswith("/policies"):
            app_id = path.split("/access/apps/", 1)[1].split("/", 1)[0]
            pol = dict(payload or {}, id=self._alloc("apppol"), reusable=False)
            self.app_policies.setdefault(app_id, []).append(pol)
            return {"success": True, "result": pol}
        if method == "PUT" and "/access/apps/" in path and "/policies/" in path:
            parts = path.split("/access/apps/", 1)[1].split("/")
            app_id, pid = parts[0], parts[2]
            for pol in self.app_policies.get(app_id, []):
                if pol["id"] == pid:
                    pol.update(payload or {})
                    return {"success": True, "result": pol}
            raise AssertionError(f"Unknown app policy {app_id}/{pid}")
        raise AssertionError(f"Unexpected {method} {path}")


class Phase6EdgeTests(unittest.TestCase):
    def test_repo_manifest_and_reference_parity(self) -> None:
        manifest_path = REPO_ROOT / "cloudflare-edge.yml"
        ref_path = REPO_ROOT / "site" / "tunnel" / "config.yml"
        env = {
            "DOMAIN": "example.com",
            "PUBLIC_SITE_HOST": "example.com",
            "PUBLIC_ADMIN_HOST": "admin.example.com",
            "PUBLIC_OVERSEERR_HOST": "overseerr.example.com",
            "PLEX_FRIENDLY_NAME": "Test Station",
            "CLOUDFLARE_TUNNEL_NAME": "test-station",
        }
        manifest = cf_edge.validate_manifest(
            cf_edge.expand_env_vars(cf_edge.parse_yaml(manifest_path.read_text(encoding="utf-8")), env)
        )

        self.assertEqual(len(manifest["routes"]), 11)
        public = [r["hostname"] for r in manifest["routes"] if not r["access"]]
        gated = [r["hostname"] for r in manifest["routes"] if r["access"]]
        self.assertEqual(
            set(public),
            {"example.com", "www.example.com", "overseerr.example.com"},
        )
        self.assertEqual(len(gated), 8)
        for h in ("example.com", "www.example.com", "admin.example.com"):
            route = next(r for r in manifest["routes"] if r["hostname"] == h)
            self.assertEqual(route.get("http_host_header"), h)

        self.assertEqual(cf_edge.check_reference_tunnel_config(manifest, ref_path, env=env), [])

    def test_rejects_plex_route(self) -> None:
        bad = {
            "tunnel": {"name": "t", "account_id_env": "A", "tunnel_id_env": "T", "zone_id_env": "Z"},
            "access": {"team_domain_env": "TD", "allow_email_env": "E"},
            "routes": [{"hostname": "plex.cooperstation.stream", "service": "http://plex:32400", "access": False}],
        }
        with self.assertRaises(cf_edge.CloudflareEdgeError):
            cf_edge.validate_manifest(bad)

    def test_decode_tunnel_token_ids_and_mismatch(self) -> None:
        payload = json.dumps({"a": "acct123", "t": "tun456", "s": "supersecret"}).encode("utf-8")
        token = base64.b64encode(payload).decode("ascii")
        self.assertEqual(cf_edge.decode_tunnel_token_ids(token), ("acct123", "tun456"))

        manifest = cf_edge.validate_manifest(
            cf_edge.parse_yaml((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8"))
        )
        env = {
            "CLOUDFLARE_ACCOUNT_ID": "wrong-acct",
            "CLOUDFLARE_TUNNEL_ID": "tun456",
            "CLOUDFLARE_ZONE_ID": "zone789",
            "CLOUDFLARE_ACCESS_TEAM_DOMAIN": "summer-wood-3429",
            "CLOUDFLARE_TUNNEL_TOKEN": token,
        }
        with self.assertRaises(cf_edge.CloudflareEdgeError) as ctx:
            cf_edge.resolve_ids(manifest, env)
        self.assertNotIn("supersecret", str(ctx.exception))

    def test_plan_apply_idempotent_reusable_and_secret_safe(self) -> None:
        manifest = cf_edge.validate_manifest(
            cf_edge.parse_yaml((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8"))
        )
        ids = {
            "account_id": "acct123",
            "zone_id": "zone789",
            "tunnel_id": "tun456",
            "team_domain": "summer-wood-3429.cloudflareaccess.com",
        }
        allow_email = "secret-admin@example.com"
        client = FakeCloudflareClient(reusable_policies=True)

        plan_logs: list[str] = []
        plan_res = cf_edge.reconcile_edge(manifest, ids, allow_email, client, apply=False, log=plan_logs.append)
        self.assertGreater(len(plan_res["changes"]), 15)
        self.assertFalse(any(m in ("PUT", "POST", "PATCH") for m, _ in client.calls))
        self.assertNotIn(allow_email, "\n".join(plan_logs))

        apply_logs: list[str] = []
        apply_res = cf_edge.reconcile_edge(manifest, ids, allow_email, client, apply=True, log=apply_logs.append)
        self.assertEqual(len(apply_res["changes"]), len(plan_res["changes"]))
        self.assertNotIn(allow_email, "\n".join(apply_logs))
        self.assertEqual(len(client.dns_records), 11)
        self.assertEqual(len(client.apps), 8)
        self.assertEqual(len(client.reusable_pols), 1)

        # Second plan must be a zero-diff no-op.
        second_logs: list[str] = []
        second_res = cf_edge.reconcile_edge(manifest, ids, allow_email, client, apply=False, log=second_logs.append)
        self.assertEqual(second_res["changes"], [])

    def test_app_scoped_policy_fallback_and_non_destructive_warnings(self) -> None:
        manifest = cf_edge.validate_manifest(
            cf_edge.parse_yaml((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8"))
        )
        ids = {
            "account_id": "acct123",
            "zone_id": "zone789",
            "tunnel_id": "tun456",
            "team_domain": "summer-wood-3429.cloudflareaccess.com",
        }
        client = FakeCloudflareClient(reusable_policies=False)
        client.dns_records.append(
            {"id": "dns-extra", "type": "CNAME", "name": "old.cooperstation.stream", "content": "other.cfargotunnel.com", "proxied": True}
        )
        client.apps.append({"id": "app-extra", "name": "Legacy", "domain": "legacy.cooperstation.stream"})

        logs: list[str] = []
        cf_edge.reconcile_edge(manifest, ids, "admin@example.com", client, apply=True, log=logs.append)
        second = cf_edge.reconcile_edge(manifest, ids, "admin@example.com", client, apply=False, log=logs.append)
        self.assertEqual(second["changes"], [])
        self.assertEqual(len(second["warnings"]), 2)
        self.assertTrue(any(r["id"] == "dns-extra" for r in client.dns_records))
        self.assertTrue(any(a["id"] == "app-extra" for a in client.apps))

    def test_blocks_public_route_with_access_app(self) -> None:
        env = {"DOMAIN": "cooperstation.stream", "PLEX_FRIENDLY_NAME": "Cooper Station"}
        manifest = cf_edge.validate_manifest(
            cf_edge.expand_env_vars(cf_edge.parse_yaml((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8")), env)
        )
        ids = {
            "account_id": "acct123",
            "zone_id": "zone789",
            "tunnel_id": "tun456",
            "team_domain": "summer-wood-3429.cloudflareaccess.com",
        }
        client = FakeCloudflareClient()
        client.apps.append({"id": "app-bad", "name": "Oops", "domain": "overseerr.cooperstation.stream"})
        with self.assertRaises(cf_edge.CloudflareEdgeError):
            cf_edge.reconcile_edge(manifest, ids, "admin@example.com", client, apply=False, log=lambda _: None)

    def test_verify_public_baseline(self) -> None:
        env = {"DOMAIN": "cooperstation.stream", "PLEX_FRIENDLY_NAME": "Cooper Station"}
        manifest = cf_edge.validate_manifest(
            cf_edge.expand_env_vars(cf_edge.parse_yaml((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8")), env)
        )
        team = "summer-wood-3429.cloudflareaccess.com"

        def ok_probe(url: str):
            if url == "https://cooperstation.stream/":
                return 200, {}
            if url == "https://cooperstation.stream/admin.html":
                return 404, {}
            if url == "https://www.cooperstation.stream/":
                return 301, {"location": "https://cooperstation.stream/"}
            if url == "https://overseerr.cooperstation.stream/":
                return 307, {"location": "/login"}
            host = url.removeprefix("https://").rstrip("/")
            return 302, {"location": f"https://{team}/cdn-cgi/access/login/{host}?kid=123"}

        self.assertEqual(cf_edge.verify_public_baseline(manifest, team, probe_fn=ok_probe, log=lambda _: None), [])

        def broken_probe(url: str):
            if url == "https://radarr.cooperstation.stream/":
                return 200, {}
            return ok_probe(url)

        fails = cf_edge.verify_public_baseline(manifest, team, probe_fn=broken_probe, log=lambda _: None)
        self.assertEqual(len(fails), 1)
        self.assertIn("radarr.cooperstation.stream", fails[0])

    def test_bootstrap_step_edge_apply_skips_when_unset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "scripts").mkdir()
            (repo / "scripts" / "cloudflare-edge.py").write_text("# stub\n", encoding="utf-8")
            (repo / ".env.secrets").write_text("CLOUDFLARE_TUNNEL_TOKEN=abc\n", encoding="utf-8")
            buf = io.StringIO()
            with mock.patch.dict("os.environ", {"CLOUDFLARE_API_TOKEN": "", "CLOUDFLARE_ACCESS_ALLOW_EMAIL": ""}):
                with contextlib.redirect_stdout(buf):
                    bootstrap.step_edge_apply(repo_root=repo, dry_run=True, no_tunnel=False)
            self.assertIn("[skip]", buf.getvalue())

    def test_filter_manifest_for_env_when_site_disabled(self) -> None:
        env = {"DOMAIN": "cooperstation.stream", "PLEX_FRIENDLY_NAME": "Cooper Station"}
        raw_manifest = cf_edge.validate_manifest(
            cf_edge.expand_env_vars(cf_edge.parse_yaml((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8")), env)
        )
        enabled_manifest = cf_edge.filter_manifest_for_env(raw_manifest, {"SITE_ENABLED": "true"})
        self.assertEqual(len(enabled_manifest["routes"]), 11)

        disabled_manifest = cf_edge.filter_manifest_for_env(raw_manifest, {"SITE_ENABLED": "false"})
        self.assertEqual(len(disabled_manifest["routes"]), 8)
        disabled_hosts = {r["hostname"] for r in disabled_manifest["routes"]}
        self.assertNotIn("cooperstation.stream", disabled_hosts)
        self.assertNotIn("www.cooperstation.stream", disabled_hosts)
        self.assertNotIn("admin.cooperstation.stream", disabled_hosts)
        self.assertIn("overseerr.cooperstation.stream", disabled_hosts)

        team = "summer-wood-3429.cloudflareaccess.com"

        def ok_probe(url: str):
            if url == "https://overseerr.cooperstation.stream/":
                return 307, {"location": "/login"}
            host = url.removeprefix("https://").rstrip("/")
            return 302, {"location": f"https://{team}/cdn-cgi/access/login/{host}?kid=123"}

        self.assertEqual(cf_edge.verify_public_baseline(disabled_manifest, team, probe_fn=ok_probe, log=lambda _: None), [])


if __name__ == "__main__":
    unittest.main()
