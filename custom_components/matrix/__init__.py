"""The Matrix integration."""

import logging

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry, ConfigEntryState
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_TOKEN,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    issue_registry as ir,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.typing import ConfigType
from matrix_ha_client import (
    CannotConnect,
    CommandError,
    Event,
    IncompatibleServer,
    InvalidToken,
    InviteEvent,
    InviteSettings,
    MatrixHaClient,
    Settings,
)
import probatio

from .const import (
    CONF_ALLOW_SERVERS,
    CONF_ALLOW_USERS,
    CONF_ASK,
    CONF_COMMANDS,
    CONF_HOMESERVER,
    CONF_ROOMS,
    DOMAIN,
    signal_invite,
    signal_room_event,
)
from .encryption import async_check_encryption
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.ASSIST_SATELLITE, Platform.EVENT, Platform.NOTIFY]

# the YAML of the core Matrix integration, only read to import it
CONFIG_SCHEMA = probatio.Schema(
    {
        probatio.Optional(DOMAIN): probatio.Schema(
            {
                probatio.Required(CONF_HOMESERVER): cv.url,
                probatio.Optional(CONF_VERIFY_SSL, default=True): cv.boolean,
                probatio.Required(CONF_USERNAME): cv.string,
                probatio.Required(CONF_PASSWORD): cv.string,
                probatio.Optional(CONF_ROOMS, default=[]): probatio.All(
                    cv.ensure_list, [cv.string]
                ),
                probatio.Optional(CONF_COMMANDS, default=[]): list,
            }
        )
    },
    extra=probatio.ALLOW_EXTRA,
)

type MatrixConfigEntry = ConfigEntry[MatrixHaClient]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, import the YAML config."""
    async_setup_services(hass)
    if DOMAIN in config:
        ir.async_create_issue(
            hass,
            DOMAIN,
            "deprecated_yaml",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="deprecated_yaml",
        )
        if not hass.config_entries.async_entries(DOMAIN):
            hass.async_create_task(
                hass.config_entries.flow.async_init(
                    DOMAIN, context={"source": SOURCE_IMPORT}, data=config[DOMAIN]
                )
            )
    return True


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

    # the rooms' devices point to this one
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, str(entry.unique_id))},
        name=entry.title,
        entry_type=dr.DeviceEntryType.SERVICE,
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def dispatch(event: Event) -> None:
        if isinstance(event, InviteEvent):
            signal = signal_invite(entry.entry_id)
        else:
            signal = signal_room_event(entry.entry_id, event.room_id)
        async_dispatcher_send(hass, signal, event)

    entry.async_on_unload(await client.subscribe(dispatch))
    entry.async_on_unload(entry.add_update_listener(_reload))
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
            entry.options.get(CONF_ASK, False),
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


async def _reload(hass: HomeAssistant, entry: MatrixConfigEntry) -> None:
    # options or rooms changed
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def _reload_when_closed(
    hass: HomeAssistant, entry: MatrixConfigEntry, client: MatrixHaClient
) -> None:
    await client.wait_closed()
    if entry.state is ConfigEntryState.LOADED:
        hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MatrixConfigEntry) -> bool:
    """Disconnect from the Matrix server."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await entry.runtime_data.disconnect()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: MatrixConfigEntry) -> None:
    """Remove the repair issue of the account."""
    ir.async_delete_issue(hass, DOMAIN, f"encryption_{entry.entry_id}")
