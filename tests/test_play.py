"""Tests for the stremio.play TV launch (Home Assistant is stubbed, no runtime required)."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "stremio"
NAME = "stremio_under_test"
TV = "remote.tv"


class _Coordinator:
    def __class_getitem__(cls, _item):
        return cls


def _load():
    stubs = {
        name: MagicMock()
        for name in (
            "aiohttp",
            "voluptuous",
            "homeassistant",
            "homeassistant.config_entries",
            "homeassistant.const",
            "homeassistant.core",
            "homeassistant.helpers",
            "homeassistant.helpers.aiohttp_client",
            "homeassistant.helpers.update_coordinator",
            "homeassistant.util",
        )
    }
    stubs["homeassistant.const"].STATE_UNAVAILABLE = "unavailable"
    stubs["homeassistant.helpers.update_coordinator"].DataUpdateCoordinator = _Coordinator
    stubs["aiohttp"].ClientError = Exception
    spec = importlib.util.spec_from_file_location(
        NAME, PKG / "__init__.py", submodule_search_locations=[str(PKG)]
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {**stubs, NAME: module}):
        spec.loader.exec_module(module)
    return module


S = _load()


class TestPlay(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.state: str | None = "on"
        self.wakes = True
        self.calls: list[dict] = []
        self.call_kwargs: list[dict] = []
        self.context = object()
        self.clock = 1000.0

        async def service(_domain, _service, data, **_kw):
            self.calls.append(data)
            self.call_kwargs.append(_kw)
            if _service == "turn_on" and self.wakes:
                self.state = "on"

        async def sleep(seconds):
            self.clock += seconds

        self.hass = MagicMock()
        self.hass.services.async_call = service
        self.hass.states.get = lambda _e: self.state and types.SimpleNamespace(state=self.state)
        self.entry = types.SimpleNamespace(data={"tv_remote_entity": TV}, options={})
        item = {"entry": self.entry, "coordinator": MagicMock(), "last_launch": ("", "", 0.0)}
        self.hass.data = {S.DOMAIN: {"e": item}}

        for target, name, new in (
            (S, "resolve_target", AsyncMock(return_value=("stremio:///x", "Show S01E03", None))),
            (S, "asyncio", types.SimpleNamespace(sleep=sleep)),
            (S, "time", types.SimpleNamespace(monotonic=lambda: self.clock)),
        ):
            p = patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)

    async def play(self, data=None):
        return await S._async_handle_play(
            self.hass, types.SimpleNamespace(data=data or {}, context=self.context)
        )

    def launched(self) -> bool:
        return any("activity" in c for c in self.calls)

    async def test_unreachable_tv_fails_without_calling_it(self):
        for state in ("unavailable", None):
            with self.subTest(state=state):
                self.state = state
                res = await self.play()
                self.assertFalse(res["ok"])
                self.assertIn("can't reach", res["message"])
                self.assertEqual(self.calls, [])

    async def test_tv_that_does_not_wake_fails(self):
        self.state, self.wakes = "off", False
        res = await self.play()
        self.assertFalse(res["ok"])
        self.assertIn("did not turn on", res["message"])
        self.assertFalse(self.launched())
        self.wakes = True
        self.assertTrue((await self.play())["message"].startswith("Turned on"))  # asking again tries again

    async def test_off_tv_wakes_and_launches(self):
        self.state = "off"
        res = await self.play()
        self.assertTrue(res["ok"])
        self.assertTrue(res["message"].startswith("Turned on the TV and opened"))
        self.assertTrue(self.launched())
        self.assertTrue(all(kw.get("context") is self.context for kw in self.call_kwargs))

    async def test_on_tv_launches_and_dedupes(self):
        self.assertTrue((await self.play())["message"].startswith("Opened"))
        self.assertTrue(all(kw.get("context") is self.context for kw in self.call_kwargs))
        self.hass.data[S.DOMAIN]["e"]["last_launch"] = (TV, "stremio:///x", self.clock)
        self.assertTrue((await self.play())["message"].startswith("Already opening"))

    async def test_all_remote_calls_receive_context(self):
        self.entry.data["auto_select_ms"] = 500
        # was_off=True exercises wake turn_on, launch turn_on, and DPAD_CENTER send_command
        self.state = "off"
        res = await self.play()
        self.assertTrue(res["ok"])
        self.assertEqual(len(self.calls), 3)
        self.assertTrue(all(kw.get("context") is self.context for kw in self.call_kwargs))

        # was_off=False exercises pre-launch BACK send_command, launch turn_on, and DPAD_CENTER send_command
        self.calls.clear()
        self.call_kwargs.clear()
        self.hass.data[S.DOMAIN]["e"]["last_launch"] = ("", "", 0.0)
        self.state = "on"
        res = await self.play()
        self.assertTrue(res["ok"])
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[0].get("command"), "BACK")
        self.assertIn("activity", self.calls[1])
        self.assertEqual(self.calls[2].get("command"), "DPAD_CENTER")
        self.assertTrue(all(kw.get("context") is self.context for kw in self.call_kwargs))

    async def test_service_keeps_tv_remote_entity_override(self):
        override = "remote.bedroom_tv"
        res = await self.play({"tv_remote_entity": override})
        self.assertTrue(res["ok"])
        self.assertTrue(self.calls)
        self.assertTrue(all(c.get("entity_id") == override for c in self.calls))
        self.assertTrue(all(kw.get("context") is self.context for kw in self.call_kwargs))


if __name__ == "__main__":
    unittest.main()
