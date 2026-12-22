"""Sensor platform for Stremio Continue Watching."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .resolver import format_recent, summarize_recent


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities([StremioContinueWatchingSensor(coordinator, entry)])


class StremioContinueWatchingSensor(CoordinatorEntity, SensorEntity):
    """Exposes recent Stremio watch history for dashboards and voice assistants."""

    _attr_has_entity_name = False
    _attr_name = "Stremio Continue Watching"
    _attr_icon = "mdi:television-play"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_continue_watching"

    @property
    def native_value(self) -> str:
        if not self.coordinator.auth_key:
            return "Not linked"
        items = self.coordinator.data or []
        summary = summarize_recent(items, limit=8)
        for it in summary:
            if not it.get("finished"):
                name = str(it["name"])
                if it.get("type") == "series" and it.get("season") and it.get("episode"):
                    return f"{name} S{it['season']:02d}E{it['episode']:02d}"[:255]
                return name[:255]
        return "Idle"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        items = self.coordinator.data or []
        tz = dt_util.get_default_time_zone()
        return {
            "summary": format_recent(items, limit=8, tz=tz),
            "items": summarize_recent(items, limit=8),
            "linked": bool(self.coordinator.auth_key),
        }
