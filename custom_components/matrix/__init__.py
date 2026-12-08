"""The Matrix integration."""

import logging

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from matrix_ha_client import (
    CannotConnect,
    CommandError,
    IncompatibleServer,
    InvalidToken,
    InviteSettings,
    MatrixHaClient,
    Settings,
)

from .const import CONF_ALLOW_SERVERS, CONF_ALLOW_USERS, DOMAIN
from .encryption import async_check_encryption

_LOGGER = logging.getLogger(__name__)

type MatrixConfigEntry = ConfigEntry[MatrixHaClient]


async def async_setup_entry(hass: HomeAssistant, entry: MatrixConfigEntry) -> bool:
    """Connect to the Matrix server."""
    client = MatrixHaClient(
        entry.data[CONF_URL], entry.data[CONF_TOKEN], async_get_clientsession(hass)
    )
    try:
        await client.connect()
    except InvalidToken as err:
        raise ConfigEntryAuthFailed from err
    except (CannotConnect, IncompatibleServer) as err:
        raise ConfigEntryNotReady from err
    if not (await client.account_status()).logged_in:
        await client.disconnect()
        raise ConfigEntryAuthFailed
    entry.runtime_data = client
    await _apply_settings(entry, client)
    await async_check_encryption(hass, entry.entry_id, entry.title, client)
    entry.async_create_background_task(
        hass, _reload_when_closed(hass, entry, client), "matrix connection"
    )
    return True


def settings_from_options(entry: MatrixConfigEntry) -> Settings:
    """The server settings kept in the entry options."""
    return Settings(
        InviteSettings(
            list(entry.options.get(CONF_ALLOW_USERS, [])),
            list(entry.options.get(CONF_ALLOW_SERVERS, [])),
        )
    )


async def _apply_settings(entry: MatrixConfigEntry, client: MatrixHaClient) -> None:
    # Home Assistant keeps the settings, the server may have lost its own
    wanted = settings_from_options(entry)
    if await client.settings() == wanted:
        return
    try:
        await client.set_settings(wanted)
    except CommandError:
        _LOGGER.exception("The Matrix server did not accept the invite settings")


async def _reload_when_closed(
    hass: HomeAssistant, entry: MatrixConfigEntry, client: MatrixHaClient
) -> None:
    await client.wait_closed()
    if entry.state is ConfigEntryState.LOADED:
        hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MatrixConfigEntry) -> bool:
    """Disconnect from the Matrix server."""
    await entry.runtime_data.disconnect()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: MatrixConfigEntry) -> None:
    """Remove the repair issue of the account."""
    ir.async_delete_issue(hass, DOMAIN, f"encryption_{entry.entry_id}")
