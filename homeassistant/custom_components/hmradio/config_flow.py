"""Set up from the radio's address and an API token (radio: Settings › API › New token)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AuthFailed, CannotConnect, HMRadioClient, base_url
from .const import CONF_TOKEN, DOMAIN


class HMRadioConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _check(self, host: str, token: str) -> tuple[dict | None, dict]:
        client = HMRadioClient(async_get_clientsession(self.hass), host, token)
        try:
            await client.health()
            return await client.state(), {}
        except AuthFailed:
            return None, {"base": "invalid_auth"}
        except CannotConnect:
            return None, {"base": "cannot_connect"}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict = {}
        if user_input is not None:
            host = base_url(user_input[CONF_HOST])
            state, errors = await self._check(host, user_input[CONF_TOKEN].strip())
            if state is not None:
                await self.async_set_unique_id(host.split("://", 1)[1].lower())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=state.get("name") or "HMRadio",
                                               data={CONF_HOST: host, CONF_TOKEN: user_input[CONF_TOKEN].strip()})
        return self.async_show_form(step_id="user", errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")): str,
            vol.Required(CONF_TOKEN): str}))

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            state, errors = await self._check(entry.data[CONF_HOST], token)
            if state is not None:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
        return self.async_show_form(step_id="reauth_confirm", errors=errors,
                                    data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}))
