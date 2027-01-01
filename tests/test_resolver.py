"""Unit tests for custom_components.stremio.resolver (no HA runtime required)."""

from __future__ import annotations

import asyncio
import datetime
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import aiohttp  # noqa: F401
except ModuleNotFoundError:
    _aio = types.ModuleType("aiohttp")
    _aio.ClientError = type("ClientError", (Exception,), {})
    _aio.ClientSession = object
    _aio.ClientTimeout = lambda **kw: kw
    sys.modules["aiohttp"] = _aio

# Load resolver without importing homeassistant via __init__.py
pkg = types.ModuleType("custom_components.stremio")
pkg.__path__ = [str(ROOT / "custom_components" / "stremio")]
sys.modules["custom_components"] = types.ModuleType("custom_components")
sys.modules["custom_components"].__path__ = [str(ROOT / "custom_components")]
sys.modules["custom_components.stremio"] = pkg

from custom_components.stremio import resolver as R  # noqa: E402


class TestStremioResolver(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_fetch = R.fetch_library
        self._orig_meta = R.cinemeta_meta
        self._orig_search = R.cinemeta_search_candidates

        self.library = [
            {
                "_id": "tt2575988",
                "type": "series",
                "name": "Silicon Valley",
                "state": {
                    "lastWatched": "2026-12-20T18:00:00.000Z",
                    "video_id": "tt2575988:3:9",
                    "timeOffset": 900000,
                    "duration": 1800000,
                    "flaggedWatched": 1,  # Stremio sets this early mid-episode
                },
            },
            {
                "_id": "tt13706018",
                "type": "series",
                "name": "Spy x Family",
                "state": {
                    "lastWatched": "2026-12-20T19:00:00.000Z",
                    "video_id": "tt13706018:2:2",
                    "timeOffset": 1410000,
                    "duration": 1440000,
                    "flaggedWatched": 1,
                },
            },
            {
                "_id": "tt6225520",
                "type": "movie",
                "name": "The Man Who Invented Christmas",
                "state": {
                    "lastWatched": "2026-12-19T20:00:00.000Z",
                    "timeOffset": 1800000,
                    "duration": 6200000,
                    "flaggedWatched": 0,
                },
            },
            {
                "_id": "tt0386676",
                "type": "series",
                "name": "The Office",
                "state": {
                    "lastWatched": "2026-12-10T10:00:00.000Z",
                    "video_id": "tt0386676:9:23",
                    "timeOffset": 100000,
                    "duration": 1300000,
                },
            },
            {
                "_id": "tt0290978",
                "type": "series",
                "name": "The Office",
                "state": {
                    "lastWatched": "2025-01-01T10:00:00.000Z",
                    "video_id": "tt0290978:1:2",
                    "timeOffset": 100000,
                    "duration": 1800000,
                },
            },
        ]

        async def _fake_fetch(_s, _tok):
            return list(self.library)

        async def _fake_meta(_s, _mtype, imdb_id):
            metas = {
                "tt2575988": {
                    "year": "2014",
                    "videos": [
                        {"season": 1, "episode": 1, "released": "2014-04-06T00:00:00.000Z"},
                        {"season": 3, "episode": 8, "released": "2016-06-12T00:00:00.000Z"},
                        {"season": 3, "episode": 9, "released": "2016-06-19T00:00:00.000Z"},
                        {"season": 3, "episode": 10, "released": "2016-06-26T00:00:00.000Z"},
                        {"season": 4, "episode": 1, "released": "2017-04-23T00:00:00.000Z"},
                        {"season": 6, "episode": 7, "released": "2019-12-08T00:00:00.000Z"},
                    ],
                },
                "tt13706018": {
                    "year": "2022",
                    "videos": [
                        {"season": 2, "episode": 2, "released": "2023-10-14T00:00:00.000Z"},
                        {"season": 2, "episode": 3, "released": "2023-10-21T00:00:00.000Z"},
                    ],
                },
                "tt0386676": {"year": "2005", "videos": []},
                "tt0290978": {"year": "2001", "videos": []},
                "tt8880001": {
                    "year": "2022",
                    "videos": [{"season": 1, "episode": 1, "released": "2022-02-18T00:00:00.000Z"}],
                },
            }
            return metas.get(imdb_id)

        async def _fake_search(_s, title, media_type="", prefer_series=False):
            q = R.norm_title(title)
            if q == "severance":
                return [{"id": "tt8880001", "type": "series", "name": "Severance", "releaseInfo": "2022"}]
            if q == "dune":
                return [
                    {"id": "tt1160419", "type": "movie", "name": "Dune", "releaseInfo": "2021"},
                    {"id": "tt0087182", "type": "movie", "name": "Dune", "releaseInfo": "1984"},
                ]
            return []

        R.fetch_library = _fake_fetch
        R.cinemeta_meta = _fake_meta
        R.cinemeta_search_candidates = _fake_search

    def tearDown(self) -> None:
        R.fetch_library = self._orig_fetch
        R.cinemeta_meta = self._orig_meta
        R.cinemeta_search_candidates = self._orig_search

    def _run(self, coro):
        return asyncio.run(coro)

    def test_linked_account_starts_series_outside_library_at_first_episode(self):
        url, desc, _ = self._run(R.resolve_target(None, {"title": "Severance"}, "tok"))
        self.assertEqual(url, "stremio:///detail/series/tt8880001/tt8880001:1:1?autoPlay=true")
        self.assertIn("season 1 episode 1", desc)

    def test_resume_ignores_early_flagged_watched(self):
        url, desc, _ = self._run(R.resolve_target(None, {"title": "Silicon Valley"}, "tok"))
        self.assertEqual(url, "stremio:///detail/series/tt2575988/tt2575988:3:9?autoPlay=true")
        self.assertIn("season 3 episode 9", desc)

    def test_completion_boundary(self):
        state = {"duration": 10000, "flaggedWatched": 1}
        self.assertFalse(R.is_finished(dict(state, timeOffset=8999)))
        self.assertTrue(R.is_finished(dict(state, timeOffset=9000)))

    def test_finished_episode_advances_to_next(self):
        self.library[1]["state"]["timeOffset"] = 1339200  # 93%
        url, desc, _ = self._run(R.resolve_target(None, {"title": "Spy x Family"}, "tok"))
        self.assertEqual(url, "stremio:///detail/series/tt13706018/tt13706018:2:3?autoPlay=true")
        self.assertIn("season 2 episode 3", desc)

    def test_continue_watching_movie_filter(self):
        url, desc, _ = self._run(R.resolve_target(None, {"media_type": "movie"}, "tok"))
        self.assertEqual(url, "stremio:///detail/movie/tt6225520/tt6225520?autoPlay=true")
        self.assertEqual(desc, "The Man Who Invented Christmas")

    def test_episode_offset_and_modes(self):
        url, _, _ = self._run(R.resolve_target(None, {"title": "Silicon Valley", "episode_offset": -1}, "tok"))
        self.assertEqual(url, "stremio:///detail/series/tt2575988/tt2575988:3:8?autoPlay=true")
        url, _, _ = self._run(R.resolve_target(None, {"title": "Silicon Valley", "mode": "latest"}, "tok"))
        self.assertEqual(url, "stremio:///detail/series/tt2575988/tt2575988:6:7?autoPlay=true")
        url, _, _ = self._run(R.resolve_target(None, {"title": "Silicon Valley", "mode": "first_episode"}, "tok"))
        self.assertEqual(url, "stremio:///detail/series/tt2575988/tt2575988:1:1?autoPlay=true")
        url, desc, _ = self._run(R.resolve_target(None, {"title": "Silicon Valley", "auto_play": False}, "tok"))
        self.assertEqual(url, "stremio:///detail/series/tt2575988/tt2575988:3:9")
        self.assertIn("stream list", desc)

    def test_disambiguation_and_year(self):
        url, desc, _ = self._run(R.resolve_target(None, {"title": "The Office"}, "tok"))
        self.assertIsNone(url)
        self.assertIn("2005", desc)
        self.assertIn("2001", desc)

        url, _, _ = self._run(R.resolve_target(None, {"title": "The Office", "year": 2005}, "tok"))
        self.assertEqual(url, "stremio:///detail/series/tt0386676/tt0386676:9:23?autoPlay=true")

        url, desc, _ = self._run(R.resolve_target(None, {"title": "Dune"}, "tok"))
        self.assertIsNone(url)
        self.assertIn("2021", desc)
        self.assertIn("1984", desc)

        url, _, _ = self._run(R.resolve_target(None, {"title": "Dune", "year": 2021}, "tok"))
        self.assertEqual(url, "stremio:///detail/movie/tt1160419/tt1160419?autoPlay=true")

    def test_mode_info_and_not_found(self):
        url, desc, _ = self._run(R.resolve_target(None, {"title": "The Office", "mode": "info"}, "tok"))
        self.assertIsNone(url)
        self.assertIn("[2005]", desc)
        self.assertIn("[2001]", desc)

        url, desc, _ = self._run(R.resolve_target(None, {"title": "Nonexistent XYZ 99999"}, "tok"))
        self.assertIsNone(url)
        self.assertIn("Could not find", desc)

    def test_library_match_needs_the_right_words(self):
        names = ["Up", "It", "Dune", "Her", "Amélie", "Spider-Man: Far from Home", "Toy Story 4", "Sherlock",
                 "Rick and Morty", "進撃の巨人", "Доктор Хаус", "Čefurji raus!", "The Lord of the Rings: The Rings of Power"]
        lib = [{"_id": f"tt{i}", "type": "movie", "name": n, "state": {}} for i, n in enumerate(names)]
        for asked, want in {
            "Supernatural": None, "It Follows": None, "Dune Part Two": None, "Hercules": None,
            "Spider-Man Homecoming": None, "Toy Story 3": None, "???": None,
            "amelie": "Amélie", "cefurji raus": "Čefurji raus!", "進撃の巨人": "進撃の巨人", "доктор хаус": "Доктор Хаус",
            "play the movie Up": "Up", "Sherlok": "Sherlock", "rick morty": "Rick and Morty",
            "rings of power": "The Lord of the Rings: The Rings of Power", "Toy Story": "Toy Story 4",
        }.items():
            with self.subTest(asked=asked):
                self.assertEqual([c["name"] for c in R.match_library_candidates(lib, asked)], [want] if want else [])

    def test_format_and_summarize_recent(self):
        now = datetime.datetime(2026, 12, 20, 21, 0, tzinfo=datetime.timezone.utc)
        text = R.format_recent(self.library, limit=3, now=now)
        self.assertTrue(text.startswith("Stremio recent: Spy x Family (series, S02E02, done, today); "))
        self.assertIn("Silicon Valley (series, S03E09, 50%, today)", text)

        items = R.summarize_recent(self.library, limit=3)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[1]["name"], "Silicon Valley")
        self.assertEqual(items[1]["progress_pct"], 50)
        self.assertFalse(items[1]["finished"])
        self.assertEqual(items[1]["poster"], "https://images.metahub.space/poster/medium/tt2575988/img")

    def _fake_session(self, status: int, json_body=None, json_exc: Exception | None = None):
        class _Resp:
            def __init__(self) -> None:
                self.status = status

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                return False

            async def json(self, content_type=None):
                if json_exc is not None:
                    raise json_exc
                return json_body

        class _Session:
            def post(self, *_args, **_kwargs):
                return _Resp()

        return _Session()

    def test_login_and_fetch_library_error_classification(self):
        real_fetch = self._orig_fetch
        for status in (429, 500, 502, 503, 504, 404):
            session = self._fake_session(status, {"error": "server"})
            with self.subTest(endpoint="login", status=status):
                with self.assertRaises(R.StremioConnectionError):
                    self._run(R.login(session, "a@b.c", "pw"))
            with self.subTest(endpoint="fetch_library", status=status):
                with self.assertRaises(R.StremioConnectionError):
                    self._run(real_fetch(session, "tok"))

        for status in (401, 403):
            session = self._fake_session(status, {"error": "unauthorized"})
            with self.subTest(endpoint="login", status=status):
                with self.assertRaises(R.StremioAuthError):
                    self._run(R.login(session, "a@b.c", "pw"))
            with self.subTest(endpoint="fetch_library", status=status):
                with self.assertRaises(R.StremioAuthError):
                    self._run(real_fetch(session, "tok"))

        err_session = self._fake_session(200, {"error": {"message": "bad"}})
        with self.assertRaises(R.StremioAuthError):
            self._run(R.login(err_session, "a@b.c", "pw"))
        with self.assertRaises(R.StremioAuthError):
            self._run(real_fetch(err_session, "tok"))

        bad_json = self._fake_session(200, json_exc=ValueError("bad json"))
        with self.assertRaises(R.StremioConnectionError):
            self._run(R.login(bad_json, "a@b.c", "pw"))
        with self.assertRaises(R.StremioConnectionError):
            self._run(real_fetch(bad_json, "tok"))

        non_dict = self._fake_session(200, ["unexpected"])
        with self.assertRaises(R.StremioConnectionError):
            self._run(R.login(non_dict, "a@b.c", "pw"))
        with self.assertRaises(R.StremioConnectionError):
            self._run(real_fetch(non_dict, "tok"))

        ok_login = self._fake_session(200, {"result": {"authKey": "secret-key"}})
        self.assertEqual(self._run(R.login(ok_login, "a@b.c", "pw")), "secret-key")

        ok_lib = self._fake_session(
            200,
            {
                "result": [
                    {"_id": "tt123", "type": "movie", "name": "Test Movie", "state": {}},
                    {"_id": "bad", "type": "other", "name": "Ignored"},
                ]
            },
        )
        self.assertEqual(len(self._run(real_fetch(ok_lib, "tok"))), 1)

    def test_resolve_target_library_error_messages(self):
        async def _conn_err(_s, _tok):
            raise R.StremioConnectionError("HTTP 503")

        async def _auth_err(_s, _tok):
            raise R.StremioAuthError("Stremio auth failed")

        R.fetch_library = _conn_err
        for args in ({"mode": "info"}, {}):
            with self.subTest(err="connection", args=args):
                url, desc, _ = self._run(R.resolve_target(None, args, "tok"))
                self.assertIsNone(url)
                self.assertIn("could not reach Stremio", desc)
                self.assertNotIn("auth key", desc.lower())

        R.fetch_library = _auth_err
        for args in ({"mode": "info"}, {}):
            with self.subTest(err="auth", args=args):
                url, desc, _ = self._run(R.resolve_target(None, args, "tok"))
                self.assertIsNone(url)
                self.assertIn("auth key", desc.lower())


if __name__ == "__main__":
    unittest.main()
