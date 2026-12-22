#!/usr/bin/env python3
"""Unit tests for Phase 4 Overseerr & Plex configuration appliers (stdlib only)."""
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


overseerr_apply = _load_module("overseerr_apply", REPO_ROOT / "scripts" / "overseerr-apply.py")
plex_apply = _load_module("plex_apply", REPO_ROOT / "scripts" / "plex-apply.py")


class FakeOverseerrClient:
    """In-memory mock of Overseerr's /api/v1/settings/* and /user/1 endpoints."""

    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.calls: list[tuple[str, str]] = []
        self.main = {
            "apiKey": "ov-secret-api-key",
            "applicationTitle": "Overseerr",
            "applicationUrl": "https://old.example.com",
            "csrfProtection": False,
            "cacheImages": False,
            "defaultPermissions": 32,
            "hideAvailable": False,
            "localLogin": True,
            "newPlexLogin": True,
            "region": "US",
            "originalLanguage": "en",
            "trustProxy": False,
            "partialRequestsEnabled": True,
            "locale": "en",
            "defaultQuotas": {
                "movie": {"quotaLimit": 10, "quotaDays": 7},
                "tv": {"quotaLimit": 5, "quotaDays": 7},
            },
        }
        self.plex = {
            "name": "Cooper",
            "ip": "plex",
            "port": 32400,
            "useSsl": False,
            "machineId": "abc123",
            "libraries": [
                {"id": "1", "name": "Movies", "enabled": True, "type": "movie"},
                {"id": "2", "name": "TV", "enabled": False, "type": "show"},
            ],
        }
        self.radarr = [
            {
                "id": 0,
                "name": "Radarr",
                "hostname": "radarr",
                "port": 7878,
                "apiKey": "r" * 32,
                "useSsl": False,
                "baseUrl": "",
                "activeProfileId": 4,
                "activeProfileName": "1080p",
                "activeDirectory": "/media/movies",
                "is4k": False,
                "minimumAvailability": "released",
                "isDefault": False,
                "externalUrl": "",
                "syncEnabled": False,
                "preventSearch": False,
                "tags": [],
            }
        ]
        self.sonarr = [
            {
                "id": 0,
                "name": "Sonarr",
                "hostname": "sonarr",
                "port": 8989,
                "apiKey": "s" * 32,
                "useSsl": False,
                "baseUrl": "",
                "activeProfileId": 3,
                "activeProfileName": "720p",
                "activeDirectory": "/media/tv",
                "activeLanguageProfileId": 1,
                "activeAnimeProfileId": None,
                "activeAnimeProfileName": None,
                "activeAnimeDirectory": None,
                "is4k": False,
                "enableSeasonFolders": True,
                "isDefault": False,
                "externalUrl": "",
                "syncEnabled": False,
                "preventSearch": False,
                "tags": [],
                "animeTags": [],
            }
        ]
        self.initialized = False
        self.logged_in_with_plex = False

    def login_with_plex(self, plex_token: str) -> None:
        self.calls.append(("POST", "/api/v1/auth/plex"))
        self.logged_in_with_plex = True

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, payload=None):
        return self.request("POST", path, payload)

    def put(self, path: str, payload=None):
        return self.request("PUT", path, payload)

    def request(self, method: str, path: str, payload=None):
        self.calls.append((method, path))
        if method == "GET" and path == "/api/v1/settings/public":
            return {"initialized": self.initialized}
        if method == "POST" and path == "/api/v1/settings/initialize":
            self.initialized = True
            return {"initialized": True}
        if method == "GET" and path == "/api/v1/settings/main":
            return dict(self.main)
        if method == "POST" and path == "/api/v1/settings/main":
            assert "apiKey" not in payload
            updated = dict(payload)
            updated["apiKey"] = self.main["apiKey"]
            self.main = updated
            return dict(self.main)
        if method == "GET" and path == "/api/v1/settings/plex":
            return json.loads(json.dumps(self.plex))
        if method == "POST" and path == "/api/v1/settings/plex":
            self.plex["ip"] = payload["ip"]
            self.plex["port"] = payload["port"]
            self.plex["useSsl"] = payload["useSsl"]
            self.plex["name"] = "Cooper Station"
            return json.loads(json.dumps(self.plex))
        if method == "GET" and path == "/api/v1/settings/plex/library?sync=true":
            return list(self.plex["libraries"])
        if method == "GET" and path.startswith("/api/v1/settings/plex/library?enable="):
            ids = set(path.split("enable=", 1)[1].split(","))
            for lib in self.plex["libraries"]:
                lib["enabled"] = lib["id"] in ids
            return list(self.plex["libraries"])
        if method == "GET" and path == "/api/v1/settings/radarr":
            return json.loads(json.dumps(self.radarr))
        if method == "POST" and path == "/api/v1/settings/radarr/test":
            return {"profiles": [{"id": 4, "name": "1080p"}]}
        if method == "POST" and path == "/api/v1/settings/radarr":
            item = dict(payload, id=0)
            self.radarr = [item]
            return dict(item)
        if method == "PUT" and path.startswith("/api/v1/settings/radarr/"):
            rid = int(path.rsplit("/", 1)[1])
            item = dict(payload, id=rid)
            self.radarr = [item]
            return dict(item)
        if method == "GET" and path == "/api/v1/settings/sonarr":
            return json.loads(json.dumps(self.sonarr))
        if method == "POST" and path == "/api/v1/settings/sonarr/test":
            return {"profiles": [{"id": 3, "name": "720p"}], "languageProfiles": [{"id": 1}]}
        if method == "POST" and path == "/api/v1/settings/sonarr":
            item = dict(payload, id=0)
            self.sonarr = [item]
            return dict(item)
        if method == "PUT" and path.startswith("/api/v1/settings/sonarr/"):
            sid = int(path.rsplit("/", 1)[1])
            item = dict(payload, id=sid)
            self.sonarr = [item]
            return dict(item)
        if method == "GET" and path == "/api/v1/user/1":
            return {"id": 1, "permissions": 2, "movieQuotaLimit": None, "seriesQuotaLimit": None}
        raise AssertionError(f"Unhandled request: {method} {path}")


class FakePlexClient:
    """In-memory mock of Plex /:/prefs and /library/sections."""

    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url
        self.token = token
        self.calls: list[tuple[str, object]] = []
        self.prefs = {
            "FriendlyName": {"id": "FriendlyName", "type": "text", "value": "Cooper"},
            "customConnections": {"id": "customConnections", "type": "text", "value": ""},
            "PublishServerOnPlexOnlineKey": {"id": "PublishServerOnPlexOnlineKey", "type": "bool", "value": False},
            "ManualPortMappingMode": {"id": "ManualPortMappingMode", "type": "bool", "value": False},
            "ManualPortMappingPort": {"id": "ManualPortMappingPort", "type": "int", "value": 32400},
            "DlnaEnabled": {"id": "DlnaEnabled", "type": "bool", "value": True},
            "AcceptedEULA": {"id": "AcceptedEULA", "type": "bool", "value": False},
            "ScheduledLibraryUpdatesEnabled": {"id": "ScheduledLibraryUpdatesEnabled", "type": "bool", "value": False},
            "ScheduledLibraryUpdateInterval": {"id": "ScheduledLibraryUpdateInterval", "type": "int", "value": 7200},
            "autoEmptyTrash": {"id": "autoEmptyTrash", "type": "bool", "value": False},
            "FSEventLibraryUpdatesEnabled": {"id": "FSEventLibraryUpdatesEnabled", "type": "bool", "value": True},
            "FSEventLibraryPartialScanEnabled": {"id": "FSEventLibraryPartialScanEnabled", "type": "bool", "value": True},
        }
        self.sections = [
            {"key": "1", "title": "Movies", "type": "movie", "Location": [{"path": "/movies"}]},
        ]

    def get_prefs(self):
        self.calls.append(("GET", "/:/prefs"))
        return json.loads(json.dumps(self.prefs))

    def set_prefs(self, updates):
        self.calls.append(("PUT", dict(updates)))
        for k, v in updates.items():
            entry = self.prefs[k]
            if entry["type"] == "bool":
                entry["value"] = bool(int(v))
            elif entry["type"] == "int":
                entry["value"] = int(v)
            else:
                entry["value"] = str(v)

    def get_sections(self):
        self.calls.append(("GET", "/library/sections"))
        return json.loads(json.dumps(self.sections))

    def create_section(self, spec):
        self.calls.append(("POST", spec["name"]))
        self.sections.append(
            {
                "key": str(len(self.sections) + 1),
                "title": spec["name"],
                "type": spec["type"],
                "Location": [{"path": spec["location"]}],
            }
        )


class OverseerrApplyUnitTests(unittest.TestCase):
    def _env(self) -> dict[str, str]:
        return {
            "PUBLIC_OVERSEERR_HOST": "overseerr.cooperstation.stream",
            "PLEX_FRIENDLY_NAME": "Cooper Station",
            "RADARR_API_KEY": "r" * 32,
            "SONARR_API_KEY": "s" * 32,
        }

    def test_dry_run_check_detects_drift_without_mutations_or_secrets(self) -> None:
        client = FakeOverseerrClient("http://localhost:5055", "ov-secret-api-key")
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            settings_path.write_text(json.dumps({"main": {"apiKey": "ov-secret-api-key"}}), encoding="utf-8")
            out = io.StringIO()
            with mock.patch.object(overseerr_apply, "_probe_status", return_value=True):
                with contextlib.redirect_stdout(out):
                    rc = overseerr_apply.apply_overseerr(
                        repo_root=Path(tmp),
                        env=self._env(),
                        url="http://localhost:5055",
                        settings_file=settings_path,
                        dry_run=True,
                        check=True,
                        client_factory=lambda u, k: client,
                    )
        self.assertEqual(rc, 2)
        text = out.getvalue()
        self.assertIn("plex.name", text)
        self.assertIn("radarr.isDefault", text)
        self.assertIn("public.initialized", text)
        self.assertNotIn("ov-secret-api-key", text)
        self.assertNotIn("r" * 32, text)
        self.assertNotIn("s" * 32, text)
        mutating = [m for m, p in client.calls if m in ("POST", "PUT") and not p.endswith("/test")]
        self.assertEqual(mutating, [])

    def test_apply_converges_and_second_run_is_noop(self) -> None:
        client = FakeOverseerrClient("http://localhost:5055", "ov-secret-api-key")
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            settings_path.write_text(json.dumps({"main": {"apiKey": "ov-secret-api-key"}}), encoding="utf-8")
            out1 = io.StringIO()
            with mock.patch.object(overseerr_apply, "_probe_status", return_value=True):
                with contextlib.redirect_stdout(out1):
                    rc1 = overseerr_apply.apply_overseerr(
                        repo_root=Path(tmp),
                        env=self._env(),
                        url="http://localhost:5055",
                        settings_file=settings_path,
                        dry_run=False,
                        client_factory=lambda u, k: client,
                    )
            self.assertEqual(rc1, 0)
            self.assertEqual(client.main["defaultPermissions"], 160)
            self.assertEqual(client.main["applicationUrl"], "https://overseerr.cooperstation.stream")
            self.assertEqual(client.plex["name"], "Cooper Station")
            self.assertTrue(all(lib["enabled"] for lib in client.plex["libraries"]))
            self.assertTrue(client.radarr[0]["isDefault"])
            self.assertTrue(client.sonarr[0]["isDefault"])
            self.assertTrue(client.initialized)

            # Second pass must do zero POST/PUT updates (only /test read probes).
            client.calls.clear()
            out2 = io.StringIO()
            with mock.patch.object(overseerr_apply, "_probe_status", return_value=True):
                with contextlib.redirect_stdout(out2):
                    rc2 = overseerr_apply.apply_overseerr(
                        repo_root=Path(tmp),
                        env=self._env(),
                        url="http://localhost:5055",
                        settings_file=settings_path,
                        dry_run=True,
                        check=True,
                        client_factory=lambda u, k: client,
                    )
            self.assertEqual(rc2, 0)
            mutating = [m for m, p in client.calls if m in ("POST", "PUT") and not p.endswith("/test")]
            self.assertEqual(mutating, [])

    def test_fresh_instance_creates_arrs_and_uses_plex_login(self) -> None:
        client = FakeOverseerrClient("http://localhost:5055")
        client.radarr = []
        client.sonarr = []
        env = self._env()
        env["PLEX_ADMIN_TOKEN"] = "plex-owner-secret-token"
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "missing.json"
            out = io.StringIO()
            with mock.patch.object(overseerr_apply, "_probe_status", return_value=True):
                with contextlib.redirect_stdout(out):
                    rc = overseerr_apply.apply_overseerr(
                        repo_root=Path(tmp),
                        env=env,
                        url="http://localhost:5055",
                        settings_file=settings_path,
                        dry_run=False,
                        client_factory=lambda u, k: client,
                    )
        self.assertEqual(rc, 0)
        self.assertTrue(client.logged_in_with_plex)
        self.assertEqual(len(client.radarr), 1)
        self.assertEqual(len(client.sonarr), 1)
        self.assertNotIn("plex-owner-secret-token", out.getvalue())


class PlexApplyUnitTests(unittest.TestCase):
    def test_token_resolution_priority_and_xml_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "Preferences.xml"
            prefs.write_text('<Preferences PlexOnlineToken="xml-online-token-123456" />', encoding="utf-8")

            tok, src = plex_apply.resolve_plex_token(
                env={"PLEX_ADMIN_TOKEN": "admin-tok-1234567890", "PLEX_LOCAL_TOKEN": "local-tok"},
                prefs_file=prefs,
            )
            self.assertEqual((tok, src), ("admin-tok-1234567890", "PLEX_ADMIN_TOKEN"))

            tok2, src2 = plex_apply.resolve_plex_token(
                env={"PLEX_LOCAL_TOKEN": "local-tok"},
                prefs_file=prefs,
            )
            self.assertEqual((tok2, src2), ("xml-online-token-123456", "Preferences.xml:PlexOnlineToken"))

            with mock.patch.object(plex_apply, "_read_registry_plex_token", return_value="reg-tok-123"):
                tok_reg, src_reg = plex_apply.resolve_plex_token(
                    env={"PLEX_LOCAL_TOKEN": "local-tok"},
                    prefs_file=Path(tmp) / "missing.xml",
                )
            self.assertEqual((tok_reg, src_reg), ("reg-tok-123", "WindowsRegistry:PlexOnlineToken"))

            with mock.patch.object(plex_apply, "_read_registry_plex_token", return_value=""):
                tok3, src3 = plex_apply.resolve_plex_token(
                    env={"PLEX_LOCAL_TOKEN": "local-tok"},
                    prefs_file=Path(tmp) / "missing.xml",
                )
            self.assertEqual((tok3, src3), ("local-tok", "PLEX_LOCAL_TOKEN"))

    def test_apply_prefs_and_seed_missing_libraries_idempotent(self) -> None:
        client = FakePlexClient("http://localhost:32400", "secret-plex-token-value")
        env = {
            "PLEX_ADMIN_TOKEN": "secret-plex-token-value",
            "PLEX_FRIENDLY_NAME": "Cooper Station",
            "PLEX_LAN_URL": "http://192.168.1.124:32400",
        }
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "Preferences.xml"
            out_dry = io.StringIO()
            with mock.patch.object(plex_apply, "_probe_identity", return_value=True):
                with contextlib.redirect_stdout(out_dry):
                    rc_dry = plex_apply.apply_plex(
                        repo_root=Path(tmp),
                        env=env,
                        url="http://localhost:32400",
                        prefs_file=prefs,
                        dry_run=True,
                        check=True,
                        client_factory=lambda u, t: client,
                    )
            self.assertEqual(rc_dry, 2)
            self.assertEqual([m for m, _ in client.calls if m in ("PUT", "POST")], [])

            out_apply = io.StringIO()
            with mock.patch.object(plex_apply, "_probe_identity", return_value=True):
                with contextlib.redirect_stdout(out_apply):
                    rc_apply = plex_apply.apply_plex(
                        repo_root=Path(tmp),
                        env=env,
                        url="http://localhost:32400",
                        prefs_file=prefs,
                        dry_run=False,
                        client_factory=lambda u, t: client,
                    )
            self.assertEqual(rc_apply, 0)
            self.assertNotIn("secret-plex-token-value", out_apply.getvalue())
            self.assertEqual(client.prefs["FriendlyName"]["value"], "Cooper Station")
            self.assertEqual(client.prefs["customConnections"]["value"], "http://192.168.1.124:32400")
            self.assertFalse(client.prefs["DlnaEnabled"]["value"])
            self.assertTrue(client.prefs["AcceptedEULA"]["value"])
            self.assertTrue(client.prefs["ScheduledLibraryUpdatesEnabled"]["value"])
            self.assertEqual(client.prefs["ScheduledLibraryUpdateInterval"]["value"], 3600)
            self.assertTrue(client.prefs["autoEmptyTrash"]["value"])
            self.assertFalse(client.prefs["FSEventLibraryUpdatesEnabled"]["value"])
            self.assertFalse(client.prefs["FSEventLibraryPartialScanEnabled"]["value"])
            self.assertEqual([s["title"] for s in client.sections], ["Movies", "TV"])

            # Second run must be a no-op.
            client.calls.clear()
            with mock.patch.object(plex_apply, "_probe_identity", return_value=True):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc_check = plex_apply.apply_plex(
                        repo_root=Path(tmp),
                        env=env,
                        url="http://localhost:32400",
                        prefs_file=prefs,
                        dry_run=True,
                        check=True,
                        client_factory=lambda u, t: client,
                    )
            self.assertEqual(rc_check, 0)
            self.assertEqual([m for m, _ in client.calls if m in ("PUT", "POST")], [])

    def test_invalid_scan_interval_rejected(self) -> None:
        client = FakePlexClient("http://localhost:32400", "secret-plex-token-value")
        env = {
            "PLEX_ADMIN_TOKEN": "secret-plex-token-value",
            "PLEX_SCAN_INTERVAL": "123",
        }
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(plex_apply, "_probe_identity", return_value=True):
                with self.assertRaises(plex_apply.PlexApplyError):
                    plex_apply.apply_plex(
                        repo_root=Path(tmp),
                        env=env,
                        url="http://localhost:32400",
                        prefs_file=Path(tmp) / "Preferences.xml",
                        dry_run=True,
                        client_factory=lambda u, t: client,
                    )

    def test_external_windows_paths_and_fs_events(self) -> None:
        client = FakePlexClient("http://localhost:32400", "secret-plex-token-value")
        client.sections = [
            {"key": "1", "title": "Movies", "type": "movie", "Location": [{"path": "d:\\media\\movies\\"}]},
            {"key": "2", "title": "TV", "type": "show", "Location": [{"path": "D:/media/tv"}]},
        ]
        env = {
            "PLEX_ADMIN_TOKEN": "secret-plex-token-value",
            "PLEX_FRIENDLY_NAME": "Cooper Station",
            "PLEX_LAN_URL": "http://192.168.1.124:32400",
            "PLEX_MOVIES_PATH": r"D:\media\movies",
            "PLEX_TV_PATH": r"D:\media\tv",
            "PLEX_FS_EVENTS": "true",
        }
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(plex_apply, "_probe_identity", return_value=True):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = plex_apply.apply_plex(
                        repo_root=Path(tmp),
                        env=env,
                        url="http://localhost:32400",
                        prefs_file=Path(tmp) / "Preferences.xml",
                        dry_run=False,
                        client_factory=lambda u, t: client,
                    )
        self.assertEqual(rc, 0)
        self.assertTrue(client.prefs["FSEventLibraryUpdatesEnabled"]["value"])
        self.assertTrue(client.prefs["FSEventLibraryPartialScanEnabled"]["value"])
        self.assertEqual([s["title"] for s in client.sections], ["Movies", "TV"])
        self.assertEqual([m for m, p in client.calls if m == "POST"], [])


if __name__ == "__main__":
    unittest.main()
