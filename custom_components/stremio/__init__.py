"""Home Assistant Stremio custom integration."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import time
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AUTH_KEY,
    CONF_AUTO_SELECT_MS,
    CONF_TV_REMOTE_ENTITY,
    DEFAULT_AUTO_SELECT_MS,
    DEFAULT_TV_REMOTE_ENTITY,
    DOMAIN,
    POLL_INTERVAL_SECONDS,
    TV_DEDUPE_SECONDS,
    TV_PRE_LAUNCH_SETTLE_SECONDS,
    TV_WAKE_SETTLE_SECONDS,
    TV_WAKE_TIMEOUT_SECONDS,
)
from .resolver import (
    StremioAuthError,
    StremioConnectionError,
    fetch_library,
    resolve_target,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR]
SERVICE_PLAY = "play"

SERVICE_PLAY_SCHEMA = vol.Schema(
    {
        vol.Optional("title"): cv.string,
        vol.Optional("media_type"): vol.In(["movie", "series"]),
        vol.Optional("season"): vol.Coerce(int),
        vol.Optional("episode"): vol.Coerce(int),
        vol.Optional("episode_offset"): vol.Coerce(int),
        vol.Optional("year"): vol.Coerce(int),
        vol.Optional("mode", default="resume"): vol.In(["resume", "latest", "first_episode", "info"]),
        vol.Optional("auto_play", default=True): cv.boolean,
        vol.Optional("tv_remote_entity"): cv.entity_id,
    }
)


class StremioCoordinator(DataUpdateCoordinator[list[dict[str, Any]]]):
    """Polls Stremio libraryItem datastore for Continue Watching."""

    def __init__(self, hass: HomeAssistant, auth_key: str) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=POLL_INTERVAL_SECONDS),
        )
        self.auth_key = auth_key

    async def _async_update_data(self) -> list[dict[str, Any]]:
        if not self.auth_key:
            return []
        session = async_get_clientsession(self.hass)
        try:
            return await fetch_library(session, self.auth_key)
        except (StremioAuthError, StremioConnectionError) as err:
            raise UpdateFailed(str(err)) from err


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Stremio from a config entry."""
    cfg = {**entry.data, **entry.options}
    auth_key = str(cfg.get(CONF_AUTH_KEY) or "").strip()
    coordinator = StremioCoordinator(hass, auth_key)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "entry": entry,
        "last_launch": ("", "", 0.0),
    }

    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not hass.services.has_service(DOMAIN, SERVICE_PLAY):
        async def _handle_play(call: ServiceCall) -> ServiceResponse:
            return await _async_handle_play(hass, call)

        hass.services.async_register(
            DOMAIN,
            SERVICE_PLAY,
            _handle_play,
            schema=SERVICE_PLAY_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if not hass.data.get(DOMAIN):
            hass.services.async_remove(DOMAIN, SERVICE_PLAY)
    return unload_ok


def _pick_entry_data(hass: HomeAssistant, requested_tv: str | None) -> dict[str, Any] | None:
    entries: dict[str, dict[str, Any]] = hass.data.get(DOMAIN, {})
    if not entries:
        return None
    if requested_tv:
        for item in entries.values():
            cfg = {**item["entry"].data, **item["entry"].options}
            if cfg.get(CONF_TV_REMOTE_ENTITY) == requested_tv:
                return item
    return next(iter(entries.values()))


async def _async_handle_play(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Resolve title/episode and launch stremio:/// deep link on Android TV."""
    args = dict(call.data)
    requested_tv = str(args.get("tv_remote_entity") or "").strip() or None
    item = _pick_entry_data(hass, requested_tv)
    if not item:
        return {"ok": False, "message": "Stremio integration is not configured."}

    entry: ConfigEntry = item["entry"]
    coordinator: StremioCoordinator = item["coordinator"]
    cfg = {**entry.data, **entry.options}
    auth_key = str(cfg.get(CONF_AUTH_KEY) or "").strip()
    tv_entity = requested_tv or str(cfg.get(CONF_TV_REMOTE_ENTITY) or DEFAULT_TV_REMOTE_ENTITY).strip()
    auto_ms = int(cfg.get(CONF_AUTO_SELECT_MS) or DEFAULT_AUTO_SELECT_MS)

    session = async_get_clientsession(hass)
    tz = dt_util.get_default_time_zone()
    deep_link, desc, fresh_items = await resolve_target(session, args, auth_key, tz=tz)
    if fresh_items is not None:
        coordinator.async_set_updated_data(fresh_items)

    if not deep_link:
        is_info = str(args.get("mode") or "").lower() == "info" and not desc.startswith("failed:")
        return {"ok": is_info, "message": desc, "deep_link": None}

    now_m = time.monotonic()
    last_tv, last_link, last_ts = item["last_launch"]
    if tv_entity == last_tv and deep_link == last_link and (now_m - last_ts) < TV_DEDUPE_SECONDS:
        return {
            "ok": True,
            "message": f"Already opening {desc} in Stremio on the TV.",
            "deep_link": deep_link,
            "description": desc,
        }

    tv_state = hass.states.get(tv_entity)
    # HA silently skips service calls to unavailable entities, so launching would look like it worked.
    if tv_state is None or tv_state.state == STATE_UNAVAILABLE:
        return {
            "ok": False,
            "message": f"failed: can't reach the TV, so {desc} was not opened. Check that the TV has power and Wi-Fi.",
            "deep_link": None,
        }
    was_off = tv_state.state != "on"
    item["last_launch"] = (tv_entity, deep_link, now_m)

    if was_off:
        await hass.services.async_call(
            "remote",
            "turn_on",
            {"entity_id": tv_entity},
            blocking=True,
            context=call.context,
        )
        deadline = time.monotonic() + TV_WAKE_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            st = hass.states.get(tv_entity)
            if st is not None and st.state == "on":
                break
        else:
            item["last_launch"] = ("", "", 0.0)  # asking again must try again
            return {
                "ok": False,
                "message": f"failed: the TV did not turn on, so {desc} was not opened.",
                "deep_link": None,
            }
        await asyncio.sleep(TV_WAKE_SETTLE_SECONDS)
    else:
        # Chromecast Ambient Mode still reports remote="on" and swallows stremio:/// deep links.
        # BACK dismisses Ambient Mode (HOME and WAKEUP do not) and exits an active player.
        try:
            await hass.services.async_call(
                "remote",
                "send_command",
                {"entity_id": tv_entity, "command": "BACK"},
                blocking=True,
                context=call.context,
            )
        except Exception as err:
            _LOGGER.warning("TV pre-launch BACK failed for %s: %r", tv_entity, err)
        await asyncio.sleep(TV_PRE_LAUNCH_SETTLE_SECONDS)

    await hass.services.async_call(
        "remote",
        "turn_on",
        {"entity_id": tv_entity, "activity": deep_link},
        blocking=True,
        context=call.context,
    )

    if auto_ms > 0 and args.get("auto_play") is not False:
        await asyncio.sleep(auto_ms / 1000.0)
        try:
            await hass.services.async_call(
                "remote",
                "send_command",
                {"entity_id": tv_entity, "command": "DPAD_CENTER"},
                blocking=True,
                context=call.context,
            )
        except Exception as err:
            _LOGGER.warning("TV auto-select DPAD_CENTER failed for %s: %r", tv_entity, err)

    hass.async_create_task(coordinator.async_request_refresh())

    msg = (
        f"Turned on the TV and opened {desc} in Stremio."
        if was_off
        else f"Opened {desc} in Stremio on the TV."
    )
    return {
        "ok": True,
        "message": msg,
        "deep_link": deep_link,
        "description": desc,
    }
