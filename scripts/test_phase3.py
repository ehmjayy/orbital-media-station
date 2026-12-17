#!/usr/bin/env python3
"""Unit tests for Phase 3 appliers and qBittorrent init config logic (stdlib only)."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import importlib.util  # noqa: E402


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bazarr_apply = _load_module("bazarr_apply", REPO_ROOT / "scripts" / "bazarr-apply.py")


def _extract_qbt_python() -> str:
    text = (REPO_ROOT / "scripts" / "qbittorrent-init" / "91-configure-qbt.sh").read_text(encoding="utf-8")
    marker = "exec /usr/bin/python3 - << 'PY'\n"
    start = text.index(marker) + len(marker)
    end = text.rindex("\nPY")
    return text[start:end]


class BazarrApplyUnitTests(unittest.TestCase):
    def test_is_placeholder(self) -> None:
        self.assertTrue(bazarr_apply._is_placeholder(None))
        self.assertTrue(bazarr_apply._is_placeholder(""))
        self.assertTrue(bazarr_apply._is_placeholder("your_opensubtitles_com_username"))
        self.assertFalse(bazarr_apply._is_placeholder("Ehmjay"))

    def test_apply_bazarr_sends_embeddedsubtitles_and_skips_placeholder_oscom(self) -> None:
        posts: list[list[tuple[str, str]]] = []

        def fake_post(url: str, api_key: str, fields: list[tuple[str, str]]) -> None:
            posts.append(fields)

        def fake_get(url: str, api_key: str):
            if url.endswith("/system/languages/profiles"):
                return [{"profileId": 1, "name": "English"}]
            if url.endswith("/badges"):
                return {"sonarr_signalr": "LIVE", "radarr_signalr": "LIVE"}
            if url.endswith("/system/settings"):
                return {
                    "general": {
                        "enabled_integrations": ["radarr", "sonarr"],
                        "enabled_providers": ["embeddedsubtitles"],
                    }
                }
            return {}

        env = {
            "BAZARR_API_KEY": "b" * 32,
            "RADARR_API_KEY": "r" * 32,
            "SONARR_API_KEY": "s" * 32,
            "OPENSUBTITLES_USERNAME": "your_opensubtitles_com_username",
            "OPENSUBTITLES_PASSWORD": "your_opensubtitles_com_password",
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
        self.assertEqual(len(posts), 1)
        providers = [v for k, v in posts[0] if k == "settings-general-enabled_providers"]
        self.assertEqual(providers, ["embeddedsubtitles"])
        self.assertIn(("settings-general-use_embedded_subs", "true"), posts[0])

    def test_apply_bazarr_includes_opensubtitlescom_when_configured(self) -> None:
        posts: list[list[tuple[str, str]]] = []

        def fake_post(url: str, api_key: str, fields: list[tuple[str, str]]) -> None:
            posts.append(fields)

        def fake_get(url: str, api_key: str):
            if url.endswith("/system/languages/profiles"):
                return [{"profileId": 1, "name": "English"}]
            if url.endswith("/badges"):
                return {"sonarr_signalr": "LIVE", "radarr_signalr": "LIVE"}
            if url.endswith("/system/settings"):
                return {
                    "general": {
                        "enabled_integrations": ["radarr", "sonarr"],
                        "enabled_providers": ["embeddedsubtitles", "opensubtitlescom"],
                    }
                }
            return {}

        env = {
            "BAZARR_API_KEY": "b" * 32,
            "RADARR_API_KEY": "r" * 32,
            "SONARR_API_KEY": "s" * 32,
            "OPENSUBTITLES_USERNAME": "realuser",
            "OPENSUBTITLES_PASSWORD": "realpassword",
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
        self.assertEqual(len(posts), 2)
        oscom_keys = [k for k, _ in posts[1]]
        self.assertEqual(
            oscom_keys,
            [
                "settings-general-enabled_providers",
                "settings-general-enabled_providers",
                "settings-opensubtitlescom-username",
                "settings-opensubtitlescom-password",
            ],
        )


class QBittorrentInitUnitTests(unittest.TestCase):
    def test_pbkdf2_and_ini_idempotent(self) -> None:
        code = _extract_qbt_python()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            conf_path = tmp_dir / "qBittorrent.conf"
            cats_path = tmp_dir / "categories.json"
            conf_path.write_text(
                "[BitTorrent]\nSession\\Interface=tun0\nSession\\SSL\\Port=22744\n",
                encoding="utf-8",
            )
            cats_path.write_text(json.dumps({"extra": {"save_path": "/media/other"}}), encoding="utf-8")

            patched_code = code.replace(
                'Path("/config/qBittorrent/qBittorrent.conf")',
                f"Path({str(conf_path)!r})",
            ).replace(
                'Path("/config/qBittorrent/categories.json")',
                f"Path({str(cats_path)!r})",
            )

            env_patch = {
                "QBITTORRENT_USERNAME": "admin",
                "QBITTORRENT_PASSWORD": "super-secret-password",
            }
            with mock.patch.dict("os.environ", env_patch, clear=False):
                out1 = io.StringIO()
                with contextlib.redirect_stdout(out1):
                    exec(compile(patched_code, "91-configure-qbt.sh", "exec"), {})
                first_bytes = conf_path.read_bytes()

                # Second run must be a no-op (salt/hash does not churn, unmanaged keys preserved).
                out2 = io.StringIO()
                with contextlib.redirect_stdout(out2):
                    exec(compile(patched_code, "91-configure-qbt.sh", "exec"), {})
                second_bytes = conf_path.read_bytes()

            self.assertEqual(first_bytes, second_bytes)
            conf_text = conf_path.read_text(encoding="utf-8")
            self.assertIn("Session\\Interface=tun0", conf_text)
            self.assertIn("Session\\SSL\\Port=22744", conf_text)
            self.assertIn("Session\\DefaultSavePath=/media/downloads", conf_text)
            self.assertIn("Accepted=true", conf_text)
            self.assertIn("Username=admin", conf_text)
            self.assertNotIn("super-secret-password", conf_text)
            self.assertIn("already up to date", out2.getvalue())

            cats = json.loads(cats_path.read_text(encoding="utf-8"))
            self.assertIn("movies", cats)
            self.assertIn("tv", cats)
            self.assertIn("extra", cats)


if __name__ == "__main__":
    unittest.main()
