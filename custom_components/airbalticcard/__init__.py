"""Integration setup for the AirBalticCard custom component."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .airbalticcard_api import AirBalticCardAPI
from .const import ACCOUNT_MODEL, DOMAIN, MANUFACTURER, PLATFORMS
from .coordinator import AirBalticCardCoordinator
from .migration import async_migrate_registries
from .models import AirBalticCardRuntimeData

_LOGGER = logging.getLogger(__name__)

type AirBalticCardConfigEntry = ConfigEntry[AirBalticCardRuntimeData]


async def async_setup_entry(
    hass: HomeAssistant, entry: AirBalticCardConfigEntry
) -> bool:
    """Set up AirBalticCard from a config entry."""
    username: str = entry.data[CONF_USERNAME]

    # The portal authenticates with a cookie, so each entry needs a session of
    # its own. The shared session would let two accounts overwrite each other.
    # It is detached automatically when the entry unloads.
    session = async_create_clientsession(hass)
    # Parsing an account page blocks for a few hundred milliseconds, which is
    # far too long to hold the event loop, so it runs in the thread pool.
    api = AirBalticCardAPI(
        username,
        entry.data[CONF_PASSWORD],
        session,
        hass.async_add_executor_job,
    )

    coordinator = AirBalticCardCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()

    # The SIM devices link to the account device by its registry id, so it
    # must exist before any platform adds a SIM entity.
    account_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}_account")},
        name=f"AirBalticCard Account ({username})",
        manufacturer=MANUFACTURER,
        model=ACCOUNT_MODEL,
    )

    entry.runtime_data = AirBalticCardRuntimeData(
        coordinator=coordinator,
        account_id=entry.entry_id,
        account_device_id=account_device.id,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    _LOGGER.debug("AirBalticCard integration started for %s", username)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: AirBalticCardConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(
    hass: HomeAssistant, entry: AirBalticCardConfigEntry
) -> bool:
    """Migrate an entry created by an older release."""
    if entry.version == 1:
        async_migrate_registries(hass, entry, entry.data[CONF_USERNAME])
        # Entries created before 1.3.0 keyed on the login exactly as typed.
        # The duplicate check now matches on the lowercased form, so an entry
        # left as typed would no longer recognise its own account.
        hass.config_entries.async_update_entry(
            entry,
            unique_id=entry.data[CONF_USERNAME].strip().lower(),
            version=2,
        )
        _LOGGER.debug("Migrated AirBalticCard entry %s to version 2", entry.entry_id)

    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: AirBalticCardConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow deleting a SIM device that is no longer on the account."""
    runtime: AirBalticCardRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is None:
        # Home Assistant drops runtime_data on unload and never sets it when
        # setup failed, yet it keeps offering the delete action. Nothing is
        # polling the account, so there is no list to check against.
        return True

    account_id = entry.entry_id
    live = {(DOMAIN, f"{account_id}_account")} | {
        (DOMAIN, f"{account_id}_{sim['number']}")
        for sim in runtime.coordinator.data.get("sims", [])
        if sim.get("number")
    }
    return not device.identifiers & live
