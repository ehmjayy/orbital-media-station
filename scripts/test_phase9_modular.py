#!/usr/bin/env python3
"""Unit tests for Phase 9 (P8) modular & optional service selection (stdlib only)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bootstrap = _load_module("bootstrap", REPO_ROOT / "scripts" / "bootstrap.py")
bazarr_apply = _load_module("bazarr_apply", REPO_ROOT / "scripts" / "bazarr-apply.py")
overseerr_apply = _load_module("overseerr_apply", REPO_ROOT / "scripts" / "overseerr-apply.py")
maintainerr_apply = _load_module("maintainerr_apply", REPO_ROOT / "scripts" / "maintainerr-apply.py")
cf_edge = _load_module("cloudflare_edge", REPO_ROOT / "scripts" / "cloudflare-edge.py")
log_api = _load_module("log_api", REPO_ROOT / "site" / "log_api.py")
test_phase4 = _load_module("test_phase4", REPO_ROOT / "scripts" / "test_phase4.py")
test_phase5 = _load_module("test_phase5", REPO_ROOT / "scripts" / "test_phase5.py")


def _all_disabled_cfg(**overrides: str) -> dict[str, str]:
    cfg = {var: "false" for _, var, _ in bootstrap.SERVICE_TOGGLE_VARS}
    cfg.update(overrides)
    return cfg


class ModularBootstrapTests(unittest.TestCase):
    def test_dependency_validation_rejects_broken_sets(self) -> None:
        bad_cases = [
            {"plex", "qbittorrent"},
            {"plex", "bazarr"},
            {"overseerr"},
            {"maintainerr", "plex"},
            {"maintainerr", "radarr"},
            {"plex", "site"},
        ]
        for enabled in bad_cases:
            with self.assertRaises(bootstrap.BootstrapError, msg=f"Expected failure for {enabled}"):
                bootstrap.validate_service_dependencies(enabled)

        # Valid partial topologies
        self.assertEqual(bootstrap.validate_service_dependencies({"plex"}), [])
        self.assertEqual(bootstrap.validate_service_dependencies({"plex", "radarr", "bazarr", "vpn", "qbittorrent", "prowlarr"}), [])
        warns = bootstrap.validate_service_dependencies({"plex", "site", "npm"})
        self.assertTrue(any("Access" in w for w in warns))

    def test_validate_env_lan_only_plex_subset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            cfg = _all_disabled_cfg(
                PLEX_ENABLED="true",
                PUID="1000",
                PGID="1000",
                TZ="America/Denver",
                CONFIG_ROOT=(repo / "config").as_posix(),
                MEDIA_ROOT=(repo / "media").as_posix(),
                PLEX_FRIENDLY_NAME="Test Plex",
                PLEX_LAN_URL="http://192.168.1.50:32400",
                PLEX_SCAN_INTERVAL="3600",
            )
            (repo / ".env.config").write_text("\n".join(f"{k}={v}" for k, v in cfg.items()) + "\n", encoding="utf-8")
            (repo / ".env.secrets").write_text("PLEX_CLAIM=claim-abc123\n", encoding="utf-8")

            fake_proc = mock.Mock(returncode=0, stdout="", stderr="")
            with mock.patch.object(bootstrap, "run_cmd", return_value=fake_proc) as run_mock:
                enabled = bootstrap.validate_env_python(repo)
            self.assertEqual(enabled, {"plex"})
            called_cmd = run_mock.call_args[0][0]
            self.assertIn("--profile", called_cmd)
            self.assertIn("plex", called_cmd)
            self.assertNotIn("cloudflared", called_cmd)

    def test_init_secrets_and_prereqs_scoped_to_enabled_services(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            cfg = _all_disabled_cfg(
                PLEX_ENABLED="true",
                RADARR_ENABLED="true",
                PUID="1000",
                PGID="1000",
                TZ="America/Denver",
                CONFIG_ROOT=(repo / "config").as_posix(),
                MEDIA_ROOT=(repo / "media").as_posix(),
                DOWNLOAD_ROOT=(repo / "media" / "downloads").as_posix(),
            )
            (repo / ".env.config").write_text("\n".join(f"{k}={v}" for k, v in cfg.items()) + "\n", encoding="utf-8")
            (repo / ".env.secrets").write_text(
                "RADARR_API_KEY=your_radarr_api_key_here\n"
                "RADARR_AUTH_USERNAME=your_radarr_auth_username_here\n"
                "RADARR_AUTH_PASSWORD=your_radarr_auth_password_here\n"
                "SONARR_API_KEY=your_sonarr_api_key_here\n",
                encoding="utf-8",
            )

            with contextlib.redirect_stdout(io.StringIO()):
                rc = bootstrap.cmd_init_secrets(repo_root=repo, dry_run=False)
            self.assertEqual(rc, 0)
            sec_parsed = bootstrap.parse_env_file(repo / ".env.secrets")
            self.assertFalse(bootstrap.is_placeholder(sec_parsed["RADARR_API_KEY"]))
            self.assertEqual(sec_parsed["SONARR_API_KEY"], "your_sonarr_api_key_here")

            with mock.patch.object(bootstrap, "run_cmd", return_value=mock.Mock(returncode=0)):
                with contextlib.redirect_stdout(io.StringIO()):
                    bootstrap.step_prereqs(repo_root=repo, dry_run=False)

            self.assertTrue((repo / "config" / "plex").is_dir())
            self.assertTrue((repo / "config" / "radarr" / "config.xml").is_file())
            self.assertFalse((repo / "config" / "sonarr").exists())
            self.assertFalse((repo / "config" / "tdarr").exists())
            self.assertFalse((repo / "config" / "sportarr").exists())
            self.assertFalse((repo / "config" / "autobrr").exists())
            self.assertFalse((repo / "config" / "bazarr").exists())

    def test_cmd_drift_skips_disabled_services(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            cfg = _all_disabled_cfg(
                PLEX_ENABLED="true",
                PUID="1000",
                PGID="1000",
                TZ="UTC",
                CONFIG_ROOT=(repo / "config").as_posix(),
                MEDIA_ROOT=(repo / "media").as_posix(),
                PLEX_FRIENDLY_NAME="Plex Only",
                PLEX_LAN_URL="http://127.0.0.1:32400",
                PLEX_SCAN_INTERVAL="3600",
            )
            (repo / ".env.config").write_text("\n".join(f"{k}={v}" for k, v in cfg.items()) + "\n", encoding="utf-8")
            (repo / ".env.secrets").write_text("PLEX_CLAIM=claim-xyz\n", encoding="utf-8")

            buf = io.StringIO()
            with (
                mock.patch.object(bootstrap, "cmd_doctor", return_value=0),
                mock.patch.object(bootstrap, "step_env_check", return_value=None),
                mock.patch.object(bootstrap, "check_secrets_parity", return_value=(0, [])),
                mock.patch.object(bootstrap, "_run_subprocess_check", return_value=(0, [])) as sub_mock,
                mock.patch.object(bootstrap, "audit_plex_unmanaged", return_value=[]),
                contextlib.redirect_stdout(buf),
            ):
                rc = bootstrap.cmd_drift(repo_root=repo, json_output=True)
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            by_step = {item["step"]: item for item in payload["checks"]}
            self.assertEqual(by_step["tunnel-check"]["note"], "skipped (cloudflared disabled)")
            self.assertEqual(by_step["buildarr"]["note"], "skipped (disabled)")
            self.assertEqual(by_step["edge"]["note"], "skipped (cloudflared disabled)")
            self.assertEqual(sub_mock.call_count, 1)  # only plex ran


class ModularAppliersTests(unittest.TestCase):
    def test_bazarr_radarr_only_and_disabled_both(self) -> None:
        posts: list[list[tuple[str, str]]] = []

        def fake_post(url: str, api_key: str, fields: list[tuple[str, str]]) -> None:
            posts.append(fields)

        def fake_get(url: str, api_key: str):
            if url.endswith("/system/languages/profiles"):
                return [{"profileId": 1, "name": "English"}]
            if url.endswith("/badges"):
                return {"radarr_signalr": "LIVE"}
            if url.endswith("/system/settings"):
                return {"general": {"enabled_integrations": ["radarr"], "enabled_providers": ["embeddedsubtitles"]}}
            return {}

        env = {
            "RADARR_ENABLED": "true",
            "SONARR_ENABLED": "false",
            "BAZARR_API_KEY": "b" * 32,
            "RADARR_API_KEY": "r" * 32,
        }
        with mock.patch.object(bazarr_apply, "_api_post_form", side_effect=fake_post):
            with mock.patch.object(bazarr_apply, "_api_get", side_effect=fake_get):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = bazarr_apply.apply_bazarr(
                        env=env,
                        bazarr_url="http://localhost:6767",
                        profile="English",
                        langs="en",
                    )
        self.assertEqual(rc, 0)
        integrations = [v for k, v in posts[0] if k == "settings-general-enabled_integrations"]
        self.assertEqual(integrations, ["radarr"])
        self.assertIn(("settings-general-use_sonarr", "false"), posts[0])

        # Both disabled fails cleanly
        with contextlib.redirect_stderr(io.StringIO()):
            rc_err = bazarr_apply.apply_bazarr(
                env={"RADARR_ENABLED": "false", "SONARR_ENABLED": "false", "BAZARR_API_KEY": "b" * 32},
                bazarr_url="http://localhost:6767",
                profile="English",
                langs="en",
            )
        self.assertEqual(rc_err, 1)

    def test_overseerr_radarr_only_lan_mode(self) -> None:
        client = test_phase4.FakeOverseerrClient("http://localhost:5055", "ov-secret-api-key")
        client.sonarr = []
        client.plex["libraries"] = [{"id": "1", "name": "Movies", "enabled": True, "type": "movie"}]
        env = {
            "RADARR_ENABLED": "true",
            "SONARR_ENABLED": "false",
            "CLOUDFLARED_ENABLED": "false",
            "PLEX_FRIENDLY_NAME": "Cooper Station",
            "RADARR_API_KEY": "r" * 32,
        }
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            settings_path.write_text(json.dumps({"main": {"apiKey": "ov-secret-api-key"}}), encoding="utf-8")
            with mock.patch.object(overseerr_apply, "_probe_status", return_value=True):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = overseerr_apply.apply_overseerr(
                        repo_root=Path(tmp),
                        env=env,
                        url="http://localhost:5055",
                        settings_file=settings_path,
                        dry_run=False,
                        client_factory=lambda u, k: client,
                    )
        self.assertEqual(rc, 0)
        self.assertEqual(client.sonarr, [])
        self.assertEqual(len(client.radarr), 1)
        self.assertEqual(client.main["applicationUrl"], "https://old.example.com")

    def test_maintainerr_radarr_only_without_overseerr(self) -> None:
        client = test_phase5.FakeMaintainerrClient("http://127.0.0.1:6246")
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "missing_overseerr.json"
            env = {
                "RADARR_ENABLED": "true",
                "SONARR_ENABLED": "false",
                "OVERSEERR_ENABLED": "false",
                "CLOUDFLARED_ENABLED": "false",
                "PLEX_ADMIN_TOKEN": "plex-secret-token-value",
                "RADARR_API_KEY": "radarr-secret-key-value",
            }
            with mock.patch.object(maintainerr_apply, "_probe_status", return_value={"status": 1}):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = maintainerr_apply.apply_maintainerr(
                        repo_root=REPO_ROOT,
                        env=env,
                        url="http://127.0.0.1:6246",
                        config_yml=REPO_ROOT / "maintainerr.yml",
                        settings_file=settings_file,
                        dry_run=False,
                        client_factory=lambda _u: client,
                    )
        self.assertEqual(rc, 0)
        self.assertEqual(client.settings["applicationUrl"], "localhost")
        self.assertEqual(len(client.radarr), 1)
        self.assertEqual(len(client.sonarr), 0)
        self.assertEqual(len(client.rule_groups), 1)
        self.assertEqual(client.rule_groups[0]["name"], "Leaving Soon - Unwatched Movies")
        self.assertFalse(client.rule_groups[0]["collection"]["forceSeerr"])

    def test_cloudflare_edge_filters_by_requires_and_skips_when_disabled(self) -> None:
        env = _all_disabled_cfg(PLEX_ENABLED="true", OVERSEERR_ENABLED="true", CLOUDFLARED_ENABLED="true")
        env["DOMAIN"] = "example.com"
        raw_manifest = cf_edge.validate_manifest(
            cf_edge.expand_env_vars(cf_edge.parse_yaml((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8")), env)
        )
        filtered = cf_edge.filter_manifest_for_env(raw_manifest, env)
        self.assertEqual([r["hostname"] for r in filtered["routes"]], ["overseerr.example.com"])

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "cloudflare-edge.yml").write_text((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8"), encoding="utf-8")
            (repo / "site" / "tunnel").mkdir(parents=True)
            (repo / "site" / "tunnel" / "config.yml").write_text((REPO_ROOT / "site" / "tunnel" / "config.yml").read_text(encoding="utf-8"), encoding="utf-8")
            (repo / ".env.config").write_text("CLOUDFLARED_ENABLED=false\n", encoding="utf-8")
            (repo / ".env.secrets").write_text("", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cf_edge.main(["--plan"], repo_root=repo)
            self.assertEqual(rc, 0)
            self.assertIn("[skip]", buf.getvalue())

    def test_site_log_api_probes_only_enabled_services(self) -> None:
        env_patch = {
            "PLEX_ENABLED": "true",
            "OVERSEERR_ENABLED": "false",
            "RADARR_ENABLED": "false",
            "SONARR_ENABLED": "false",
            "PROWLARR_ENABLED": "false",
            "FLARESOLVERR_ENABLED": "false",
            "BAZARR_ENABLED": "false",
            "QBITTORRENT_ENABLED": "false",
            "VPN_ENABLED": "false",
            "MAINTAINERR_ENABLED": "false",
            "NPM_ENABLED": "false",
        }
        with (
            mock.patch.dict("os.environ", env_patch, clear=False),
            mock.patch.object(log_api, "_probe_plex", return_value=(True, "v1.43 · claimed")),
            mock.patch.object(log_api, "_probe_plex_sessions", return_value={"available": False, "streamCount": 0, "transcodeCount": 0, "sessions": []}),
        ):
            health = log_api.collect_health(force=True)
            pub = log_api.build_public_status(health)

        self.assertEqual(health["state"], "nominal")
        self.assertEqual([s["id"] for s in health["services"]], ["plex", "site"])
        self.assertEqual(pub["state"], "nominal")
        self.assertEqual([s["id"] for s in pub["services"]], ["plex"])

    def test_plex_external_skips_compose_profile_and_claim_requirement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            cfg = _all_disabled_cfg(
                PLEX_ENABLED="true",
                PLEX_EXTERNAL="true",
                PLEX_HOST="host.docker.internal",
                OVERSEERR_ENABLED="true",
                PUID="1000",
                PGID="1000",
                TZ="America/Denver",
                CONFIG_ROOT=(repo / "config").as_posix(),
                MEDIA_ROOT=(repo / "media").as_posix(),
                PLEX_FRIENDLY_NAME="Test Plex",
                PLEX_LAN_URL="http://192.168.1.50:32400",
                PLEX_SCAN_INTERVAL="3600",
            )
            (repo / ".env.config").write_text("\n".join(f"{k}={v}" for k, v in cfg.items()) + "\n", encoding="utf-8")
            (repo / ".env.secrets").write_text("", encoding="utf-8")

            fake_proc = mock.Mock(returncode=0, stdout="", stderr="")
            with mock.patch.object(bootstrap, "run_cmd", return_value=fake_proc) as run_mock:
                enabled = bootstrap.validate_env_python(repo)
            self.assertEqual(enabled, {"plex", "overseerr"})
            called_cmd = run_mock.call_args[0][0]
            self.assertIn("overseerr", called_cmd)
            self.assertNotIn("plex", called_cmd)
            self.assertEqual(bootstrap._enabled_core_runtime_services(enabled, plex_external=True), ["overseerr"])

        with mock.patch.dict("os.environ", {"PLEX_HOST": "host.docker.internal"}, clear=False):
            self.assertEqual(log_api._plex_base_url(), "http://host.docker.internal:32400")
        with mock.patch.dict("os.environ", {"PLEX_HOST": ""}, clear=False):
            self.assertEqual(log_api._plex_base_url(), "http://plex:32400")


if __name__ == "__main__":
    unittest.main()
