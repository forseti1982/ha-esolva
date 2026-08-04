"""The eSolva integration."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CHLastgangApi
from .const import (
    CONF_CLIENT_ID,
    CONF_HOST,
    CONF_ISSUER,
    CONF_METERING_POINT,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_SUBJECT_ID,
    CONF_USERNAME,
    DOMAIN,
)
from .coordinator import CHLastgangCoordinator

PLATFORMS = [Platform.SENSOR]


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
    )

    coordinator = CHLastgangCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unloaded
