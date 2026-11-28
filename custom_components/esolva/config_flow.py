"""Config flow for eSolva — each household enters its own portal login."""
from __future__ import annotations

import datetime as dt
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ApiError, AuthError, CHLastgangApi
from .const import (
    CONF_CLIENT_ID,
    CONF_HOST,
    CONF_ISSUER,
    CONF_METERING_POINT,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_ROLE,
    CONF_SUBJECT_ID,
    CONF_USERNAME,
    DEFAULT_CLIENT_ID,
    DOMAIN,
)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_ISSUER): str,
        vol.Required(CONF_CLIENT_ID, default=DEFAULT_CLIENT_ID): str,
        vol.Required(CONF_METERING_POINT): str,
        vol.Required(CONF_SUBJECT_ID): str,
        vol.Optional(CONF_ROLE): str,
        # Provide EITHER username+password OR a one-time refresh token:
        vol.Optional(CONF_USERNAME): str,
        vol.Optional(CONF_PASSWORD): str,
        vol.Optional(CONF_REFRESH_TOKEN): str,
    }
)


class CHLastgangConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        detail = ""
        if user_input is not None:
            if not user_input.get(CONF_REFRESH_TOKEN) and not (
                user_input.get(CONF_USERNAME) and user_input.get(CONF_PASSWORD)
            ):
                errors["base"] = "need_credentials"
            else:
                api = CHLastgangApi(
                    async_get_clientsession(self.hass),
                    host=user_input[CONF_HOST],
                    issuer=user_input[CONF_ISSUER],
                    client_id=user_input[CONF_CLIENT_ID],
                    metering_point=user_input[CONF_METERING_POINT],
                    subject_id=user_input[CONF_SUBJECT_ID],
                    username=user_input.get(CONF_USERNAME),
                    password=user_input.get(CONF_PASSWORD),
                    refresh_token=user_input.get(CONF_REFRESH_TOKEN),
                    role=user_input.get(CONF_ROLE),
                )
                try:
                    await api.async_login()
                    now = dt.datetime.now()
                    await api.async_get_meterdata(now - dt.timedelta(days=2), now)
                except AuthError:
                    errors["base"] = "auth"
                except ApiError as err:
                    errors["base"] = "cannot_connect"
                    detail = str(err)[:300]
                else:
                    await self.async_set_unique_id(
                        f"{user_input[CONF_HOST]}:{user_input[CONF_METERING_POINT]}"
                    )
                    self._abort_if_unique_id_configured()
                    data = dict(user_input)
                    # store only the resulting refresh token, never the password
                    if api.refresh_token:
                        data[CONF_REFRESH_TOKEN] = api.refresh_token
                        data.pop(CONF_PASSWORD, None)
                    return self.async_create_entry(
                        title=f"eSolva ({user_input[CONF_METERING_POINT][-6:]})",
                        data=data,
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_SCHEMA,
            errors=errors,
            description_placeholders={"detail": detail},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change issuer / client / role / credentials of an existing entry.

        Needed when the utility migrates to a new portal: host and metering
        point stay, the login server, client and password change."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        detail = ""
        if user_input is not None:
            data = {**entry.data, **{k: v for k, v in user_input.items() if v not in (None, "")}}
            if not user_input.get(CONF_ROLE):
                data.pop(CONF_ROLE, None)
            api = CHLastgangApi(
                async_get_clientsession(self.hass),
                host=data[CONF_HOST],
                issuer=data[CONF_ISSUER],
                client_id=data[CONF_CLIENT_ID],
                metering_point=data[CONF_METERING_POINT],
                subject_id=data[CONF_SUBJECT_ID],
                username=data.get(CONF_USERNAME),
                password=data.get(CONF_PASSWORD),
                role=data.get(CONF_ROLE),
            )
            try:
                await api.async_login()
                now = dt.datetime.now()
                await api.async_get_meterdata(now - dt.timedelta(days=2), now)
            except AuthError:
                errors["base"] = "auth"
            except ApiError as err:
                errors["base"] = "cannot_connect"
                detail = str(err)[:300]
            else:
                return self.async_update_reload_and_abort(entry, data=data)

        d = entry.data
        schema = vol.Schema(
            {
                vol.Required(CONF_ISSUER, default=d.get(CONF_ISSUER, "")): str,
                vol.Required(CONF_CLIENT_ID, default=d.get(CONF_CLIENT_ID, DEFAULT_CLIENT_ID)): str,
                vol.Required(CONF_SUBJECT_ID, default=d.get(CONF_SUBJECT_ID, "")): str,
                vol.Optional(CONF_ROLE, default=d.get(CONF_ROLE, "")): str,
                vol.Required(CONF_USERNAME, default=d.get(CONF_USERNAME, "")): str,
                vol.Required(CONF_PASSWORD): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            errors=errors,
            description_placeholders={"detail": detail},
        )
