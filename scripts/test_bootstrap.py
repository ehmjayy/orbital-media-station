#!/usr/bin/env python3
"""Unit tests for scripts/bootstrap.py (stdlib unittest, no Docker required)."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bootstrap  # noqa: E402


class BootstrapUnitTests(unittest.TestCase):
    def test_is_placeholder(self) -> None:
        self.assertTrue(bootstrap.is_placeholder(None))
        self.assertTrue(bootstrap.is_placeholder(""))
        self.assertTrue(bootstrap.is_placeholder("   "))
        self.assertTrue(bootstrap.is_placeholder("your_radarr_api_key_here"))
        self.assertTrue(bootstrap.is_placeholder("your_plex_claim_here  # Get from https://plex.tv/claim"))
        self.assertTrue(bootstrap.is_placeholder("your_ivpn_assigned_address/32"))
        self.assertTrue(bootstrap.is_placeholder('"your_cloudflare_tunnel_token_here"'))

        self.assertFalse(bootstrap.is_placeholder("abc123def456"))
        self.assertFalse(bootstrap.is_placeholder("admin"))
        self.assertFalse(bootstrap.is_placeholder("p@ss#word123"))

    def test_update_env_keys_preserves_crlf_and_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ".env.secrets"
            raw = "\ufeff# comment\r\nKEEP=real_value\r\nREPLACE_ME=your_key_here\r\n".encode("utf-8")
            p.write_bytes(raw)

            changed = bootstrap.update_env_keys(p, {"REPLACE_ME": "new_secret", "ADDED_KEY": "added_val"})
            self.assertEqual(changed, ["ADDED_KEY", "REPLACE_ME"])

            out_bytes = p.read_bytes()
            self.assertTrue(out_bytes.startswith(b"\xef\xbb\xbf"))
            out_text = out_bytes.decode("utf-8-sig")
            self.assertIn("\r\n", out_text)
            self.assertNotIn("\n\n", out_text.replace("\r\n", ""))
            parsed = bootstrap.parse_env_file(p)
            self.assertEqual(parsed["KEEP"], "real_value")
            self.assertEqual(parsed["REPLACE_ME"], "new_secret")
            self.assertEqual(parsed["ADDED_KEY"], "added_val")

    def test_init_secrets_idempotent_and_secret_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            sec_path = repo / ".env.secrets"
            sec_path.write_text(
                "\n".join(
                    [
                        "WIREGUARD_PRIVATE_KEY=your_ivpn_wireguard_private_key",
                        "PROWLARR_API_KEY=existing_prowlarr_key",
                        "RADARR_API_KEY=your_radarr_api_key_here",
                        "SONARR_API_KEY=",
                        "BAZARR_API_KEY=your_bazarr_api_key_here",
                        "RADARR_AUTH_USERNAME=custom_user",
                        "RADARR_AUTH_PASSWORD=your_radarr_auth_password_here",
                        "PROWLARR_AUTH_USERNAME=your_prowlarr_auth_username_here",
                        "PROWLARR_AUTH_PASSWORD=your_prowlarr_auth_password_here",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bootstrap.cmd_init_secrets(repo_root=repo, dry_run=True)
            self.assertEqual(rc, 0)
            self.assertIn("your_radarr_api_key_here", sec_path.read_text(encoding="utf-8"))

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = bootstrap.cmd_init_secrets(repo_root=repo, dry_run=False)
            self.assertEqual(rc, 0)

            parsed = bootstrap.parse_env_file(sec_path)
            self.assertEqual(parsed["PROWLARR_API_KEY"], "existing_prowlarr_key")
            self.assertEqual(parsed["RADARR_AUTH_USERNAME"], "custom_user")
            self.assertEqual(parsed["PROWLARR_AUTH_USERNAME"], "admin")
            self.assertEqual(parsed["WIREGUARD_PRIVATE_KEY"], "your_ivpn_wireguard_private_key")
            self.assertEqual(len(parsed["RADARR_API_KEY"]), 32)
            self.assertEqual(len(parsed["SONARR_API_KEY"]), 32)
            self.assertEqual(len(parsed["BAZARR_API_KEY"]), 32)
            self.assertGreaterEqual(len(parsed["RADARR_AUTH_PASSWORD"]), 24)

            # Ensure generated secret values were never printed to stdout.
            printed = buf.getvalue()
            for key in ("RADARR_API_KEY", "SONARR_API_KEY", "BAZARR_API_KEY", "RADARR_AUTH_PASSWORD"):
                self.assertNotIn(parsed[key], printed)

            # Second run must be a no-op.
            before = sec_path.read_bytes()
            with contextlib.redirect_stdout(io.StringIO()):
                bootstrap.cmd_init_secrets(repo_root=repo, dry_run=False)
            self.assertEqual(before, sec_path.read_bytes())

    def test_seed_api_keys_fresh_match_and_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_root = Path(tmp) / "config"
            sec = {
                "PROWLARR_API_KEY": "1" * 32,
                "RADARR_API_KEY": "2" * 32,
                "SONARR_API_KEY": "3" * 32,
                "BAZARR_API_KEY": "4" * 32,
            }

            with contextlib.redirect_stdout(io.StringIO()):
                bootstrap.ensure_api_keys_seeded(cfg_root, sec, dry_run=True)
            self.assertFalse((cfg_root / "radarr" / "config.xml").exists())
            self.assertFalse((cfg_root / "bazarr" / "config" / "config.yaml").exists())

            with contextlib.redirect_stdout(io.StringIO()):
                bootstrap.ensure_api_keys_seeded(cfg_root, sec, dry_run=False)

            radarr_root = ET.parse(cfg_root / "radarr" / "config.xml").getroot()
            self.assertEqual(radarr_root.findtext("ApiKey"), "2" * 32)
            bazarr_yaml = (cfg_root / "bazarr" / "config" / "config.yaml").read_text(encoding="utf-8")
            self.assertEqual(bootstrap._extract_yaml_auth_apikey(bazarr_yaml), "4" * 32)

            # Re-running with matching keys succeeds.
            with contextlib.redirect_stdout(io.StringIO()):
                bootstrap.ensure_api_keys_seeded(cfg_root, sec, dry_run=False)

            # Mismatch raises BootstrapError without printing secret values.
            bad_sec = dict(sec, RADARR_API_KEY="9" * 32)
            with self.assertRaises(bootstrap.BootstrapError) as ctx:
                with contextlib.redirect_stdout(io.StringIO()):
                    bootstrap.ensure_api_keys_seeded(cfg_root, bad_sec, dry_run=False)
            self.assertNotIn("2" * 32, str(ctx.exception))
            self.assertNotIn("9" * 32, str(ctx.exception))

    def test_selected_steps_filtering(self) -> None:
        self.assertEqual(
            bootstrap._selected_steps(["prereqs,up"], []),
            ["prereqs", "up"],
        )
        self.assertNotIn("tunnel-up", bootstrap._selected_steps([], ["tunnel-up"]))
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap._selected_steps(["nonexistent-step"], [])

    def test_overseerr_skips_when_uninitialized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            cfg_root = repo / "config"
            (repo / ".env.config").write_text(f"CONFIG_ROOT={cfg_root.as_posix()}\n", encoding="utf-8")
            (cfg_root / "overseerr").mkdir(parents=True)
            (cfg_root / "overseerr" / "settings.json").write_text(
                json.dumps({"public": {"initialized": False}}),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                bootstrap.step_overseerr_apply(repo_root=repo, dry_run=False)
            self.assertIn("[skip]", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
