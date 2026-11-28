"""The eSolva integration."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CHLastgangApi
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
    DOMAIN,
)
from .coordinator import CHLastgangCoordinator

PLATFORMS = [Platform.SENSOR]

SERVICE_IMPORT_HISTORY = "import_history"
_IMPORT_HISTORY_SCHEMA = vol.Schema(
    {vol.Optional("days_back", default=730): vol.All(cv.positive_int, vol.Range(min=1, max=1200))}
)


def _register_services(hass: HomeAssistant) -> None:
    """Register integration services once (idempotent)."""
    if hass.services.has_service(DOMAIN, SERVICE_IMPORT_HISTORY):
        return

    async def _handle_import_history(call: ServiceCall) -> dict:
        days_back = call.data["days_back"]
        results = {}
        for entry_id, coordinator in hass.data.get(DOMAIN, {}).items():
            if isinstance(coordinator, CHLastgangCoordinator):
                results[entry_id] = await coordinator.async_import_history(days_back)
        return {"entries": results}

    hass.services.async_register(
        DOMAIN,
        SERVICE_IMPORT_HISTORY,
        _handle_import_history,
        schema=_IMPORT_HISTORY_SCHEMA,
        supports_response=True,
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up eSolva from a config entry."""
    d = entry.data
    api = CHLastgangApi(
        async_get_clientsession(hass),
        host=d[CONF_HOST],
        issuer=d[CONF_ISSUER],
        client_id=d[CONF_CLIENT_ID],
        metering_point=d[CONF_METERING_POINT],
        subject_id=d[CONF_SUBJECT_ID],
        username=d.get(CONF_USERNAME),
        password=d.get(CONF_PASSWORD),
        refresh_token=d.get(CONF_REFRESH_TOKEN),
        role=d.get(CONF_ROLE),
    )

    coordinator = CHLastgangCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unloaded
