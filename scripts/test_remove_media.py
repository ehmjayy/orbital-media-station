"""Offline unit tests for scripts/remove-media.py safety invariants."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from argparse import Namespace
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent / "remove-media.py"
spec = importlib.util.spec_from_file_location("remove_media", SCRIPT_PATH)
assert spec and spec.loader
rm = importlib.util.module_from_spec(spec)
sys.modules["remove_media"] = rm
spec.loader.exec_module(rm)


def _args(**overrides) -> Namespace:
    defaults = {
        "mode": "request-only",
        "title": None,
        "year": None,
        "type": None,
        "tmdb": None,
        "tvdb": None,
        "request_id": None,
        "user": None,
        "season": None,
        "blocklist": False,
        "keep_unmonitored": False,
        "allow_partial_tv": False,
        "apply": False,
    }
    defaults.update(overrides)
    return Namespace(**defaults)


class _DummyClients:
    overseerr = None
    radarr = None
    sonarr = None
    qbt = None
    maintainerr = None
    plex = None


class RemoveMediaPlanTests(unittest.TestCase):
    def test_request_only_blocks_available_movie(self) -> None:
        target = {
            "mediaType": "movie",
            "title": "Done Movie",
            "year": 2024,
            "tmdbId": 100,
            "tvdbId": None,
            "ov_media": {"id": 10, "status": 5},
            "all_requests": [{"id": 1, "status": 5, "requestedBy": {"id": 2, "displayName": "Alice"}}],
            "target_requests": [{"id": 1, "status": 5, "requestedBy": {"id": 2, "displayName": "Alice"}}],
            "radarr_movie": {"id": 50, "title": "Done Movie", "hasFile": True, "monitored": True},
            "sonarr_series": None,
            "queue_matches": [],
            "qbt_matches": [],
            "plex_matches": [{"ratingKey": "99", "sectionId": "1", "files": ["/media/movies/Done.mkv"]}],
            "maintainerr_collection_matches": [],
            "maintainerr_exclusion_matches": [],
        }
        plan = rm._build_plan(_DummyClients(), target, _args(mode="request-only"))
        self.assertGreaterEqual(len(plan["blockers"]), 3)

    def test_request_only_cancels_incomplete_movie_and_keeps_delete_files_false(self) -> None:
        target = {
            "mediaType": "movie",
            "title": "Stuck Movie",
            "year": 2026,
            "tmdbId": 200,
            "tvdbId": None,
            "ov_media": {"id": 20, "status": 3},
            "all_requests": [{"id": 7, "status": 2, "requestedBy": {"id": 3, "displayName": "Bob"}}],
            "target_requests": [{"id": 7, "status": 2, "requestedBy": {"id": 3, "displayName": "Bob"}}],
            "radarr_movie": {"id": 60, "title": "Stuck Movie", "hasFile": False, "monitored": True},
            "sonarr_series": None,
            "queue_matches": [{"id": 900, "movieId": 60, "title": "Stuck.1080p", "downloadId": "ABCD1234"}],
            "qbt_matches": [
                {"hash": "abcd1234", "name": "Stuck.1080p", "progress": 0.12, "state": "stalledDL"},
            ],
            "plex_matches": [],
            "maintainerr_collection_matches": [],
            "maintainerr_exclusion_matches": [],
        }
        plan = rm._build_plan(_DummyClients(), target, _args(mode="request-only", blocklist=True))
        self.assertEqual(plan["blockers"], [])
        steps = [a["step"] for a in plan["actions"]]
        self.assertEqual(
            steps,
            ["arr_queue_delete", "qbt_delete", "overseerr_request_delete", "overseerr_media_delete", "radarr_delete"],
        )
        radarr_del = next(a for a in plan["actions"] if a["step"] == "radarr_delete")
        self.assertFalse(radarr_del["deleteFiles"])
        q_del = next(a for a in plan["actions"] if a["step"] == "arr_queue_delete")
        self.assertTrue(q_del["blocklist"])

    def test_request_only_preserves_arr_when_other_user_requested(self) -> None:
        r_bob = {"id": 7, "status": 2, "requestedBy": {"id": 3, "displayName": "Bob"}}
        r_carol = {"id": 8, "status": 2, "requestedBy": {"id": 4, "displayName": "Carol"}}
        target = {
            "mediaType": "movie",
            "title": "Shared Movie",
            "year": 2026,
            "tmdbId": 300,
            "tvdbId": None,
            "ov_media": {"id": 30, "status": 3},
            "all_requests": [r_bob, r_carol],
            "target_requests": [r_bob],
            "radarr_movie": {"id": 70, "title": "Shared Movie", "hasFile": False, "monitored": True},
            "sonarr_series": None,
            "queue_matches": [{"id": 901, "movieId": 70, "title": "Shared.1080p", "downloadId": "1111"}],
            "qbt_matches": [{"hash": "1111", "name": "Shared.1080p", "progress": 0.4, "state": "downloading"}],
            "plex_matches": [],
            "maintainerr_collection_matches": [],
            "maintainerr_exclusion_matches": [],
        }
        plan = rm._build_plan(_DummyClients(), target, _args(mode="request-only", request_id=7))
        self.assertEqual(plan["blockers"], [])
        self.assertEqual([a["step"] for a in plan["actions"]], ["overseerr_request_delete"])

    def test_request_only_blocks_partial_tv_without_flag_and_allows_with_flag(self) -> None:
        req = {
            "id": 12,
            "status": 2,
            "requestedBy": {"id": 2, "displayName": "Alice"},
            "seasons": [{"seasonNumber": 1, "status": 5}, {"seasonNumber": 2, "status": 2}],
        }
        target = {
            "mediaType": "tv",
            "title": "Half Show",
            "year": 2023,
            "tmdbId": 400,
            "tvdbId": 401,
            "ov_media": {"id": 40, "status": 4},
            "all_requests": [req],
            "target_requests": [req],
            "radarr_movie": None,
            "sonarr_series": {
                "id": 15,
                "title": "Half Show",
                "statistics": {"episodeFileCount": 10},
                "seasons": [
                    {"seasonNumber": 1, "statistics": {"episodeFileCount": 10}},
                    {"seasonNumber": 2, "statistics": {"episodeFileCount": 0}},
                ],
            },
            "queue_matches": [{"id": 500, "seriesId": 15, "seasonNumber": 2, "title": "Half.S02", "downloadId": "2222"}],
            "qbt_matches": [{"hash": "2222", "name": "Half.S02", "progress": 0.0, "state": "stalledDL"}],
            "plex_matches": [{"ratingKey": "555", "sectionId": "2", "files": []}],
            "maintainerr_collection_matches": [],
            "maintainerr_exclusion_matches": [],
        }
        blocked = rm._build_plan(_DummyClients(), target, _args(mode="request-only"))
        self.assertTrue(blocked["blockers"])

        allowed = rm._build_plan(_DummyClients(), target, _args(mode="request-only", allow_partial_tv=True))
        self.assertEqual(allowed["blockers"], [])
        steps = [a["step"] for a in allowed["actions"]]
        self.assertIn("arr_queue_delete", steps)
        self.assertIn("overseerr_request_delete", steps)
        self.assertIn("sonarr_unmonitor_seasons", steps)
        self.assertNotIn("sonarr_delete", steps)
        self.assertNotIn("overseerr_media_delete", steps)

    def test_full_mode_blocks_plex_only_item(self) -> None:
        target = {
            "mediaType": "movie",
            "title": "Prestack Classic",
            "year": 1999,
            "tmdbId": 500,
            "tvdbId": None,
            "ov_media": None,
            "all_requests": [],
            "target_requests": [],
            "radarr_movie": None,
            "sonarr_series": None,
            "queue_matches": [],
            "qbt_matches": [],
            "plex_matches": [{"ratingKey": "777", "sectionId": "1", "files": ["D:\\media\\movies\\Classic.mkv"]}],
            "maintainerr_collection_matches": [],
            "maintainerr_exclusion_matches": [],
        }
        plan = rm._build_plan(_DummyClients(), target, _args(mode="full"))
        self.assertTrue(any("Plex-only" in b for b in plan["blockers"]))

    def test_full_mode_orders_cleanup_and_includes_maintainerr_and_plex(self) -> None:
        target = {
            "mediaType": "movie",
            "title": "Remove Me",
            "year": 2022,
            "tmdbId": 600,
            "tvdbId": None,
            "ov_media": {"id": 60, "status": 5},
            "all_requests": [{"id": 22, "status": 5, "requestedBy": {"id": 2, "displayName": "Alice"}}],
            "target_requests": [{"id": 22, "status": 5, "requestedBy": {"id": 2, "displayName": "Alice"}}],
            "radarr_movie": {"id": 88, "title": "Remove Me", "hasFile": True, "statistics": {"sizeOnDisk": 1024**3}},
            "sonarr_series": None,
            "queue_matches": [{"id": 12, "movieId": 88, "title": "RemoveMe", "downloadId": "beef"}],
            "qbt_matches": [{"hash": "beef", "name": "RemoveMe", "progress": 1.0, "state": "stalledUP"}],
            "plex_matches": [{"ratingKey": "888", "sectionId": "1", "files": ["D:\\media\\movies\\RemoveMe.mkv"]}],
            "maintainerr_collection_matches": [{"collectionId": 1, "collectionTitle": "Leaving Soon", "mediaServerId": "888"}],
            "maintainerr_exclusion_matches": [{"id": 5, "mediaServerId": "888"}],
        }
        plan = rm._build_plan(_DummyClients(), target, _args(mode="full"))
        self.assertEqual(plan["blockers"], [])
        self.assertEqual(
            [a["step"] for a in plan["actions"]],
            [
                "arr_queue_delete",
                "qbt_delete",
                "overseerr_request_delete",
                "overseerr_media_delete",
                "radarr_delete",
                "maintainerr_collection_remove",
                "maintainerr_exclusion_delete",
                "plex_refresh",
            ],
        )
        radarr_del = next(a for a in plan["actions"] if a["step"] == "radarr_delete")
        self.assertTrue(radarr_del["deleteFiles"])

    def test_request_only_skips_completed_qbt_torrent(self) -> None:
        target = {
            "mediaType": "movie",
            "title": "Edge Case",
            "year": 2026,
            "tmdbId": 700,
            "tvdbId": None,
            "ov_media": {"id": 70, "status": 3},
            "all_requests": [{"id": 31, "status": 2, "requestedBy": {"id": 2, "displayName": "Alice"}}],
            "target_requests": [{"id": 31, "status": 2, "requestedBy": {"id": 2, "displayName": "Alice"}}],
            "radarr_movie": {"id": 91, "title": "Edge Case", "hasFile": False, "monitored": True},
            "sonarr_series": None,
            "queue_matches": [{"id": 44, "movieId": 91, "title": "EdgeCase", "downloadId": "cafe"}],
            "qbt_matches": [{"hash": "cafe", "name": "EdgeCase", "progress": 1.0, "state": "uploading"}],
            "plex_matches": [],
            "maintainerr_collection_matches": [],
            "maintainerr_exclusion_matches": [],
        }
        plan = rm._build_plan(_DummyClients(), target, _args(mode="request-only"))
        self.assertEqual(plan["blockers"], [])
        self.assertNotIn("qbt_delete", [a["step"] for a in plan["actions"]])


if __name__ == "__main__":
    unittest.main()
