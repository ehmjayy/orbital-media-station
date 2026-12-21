#!/usr/bin/env python3
"""Unit tests for Phase 5.5 drift detection and export (stdlib only, no Docker required)."""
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
maintainerr_apply = _load_module("maintainerr_apply", REPO_ROOT / "scripts" / "maintainerr-apply.py")
cf_edge = _load_module("cloudflare_edge", REPO_ROOT / "scripts" / "cloudflare-edge.py")


class BazarrDriftTests(unittest.TestCase):
    def _base_env(self) -> dict[str, str]:
        return {
            "BAZARR_API_KEY": "b_secret_" + "1" * 24,
            "RADARR_API_KEY": "r_secret_" + "2" * 24,
            "SONARR_API_KEY": "s_secret_" + "3" * 24,
            "OPENSUBTITLES_USERNAME": "Ehmjay",
            "OPENSUBTITLES_PASSWORD": "os_secret_password_99",
            "BAZARR_AUTH_USERNAME": "admin",
            "BAZARR_AUTH_PASSWORD": "bz_auth_password_99",
        }

    def _live_settings(self, env: dict[str, str]) -> dict:
        return {
            "general": {
                "use_radarr": True,
                "use_sonarr": True,
                "movie_default_enabled": True,
                "serie_default_enabled": True,
                "movie_default_profile": "English",
                "serie_default_profile": "English",
                "use_embedded_subs": True,
                "enabled_integrations": ["radarr", "sonarr"],
                "enabled_providers": ["embeddedsubtitles", "opensubtitlescom"],
            },
            "radarr": {
                "use_radarr": True,
                "ip": "radarr",
                "port": 7878,
                "base_url": "",
                "apikey": env["RADARR_API_KEY"],
            },
            "sonarr": {
                "use_sonarr": True,
                "ip": "sonarr",
                "port": 8989,
                "base_url": "",
                "apikey": env["SONARR_API_KEY"],
            },
            "opensubtitlescom": {
                "username": env["OPENSUBTITLES_USERNAME"],
                "password": env["OPENSUBTITLES_PASSWORD"],
            },
            "auth": {
                "type": "form",
                "username": env["BAZARR_AUTH_USERNAME"],
                "password": "hashed_value_never_plaintext",
            },
        }

    def test_bazarr_dry_run_check_in_sync_and_drift(self) -> None:
        env = self._base_env()
        live = self._live_settings(env)

        def fake_get(url: str, api_key: str):
            if url.endswith("/system/settings"):
                return live
            if url.endswith("/system/languages/profiles"):
                return [{"profileId": 1, "name": "English"}]
            return {}

        buf = io.StringIO()
        with mock.patch.object(bazarr_apply, "_api_get", side_effect=fake_get):
            with mock.patch.object(bazarr_apply, "_api_post_form") as post_mock:
                with contextlib.redirect_stdout(buf):
                    rc = bazarr_apply.apply_bazarr(
                        env=env,
                        bazarr_url="http://localhost:6767",
                        profile="English",
                        langs="en",
                        dry_run=True,
                        check=True,
                    )
        self.assertEqual(rc, 0)
        post_mock.assert_not_called()

        # Induce key drift & missing embeddedsubtitles -> exit 2, zero secret values printed
        drifted = json.loads(json.dumps(live))
        drifted["general"]["enabled_providers"] = ["opensubtitlescom"]
        drifted["radarr"]["apikey"] = "wrong_radarr_key_value"

        def fake_get_drift(url: str, api_key: str):
            if url.endswith("/system/settings"):
                return drifted
            return [{"profileId": 1, "name": "English"}]

        buf2 = io.StringIO()
        with mock.patch.object(bazarr_apply, "_api_get", side_effect=fake_get_drift):
            with mock.patch.object(bazarr_apply, "_api_post_form") as post_mock:
                with contextlib.redirect_stdout(buf2):
                    rc2 = bazarr_apply.apply_bazarr(
                        env=env,
                        bazarr_url="http://localhost:6767",
                        profile="English",
                        langs="en",
                        dry_run=True,
                        check=True,
                    )
        self.assertEqual(rc2, 2)
        post_mock.assert_not_called()
        out2 = buf2.getvalue()
        self.assertIn("radarr.apikey", out2)
        self.assertNotIn(env["RADARR_API_KEY"], out2)
        self.assertNotIn(env["OPENSUBTITLES_PASSWORD"], out2)
        self.assertNotIn(env["BAZARR_AUTH_PASSWORD"], out2)


class BootstrapDriftAndExportTests(unittest.TestCase):
    def test_parse_repo_buildarr_managed_names(self) -> None:
        yml_text = (REPO_ROOT / "buildarr.yml").read_text(encoding="utf-8")
        managed = bootstrap._parse_buildarr_managed_names(yml_text)
        self.assertEqual(
            managed["prowlarr"]["indexers"],
            {"The Pirate Bay", "LimeTorrents", "YTS", "Knaben", "EZTV", "1337x"},
        )
        self.assertEqual(managed["prowlarr"]["sync_profiles"], {"Standard"})
        self.assertEqual(managed["prowlarr"]["applications"], {"Radarr", "Sonarr"})
        self.assertEqual(managed["radarr"]["root_folders"], {"/media/movies"})
        self.assertEqual(managed["radarr"]["quality_profiles"], {"480p", "720p", "1080p", "4K"})
        self.assertEqual(managed["radarr"]["download_clients"], {"qBittorrent"})
        self.assertEqual(managed["sonarr"]["root_folders"], {"/media/tv"})
        self.assertEqual(managed["sonarr"]["quality_profiles"], {"480p", "720p", "1080p", "4K"})
        self.assertEqual(managed["sonarr"]["download_clients"], {"qBittorrent"})

    def test_secrets_parity_ok_and_mismatch_without_printing_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            cfg_dir = repo / "config"
            (repo / ".env.config").write_text(f"CONFIG_ROOT={cfg_dir.as_posix()}\n", encoding="utf-8")
            secrets_map = {
                "PROWLARR_API_KEY": "prw_key_" + "a" * 24,
                "RADARR_API_KEY": "rad_key_" + "b" * 24,
                "SONARR_API_KEY": "son_key_" + "c" * 24,
                "BAZARR_API_KEY": "baz_key_" + "d" * 24,
                "PROWLARR_AUTH_USERNAME": "admin",
                "PROWLARR_AUTH_PASSWORD": "prw_pass_secret_value",
                "RADARR_AUTH_USERNAME": "admin",
                "RADARR_AUTH_PASSWORD": "rad_pass_secret_value",
                "SONARR_AUTH_USERNAME": "admin",
                "SONARR_AUTH_PASSWORD": "son_pass_secret_value",
                "QBITTORRENT_USERNAME": "admin",
                "QBITTORRENT_PASSWORD": "qbt_pass_secret_value",
            }
            (repo / ".env.secrets").write_text(
                "\n".join(f"{k}={v}" for k, v in secrets_map.items()) + "\n",
                encoding="utf-8",
            )
            for svc, var in (("prowlarr", "PROWLARR_API_KEY"), ("radarr", "RADARR_API_KEY"), ("sonarr", "SONARR_API_KEY")):
                (cfg_dir / svc).mkdir(parents=True)
                (cfg_dir / svc / "config.xml").write_text(f"<Config><ApiKey>{secrets_map[var]}</ApiKey></Config>", encoding="utf-8")
            (cfg_dir / "bazarr" / "config").mkdir(parents=True)
            (cfg_dir / "bazarr" / "config" / "config.yaml").write_text(
                f"auth:\n  apikey: {secrets_map['BAZARR_API_KEY']}\n",
                encoding="utf-8",
            )

            buf = io.StringIO()
            with (
                mock.patch.object(bootstrap, "_http_json_get", return_value=(200, {})),
                mock.patch.object(bootstrap, "_probe_servarr_login", return_value=(True, "login ok")),
                mock.patch.object(bootstrap, "_qbit_opener", return_value=(True, None, "login ok")),
                contextlib.redirect_stdout(buf),
            ):
                rc, drifts = bootstrap.check_secrets_parity(repo)
            self.assertEqual(rc, 0)
            self.assertEqual(drifts, [])

            # Break radarr config.xml and qBit login
            (cfg_dir / "radarr" / "config.xml").write_text("<Config><ApiKey>wrong_key</ApiKey></Config>", encoding="utf-8")
            buf2 = io.StringIO()
            with (
                mock.patch.object(bootstrap, "_http_json_get", return_value=(200, {})),
                mock.patch.object(bootstrap, "_probe_servarr_login", return_value=(True, "login ok")),
                mock.patch.object(bootstrap, "_qbit_opener", return_value=(False, None, "login rejected (HTTP 403)")),
                contextlib.redirect_stdout(buf2),
            ):
                rc2, drifts2 = bootstrap.check_secrets_parity(repo)
            self.assertEqual(rc2, 2)
            self.assertEqual(len(drifts2), 2)
            out2 = buf2.getvalue()
            for v in secrets_map.values():
                if v != "admin":
                    self.assertNotIn(v, out2)

    def test_qbit_drift_and_unmanaged_categories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / ".env.secrets").write_text("QBITTORRENT_USERNAME=admin\nQBITTORRENT_PASSWORD=secret_pw\n", encoding="utf-8")

            class FakeResp:
                def __init__(self, payload: dict) -> None:
                    self._data = json.dumps(payload).encode("utf-8")

                def read(self) -> bytes:
                    return self._data

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            class FakeOpener:
                def __init__(self, iface: str, cats: dict) -> None:
                    self.iface = iface
                    self.cats = cats

                def open(self, url: str, timeout: int = 10):
                    if url.endswith("/preferences"):
                        return FakeResp({
                            "current_network_interface": self.iface,
                            "save_path": "/media/downloads",
                            "temp_path": "/media/downloads/incomplete",
                            "max_ratio": 0,
                            "max_ratio_enabled": True,
                            "max_ratio_act": 0,
                            "listen_port": 8694,
                            "web_ui_username": "admin",
                            "queueing_enabled": True,
                            "max_active_downloads": 6,
                            "max_active_uploads": 3,
                            "max_active_torrents": 9,
                            "max_active_checking_torrents": 1,
                            "dont_count_slow_torrents": True,
                            "max_connec": 400,
                            "max_connec_per_torrent": 75,
                        })
                    return FakeResp(self.cats)

            buf = io.StringIO()
            with (
                mock.patch.object(bootstrap, "_qbit_opener", return_value=(True, FakeOpener("tun0", {"movies": {}, "tv": {}, "music": {}}), "ok")),
                contextlib.redirect_stdout(buf),
            ):
                rc, diffs, unmanaged = bootstrap.check_qbit_drift(repo)
            self.assertEqual(rc, 0)
            self.assertEqual(diffs, [])
            self.assertEqual(unmanaged, ["qbittorrent.categories: `music`"])

            buf2 = io.StringIO()
            with (
                mock.patch.object(bootstrap, "_qbit_opener", return_value=(True, FakeOpener("eth0", {"movies": {}, "tv": {}}), "ok")),
                contextlib.redirect_stdout(buf2),
            ):
                rc2, diffs2, _ = bootstrap.check_qbit_drift(repo)
            self.assertEqual(rc2, 2)
            self.assertIn("current_network_interface", diffs2[0])

    def test_cmd_drift_exit_codes_strict_and_json(self) -> None:
        with (
            mock.patch.object(bootstrap, "cmd_doctor", return_value=0),
            mock.patch.object(bootstrap, "check_qbit_drift", return_value=(0, [], ["qbittorrent.categories: `temp`"])),
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_default = bootstrap.cmd_drift(repo_root=REPO_ROOT, strict=False, json_output=True, only=["qbittorrent"])
            self.assertEqual(rc_default, 0)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["status"], "in_sync")
            self.assertEqual(parsed["unmanaged"], ["qbittorrent.categories: `temp`"])

            buf_strict = io.StringIO()
            with contextlib.redirect_stdout(buf_strict):
                rc_strict = bootstrap.cmd_drift(repo_root=REPO_ROOT, strict=True, json_output=True, only=["qbittorrent"])
            self.assertEqual(rc_strict, 2)
            self.assertEqual(json.loads(buf_strict.getvalue())["status"], "drift")

        # Error (1) overrides drift (2)
        with (
            mock.patch.object(bootstrap, "cmd_doctor", return_value=0),
            mock.patch.object(bootstrap, "check_secrets_parity", return_value=(2, ["radarr mismatch"])),
            mock.patch.object(bootstrap, "check_qbit_drift", side_effect=bootstrap.BootstrapError("unreachable")),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            rc_err = bootstrap.cmd_drift(repo_root=REPO_ROOT, only=["secrets-parity,qbittorrent"])
        self.assertEqual(rc_err, 1)


class MaintainerrAndEdgeExportTests(unittest.TestCase):
    def test_maintainerr_export_and_unmanaged_strict(self) -> None:
        class FakeClient:
            def __init__(self, url: str) -> None:
                self.url = url

            def get(self, path: str):
                if path == "/api/settings":
                    return {
                        "applicationTitle": "Maintainerr",
                        "applicationUrl": "https://maintainerr.cooperstation.stream",
                        "telemetryEnabled": False,
                        "collection_handler_job_cron": "0 0-23/12 * * *",
                        "rules_handler_job_cron": "0 0-23/8 * * *",
                        "plex_name": "Cooper Station",
                        "plex_hostname": "plex",
                        "plex_port": 32400,
                        "plex_ssl": 0,
                        "plex_manual_mode": 0,
                        "plex_auth_token": "secret_plex_tok_should_not_appear",
                    }
                if path == "/api/settings/radarr":
                    return [{"id": 1, "serverName": "Radarr", "url": "http://radarr:7878", "apiKey": "rad_secret", "tagExclusions": True, "exclusionTag": "maintainerr-keep", "untagOnUnexclude": True}]
                if path == "/api/settings/sonarr":
                    return []
                if path == "/api/settings/seerr":
                    return {"url": "http://overseerr:5055", "api_key": "ov_secret"}
                if path == "/api/media-server/libraries":
                    return [{"key": "1", "type": "movie", "title": "Movies"}]
                if path == "/api/rules":
                    return [{
                        "id": 10,
                        "name": "UI Experimental Rule",
                        "description": "Added in UI",
                        "libraryId": "1",
                        "dataType": "movie",
                        "isActive": True,
                        "useRules": True,
                        "collection": {"arrAction": 3, "deleteAfterDays": 14, "keepLogsForMonths": 6},
                        "rules": [{"section": 0, "ruleJson": json.dumps({"operator": None, "firstVal": [1, 1], "action": 4})}],
                    }]
                return {}

            def post(self, path: str, payload=None):
                if path == "/api/rules/yaml/encode":
                    return {"code": 1, "result": "mediaType: MOVIES\nrules:\n  - \"0\": []\n"}
                return {}

        with mock.patch.object(maintainerr_apply, "_probe_status", return_value={"version": "2.0.0"}):
            exported = maintainerr_apply.export_maintainerr(url="http://127.0.0.1:6246", client_factory=FakeClient)
        self.assertIn("token_env: PLEX_ADMIN_TOKEN", exported)
        self.assertIn("api_key_env: RADARR_API_KEY", exported)
        self.assertIn("UI Experimental Rule", exported)
        self.assertNotIn("secret_plex_tok_should_not_appear", exported)
        self.assertNotIn("rad_secret", exported)
        self.assertNotIn("ov_secret", exported)

    def test_cloudflare_edge_export_redacts_secrets(self) -> None:
        manifest = cf_edge.validate_manifest(
            cf_edge.parse_yaml((REPO_ROOT / "cloudflare-edge.yml").read_text(encoding="utf-8"))
        )

        class FakeCf:
            def get(self, path: str):
                return {
                    "config": {
                        "ingress": [
                            {"hostname": "cooperstation.stream", "service": "http://site:8080", "originRequest": {"httpHostHeader": "cooperstation.stream"}},
                            {"hostname": "admin.cooperstation.stream", "service": "http://site:8080", "originRequest": {"httpHostHeader": "admin.cooperstation.stream"}},
                            {"service": "http_status:404"},
                        ]
                    }
                }

            def get_paginated(self, path: str):
                return [{"domain": "admin.cooperstation.stream", "name": "Cooper Station - mission control"}]

        exported = cf_edge.export_edge(
            manifest,
            {"account_id": "acc1", "tunnel_id": "tun1", "zone_id": "zon1", "team_domain": "team.cloudflareaccess.com"},
            FakeCf(),
        )
        self.assertIn("allow_email_env: CLOUDFLARE_ACCESS_ALLOW_EMAIL", exported)
        self.assertIn("hostname: admin.cooperstation.stream", exported)
        self.assertIn("access: true", exported)
        self.assertIn("access: false", exported)


if __name__ == "__main__":
    unittest.main()
