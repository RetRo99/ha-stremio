"""Contribute Stremio playback tool to Home Assistant's Assist LLM API."""

from __future__ import annotations

import probatio
from homeassistant.components import llm as llm_component
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import llm

from .const import DOMAIN

_ALLOWED_TOOL_ARGS = frozenset(
    {
        "title",
        "media_type",
        "season",
        "episode",
        "episode_offset",
        "year",
        "mode",
        "auto_play",
    }
)

_BASE_PROMPT = (
    "Use stremio__play to play, resume, or check watch status of movies and TV shows "
    "in Stremio on the TV. Omit title for 'continue watching'. Only pass season/episode "
    "if spoken as numbers; use episode_offset (-1 previous, 1 next) for relative episodes; "
    "use year or media_type to disambiguate; use mode 'info' for read-only watch status "
    "without touching the TV, 'latest' for newest episode, 'first_episode' only if asked "
    "for S01E01; set auto_play false to open the stream list."
)


class StremioPlayTool(llm.Tool):
    """Play or check a movie/TV show in Stremio on Android TV."""

    name = "stremio__play"
    title = "Play on TV with Stremio"
    description = (
        "Turn on the TV if needed and play or resume a movie or TV show in Stremio, "
        "or check watch history without touching the TV (mode 'info')."
    )
    integration = DOMAIN
    annotations = llm.ToolAnnotations(
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=True,
    )
    parameters = probatio.Schema(
        {
            probatio.Optional("title"): str,
            probatio.Optional("media_type"): probatio.In(["movie", "series"]),
            probatio.Optional("season"): int,
            probatio.Optional("episode"): int,
            probatio.Optional("episode_offset"): int,
            probatio.Optional("year"): int,
            probatio.Optional("mode"): probatio.In(["resume", "latest", "first_episode", "info"]),
            probatio.Optional("auto_play"): bool,
        }
    )

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> llm.ToolResult:
        """Delegate to stremio.play service and return structured ToolResult."""
        args = {
            k: v
            for k, v in tool_input.tool_args.items()
            if k in _ALLOWED_TOOL_ARGS and v is not None
        }
        resp = await hass.services.async_call(
            DOMAIN,
            "play",
            args,
            blocking=True,
            context=llm_context.context,
            return_response=True,
        )
        data = dict(resp) if isinstance(resp, dict) else {"ok": False, "message": "No response from Stremio."}
        return llm.ToolResult(data=data, error=not data.get("ok", True))


@callback
def async_get_tools(
    hass: HomeAssistant,
    llm_context: llm.LLMContext,
    api_id: str,
) -> llm_component.LLMTools | None:
    """Contribute stremio__play to the built-in Assist LLM API."""
    if api_id != "assist" or not hass.data.get(DOMAIN):
        return None

    prompt = _BASE_PROMPT
    sensor = hass.states.get("sensor.stremio_continue_watching")
    if sensor and sensor.state not in ("unknown", "unavailable"):
        summary = str(sensor.attributes.get("summary") or "").strip()
        if summary:
            prompt = f"{_BASE_PROMPT}\n{summary}"

    return llm_component.LLMTools(
        tools=[StremioPlayTool()],
        prompt=prompt,
    )
