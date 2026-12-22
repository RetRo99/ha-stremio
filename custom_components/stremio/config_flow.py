"""Config and options flow for the Stremio integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_AUTH_KEY,
    CONF_AUTO_SELECT_MS,
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_TV_REMOTE_ENTITY,
    DEFAULT_AUTO_SELECT_MS,
    DEFAULT_TV_REMOTE_ENTITY,
    DOMAIN,
)
from .resolver import StremioAuthError, StremioConnectionError, fetch_library, login


class StremioConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Stremio."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            tv_entity = str(user_input.get(CONF_TV_REMOTE_ENTITY) or DEFAULT_TV_REMOTE_ENTITY).strip()
            email = str(user_input.get(CONF_EMAIL) or "").strip()
            password = str(user_input.get(CONF_PASSWORD) or "")
            auth_key = str(user_input.get(CONF_AUTH_KEY) or "").strip()
            auto_ms = int(user_input.get(CONF_AUTO_SELECT_MS) or 0)

            session = async_get_clientsession(self.hass)
            try:
                if not auth_key and email and password:
                    auth_key = await login(session, email, password)
                if auth_key:
                    await fetch_library(session, auth_key)
            except StremioAuthError:
                errors["base"] = "invalid_auth"
            except StremioConnectionError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(f"stremio_{tv_entity}")
                self._abort_if_unique_id_configured()
                title = f"Stremio ({tv_entity})"
                return self.async_create_entry(
                    title=title,
                    data={
                        CONF_TV_REMOTE_ENTITY: tv_entity,
                        CONF_AUTH_KEY: auth_key,
                        CONF_AUTO_SELECT_MS: auto_ms,
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_TV_REMOTE_ENTITY, default=DEFAULT_TV_REMOTE_ENTITY): EntitySelector(
                    EntitySelectorConfig(domain="remote")
                ),
                vol.Optional(CONF_EMAIL, default=""): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.EMAIL)
                ),
                vol.Optional(CONF_PASSWORD, default=""): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
                vol.Optional(CONF_AUTH_KEY, default=""): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
                vol.Optional(CONF_AUTO_SELECT_MS, default=DEFAULT_AUTO_SELECT_MS): NumberSelector(
                    NumberSelectorConfig(min=0, max=15000, step=100, mode=NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return StremioOptionsFlow(config_entry)


class StremioOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow for Stremio."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        current = {**self._entry.data, **self._entry.options}
        if user_input is not None:
            tv_entity = str(user_input.get(CONF_TV_REMOTE_ENTITY) or DEFAULT_TV_REMOTE_ENTITY).strip()
            auth_key = str(user_input.get(CONF_AUTH_KEY) or "").strip()
            auto_ms = int(user_input.get(CONF_AUTO_SELECT_MS) or 0)
            if auth_key:
                session = async_get_clientsession(self.hass)
                try:
                    await fetch_library(session, auth_key)
                except StremioAuthError:
                    errors["base"] = "invalid_auth"
                except StremioConnectionError:
                    errors["base"] = "cannot_connect"
            if not errors:
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_TV_REMOTE_ENTITY: tv_entity,
                        CONF_AUTH_KEY: auth_key,
                        CONF_AUTO_SELECT_MS: auto_ms,
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_TV_REMOTE_ENTITY,
                    default=current.get(CONF_TV_REMOTE_ENTITY, DEFAULT_TV_REMOTE_ENTITY),
                ): EntitySelector(EntitySelectorConfig(domain="remote")),
                vol.Optional(
                    CONF_AUTH_KEY,
                    default=current.get(CONF_AUTH_KEY, ""),
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                vol.Optional(
                    CONF_AUTO_SELECT_MS,
                    default=int(current.get(CONF_AUTO_SELECT_MS, DEFAULT_AUTO_SELECT_MS)),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=15000, step=100, mode=NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
