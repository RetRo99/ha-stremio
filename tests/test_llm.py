"""Tests for the Stremio Assist LLM tool (Home Assistant and probatio are stubbed)."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "stremio"
PKG_NAME = "stremio_llm_under_test"


class _Tool:
    pass


class _ToolAnnotations:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs


class _ToolResult:
    def __init__(self, data=None, error=False) -> None:
        self.data = data
        self.error = error


def _load():
    probatio = types.ModuleType("probatio")
    probatio.Optional = lambda k: k
    probatio.In = lambda v: tuple(v)
    probatio.Schema = lambda d: d

    ha = types.ModuleType("homeassistant")
    ha_core = types.ModuleType("homeassistant.core")
    ha_core.HomeAssistant = object
    ha_core.callback = lambda fn: fn

    ha_components = types.ModuleType("homeassistant.components")
    ha_components_llm = types.ModuleType("homeassistant.components.llm")
    ha_components_llm.LLMTools = lambda tools, prompt: types.SimpleNamespace(tools=tools, prompt=prompt)

    ha_helpers = types.ModuleType("homeassistant.helpers")
    ha_helpers_llm = types.ModuleType("homeassistant.helpers.llm")
    ha_helpers_llm.Tool = _Tool
    ha_helpers_llm.ToolAnnotations = _ToolAnnotations
    ha_helpers_llm.ToolResult = _ToolResult
    ha_helpers_llm.ToolInput = object
    ha_helpers_llm.LLMContext = object

    pkg = types.ModuleType(PKG_NAME)
    pkg.__path__ = [str(PKG)]
    const = types.ModuleType(f"{PKG_NAME}.const")
    const.DOMAIN = "stremio"

    stubs = {
        "probatio": probatio,
        "homeassistant": ha,
        "homeassistant.core": ha_core,
        "homeassistant.components": ha_components,
        "homeassistant.components.llm": ha_components_llm,
        "homeassistant.helpers": ha_helpers,
        "homeassistant.helpers.llm": ha_helpers_llm,
        PKG_NAME: pkg,
        f"{PKG_NAME}.const": const,
    }

    spec = importlib.util.spec_from_file_location(f"{PKG_NAME}.llm", PKG / "llm.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {**stubs, f"{PKG_NAME}.llm": module}):
        spec.loader.exec_module(module)
    return module


L = _load()


class TestStremioPlayTool(unittest.IsolatedAsyncioTestCase):
    def test_tv_remote_entity_not_in_tool_parameters(self):
        self.assertNotIn("tv_remote_entity", L.StremioPlayTool.parameters)

    async def test_async_call_strips_tv_remote_entity_and_preserves_context(self):
        tool = L.StremioPlayTool()
        hass = MagicMock()
        hass.services.async_call = AsyncMock(return_value={"ok": True, "message": "Opened."})
        ctx = object()
        llm_context = types.SimpleNamespace(context=ctx)
        tool_input = types.SimpleNamespace(
            tool_args={
                "title": "Silicon Valley",
                "mode": "info",
                "season": None,
                "tv_remote_entity": "remote.unconfigured",
                "unexpected": "value",
            }
        )

        result = await tool.async_call(hass, tool_input, llm_context)

        self.assertFalse(result.error)
        hass.services.async_call.assert_awaited_once_with(
            "stremio",
            "play",
            {"title": "Silicon Valley", "mode": "info"},
            blocking=True,
            context=ctx,
            return_response=True,
        )


if __name__ == "__main__":
    unittest.main()
