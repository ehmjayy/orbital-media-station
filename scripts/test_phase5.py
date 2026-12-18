#!/usr/bin/env python3
"""Unit tests for Phase 5 Maintainerr configuration applier (stdlib only)."""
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


maintainerr_apply = _load_module("maintainerr_apply", REPO_ROOT / "scripts" / "maintainerr-apply.py")


class FakeMaintainerrClient:
    """In-memory mock of Maintainerr's settings, test, libraries, and rules APIs."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.calls: list[tuple[str, str]] = []
        self.settings: dict[str, object] = {
            "id": 1,
            "applicationTitle": "Maintainerr",
            "applicationUrl": "localhost",
            "media_server_type": None,
            "plex_name": None,
            "plex_hostname": None,
            "plex_port": 32400,
            "plex_ssl": None,
            "plex_auth_token": None,
            "plex_manual_mode": 0,
            "seerr_url": None,
            "seerr_api_key": None,
            "collection_handler_job_cron": "0 0-23/12 * * *",
            "rules_handler_job_cron": "0 0-23/8 * * *",
            "telemetryEnabled": True,
        }
        self.radarr: list[dict[str, object]] = []
        self.sonarr: list[dict[str, object]] = []
        self.rule_groups: list[dict[str, object]] = []
        self._next_arr_id = 1
        self._next_rg_id = 1

    def get(self, path: str):
        self.calls.append(("GET", path))
        if path == "/api/settings":
            out = dict(self.settings)
            out["plex_auth_token"] = maintainerr_apply._mask_secret(out.get("plex_auth_token"))
            return out
        if path == "/api/settings/radarr":
            return [dict(r) for r in self.radarr]
        if path == "/api/settings/sonarr":
            return [dict(s) for s in self.sonarr]
        if path == "/api/settings/seerr":
            return {"url": self.settings["seerr_url"], "api_key": self.settings["seerr_api_key"]}
        if path == "/api/media-server/libraries":
            if not self.settings.get("plex_auth_token"):
                return []
            return [
                {"id": "1", "title": "Movies", "type": "movie"},
                {"id": "2", "title": "TV", "type": "show"},
            ]
        if path == "/api/rules":
            return [dict(g) for g in self.rule_groups]
        if path == "/api/settings/test/plex":
            return {"status": "OK", "code": 1, "message": "1.43.6"}
        if path == "/api/settings/test/plex/auth":
            return {"status": "OK", "code": 1, "message": "Success"}
        if path == "/api/settings/test/setup":
            return True
        raise AssertionError(f"Unexpected GET {path}")

    def post(self, path: str, payload=None):
        self.calls.append(("POST", path))
        if path == "/api/settings/plex/token":
            self.settings["plex_auth_token"] = payload["plex_auth_token"]
            return {"status": "OK", "code": 1, "message": "Success"}
        if path == "/api/settings/telemetry":
            self.settings["telemetryEnabled"] = bool(payload["enabled"])
            return {"status": "OK", "code": 1, "message": "Success"}
        if path in ("/api/settings/test/radarr", "/api/settings/test/sonarr", "/api/settings/test/seerr"):
            return {"status": "OK", "code": 1, "message": "OK"}
        if path == "/api/settings/radarr":
            row = dict(payload, id=self._next_arr_id)
            self._next_arr_id += 1
            self.radarr.append(row)
            return {"status": "OK", "code": 1, "data": row}
        if path == "/api/settings/sonarr":
            row = dict(payload, id=self._next_arr_id)
            self._next_arr_id += 1
            self.sonarr.append(row)
            return {"status": "OK", "code": 1, "data": row}
        if path == "/api/settings/seerr":
            self.settings["seerr_url"] = payload["url"]
            self.settings["seerr_api_key"] = payload["api_key"]
            return {"status": "OK", "code": 1}
        if path == "/api/rules/yaml/decode":
            parsed = maintainerr_apply.parse_yaml(payload["yaml"])
            rules = []
            for section_wrap in parsed["rules"]:
                for sec_key, sec_rules in section_wrap.items():
                    for r in sec_rules:
                        rules.append(
                            {
                                "section": int(sec_key),
                                "operator": 0 if r.get("operator") == "AND" else (1 if r.get("operator") == "OR" else None),
                                "firstVal": [0, 0 if r["firstValue"] == "Plex.addDate" else 7],
                                "action": 5 if r["action"] == "BEFORE" else (19 if r["action"] == "NOT_EXISTS" else 2),
                                **(
                                    {
                                        "customVal": {
                                            "ruleTypeId": 0 if r["customValue"]["type"] == "custom_days" else 3,
                                            "value": str(int(r["customValue"]["value"]) * 86400)
                                            if r["customValue"]["type"] == "custom_days"
                                            else ("0" if r["customValue"]["value"] == "false" else "1"),
                                        }
                                    }
                                    if "customValue" in r
                                    else {}
                                ),
                            }
                        )
            return {"code": 1, "result": json.dumps({"mediaType": payload["mediaType"], "rules": rules}), "skipped": 0}
        if path == "/api/rules":
            gid = self._next_rg_id
            self._next_rg_id += 1
            self.rule_groups.append(self._store_rule_group(gid, payload))
            return {"code": 1, "message": "Success"}
        raise AssertionError(f"Unexpected POST {path}")

    def put(self, path: str, payload=None):
        self.calls.append(("PUT", path))
        if path.startswith("/api/settings/radarr/"):
            rid = int(path.rsplit("/", 1)[-1])
            for idx, item in enumerate(self.radarr):
                if item["id"] == rid:
                    self.radarr[idx] = dict(payload, id=rid)
                    return {"status": "OK", "code": 1}
        if path.startswith("/api/settings/sonarr/"):
            sid = int(path.rsplit("/", 1)[-1])
            for idx, item in enumerate(self.sonarr):
                if item["id"] == sid:
                    self.sonarr[idx] = dict(payload, id=sid)
                    return {"status": "OK", "code": 1}
        if path == "/api/rules":
            gid = int(payload["id"])
            for idx, item in enumerate(self.rule_groups):
                if item["id"] == gid:
                    self.rule_groups[idx] = self._store_rule_group(gid, payload)
                    return {"code": 1, "message": "Success"}
        raise AssertionError(f"Unexpected PUT {path}")

    def patch(self, path: str, payload=None):
        self.calls.append(("PATCH", path))
        if path == "/api/settings":
            if not self.settings.get("plex_auth_token"):
                return {"status": "NOK", "code": 0, "message": "Authenticate with Plex first"}
            self.settings.update(payload)
            return {"status": "OK", "code": 1}
        raise AssertionError(f"Unexpected PATCH {path}")

    @staticmethod
    def _store_rule_group(gid: int, payload: dict[str, object]) -> dict[str, object]:
        col = dict(payload.get("collection") or {})
        col.update(
            {
                "arrAction": payload["arrAction"],
                "listExclusions": payload["listExclusions"],
                "cleanupLeftoverFolders": payload["cleanupLeftoverFolders"],
                "forceSeerr": payload["forceSeerr"],
                "tagInArr": payload["tagInArr"],
                "keepInMaintainerrOnly": payload["keepInMaintainerrOnly"],
                "radarrSettingsId": payload.get("radarrSettingsId"),
                "sonarrSettingsId": payload.get("sonarrSettingsId"),
            }
        )
        return {
            "id": gid,
            "libraryId": payload["libraryId"],
            "name": payload["name"],
            "description": payload["description"],
            "isActive": payload["isActive"],
            "useRules": payload["useRules"],
            "dataType": payload["dataType"],
            "ruleHandlerCronSchedule": payload.get("ruleHandlerCronSchedule"),
            "collection": col,
            "rules": [
                {"id": idx + 1, "ruleGroupId": gid, "section": r["section"], "ruleJson": json.dumps(r)}
                for idx, r in enumerate(payload["rules"])
            ],
        }


class MaintainerrApplyUnitTests(unittest.TestCase):
    def test_parse_yaml_reads_repo_maintainerr_yml(self) -> None:
        raw = maintainerr_apply.parse_yaml((REPO_ROOT / "maintainerr.yml").read_text(encoding="utf-8"))
        parsed = maintainerr_apply.expand_env_vars(raw, {"DOMAIN": "example.com", "PLEX_FRIENDLY_NAME": "Test Station"})
        self.assertEqual(parsed["settings"]["applicationUrl"], "https://maintainerr.example.com")
        self.assertEqual(parsed["plex"]["name"], "Test Station")
        self.assertFalse(parsed["settings"]["telemetryEnabled"])
        self.assertEqual(parsed["plex"]["token_env"], "PLEX_ADMIN_TOKEN")
        self.assertEqual(len(parsed["rule_groups"]), 2)
        self.assertIn("mediaType: MOVIES", parsed["rule_groups"][0]["rules_yaml"])
        self.assertIn("mediaType: SEASONS", parsed["rule_groups"][1]["rules_yaml"])

    def test_dry_run_apply_idempotent_and_secret_safe(self) -> None:
        client = FakeMaintainerrClient("http://127.0.0.1:6246")
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            settings_file.write_text(json.dumps({"main": {"apiKey": "ov-secret-xyz"}}), encoding="utf-8")
            env = {
                "PLEX_ADMIN_TOKEN": "plex-secret-token-value",
                "RADARR_API_KEY": "radarr-secret-key-value",
                "SONARR_API_KEY": "sonarr-secret-key-value",
            }

            # 1. Dry-run --check detects drift (exit 2) without mutating client state.
            buf = io.StringIO()
            with mock.patch.object(maintainerr_apply, "_probe_status", return_value={"status": 1}):
                with contextlib.redirect_stdout(buf):
                    rc = maintainerr_apply.apply_maintainerr(
                        repo_root=REPO_ROOT,
                        env=env,
                        url="http://127.0.0.1:6246",
                        config_yml=REPO_ROOT / "maintainerr.yml",
                        settings_file=settings_file,
                        dry_run=True,
                        check=True,
                        client_factory=lambda _u: client,
                    )
            self.assertEqual(rc, 2)
            self.assertEqual([c for c in client.calls if c[0] in ("PATCH", "PUT")], [])
            self.assertIsNone(client.settings["plex_auth_token"])

            # 2. Apply converges all settings, services, and rule groups.
            buf = io.StringIO()
            with mock.patch.object(maintainerr_apply, "_probe_status", return_value={"status": 1}):
                with contextlib.redirect_stdout(buf):
                    rc = maintainerr_apply.apply_maintainerr(
                        repo_root=REPO_ROOT,
                        env=env,
                        url="http://127.0.0.1:6246",
                        config_yml=REPO_ROOT / "maintainerr.yml",
                        settings_file=settings_file,
                        dry_run=False,
                        check=False,
                        client_factory=lambda _u: client,
                    )
            self.assertEqual(rc, 0)
            self.assertEqual(client.settings["applicationUrl"], "https://maintainerr.example.com")
            self.assertFalse(client.settings["telemetryEnabled"])
            self.assertEqual(len(client.radarr), 1)
            self.assertEqual(len(client.sonarr), 1)
            self.assertEqual(len(client.rule_groups), 2)

            # Verify no secret values leaked to stdout.
            out = buf.getvalue()
            for secret in env.values():
                self.assertNotIn(secret, out)
            self.assertNotIn("ov-secret-xyz", out)

            # Verify Plex token was posted BEFORE PATCH /api/settings.
            tok_idx = client.calls.index(("POST", "/api/settings/plex/token"))
            patch_idx = client.calls.index(("PATCH", "/api/settings"))
            self.assertLess(tok_idx, patch_idx)

            # 3. Second dry-run --check reports zero drift (exit 0) and zero writes.
            client.calls.clear()
            with mock.patch.object(maintainerr_apply, "_probe_status", return_value={"status": 1}):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = maintainerr_apply.apply_maintainerr(
                        repo_root=REPO_ROOT,
                        env=env,
                        url="http://127.0.0.1:6246",
                        config_yml=REPO_ROOT / "maintainerr.yml",
                        settings_file=settings_file,
                        dry_run=True,
                        check=True,
                        client_factory=lambda _u: client,
                    )
            self.assertEqual(rc, 0)
            self.assertEqual([c for c in client.calls if c[0] in ("PUT", "PATCH")], [])

            # 4. Mutate a collection setting to simulate UI drift -> --apply updates via PUT /api/rules.
            client.rule_groups[0]["collection"]["deleteAfterDays"] = 30
            client.calls.clear()
            with mock.patch.object(maintainerr_apply, "_probe_status", return_value={"status": 1}):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = maintainerr_apply.apply_maintainerr(
                        repo_root=REPO_ROOT,
                        env=env,
                        url="http://127.0.0.1:6246",
                        config_yml=REPO_ROOT / "maintainerr.yml",
                        settings_file=settings_file,
                        dry_run=False,
                        check=False,
                        client_factory=lambda _u: client,
                    )
            self.assertEqual(rc, 0)
            self.assertIn(("PUT", "/api/rules"), client.calls)
            self.assertEqual(client.rule_groups[0]["collection"]["deleteAfterDays"], 14)


if __name__ == "__main__":
    unittest.main()
