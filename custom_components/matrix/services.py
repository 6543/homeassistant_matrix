"""Actions of the Matrix integration."""

from enum import StrEnum

from homeassistant.components.event import DOMAIN as EVENT_DOMAIN
from homeassistant.components.notify import DOMAIN as NOTIFY_DOMAIN
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, service
from matrix_ha_client import MatrixHaClient, MatrixHaError
import probatio

from .const import DOMAIN


class MatrixService(StrEnum):
    """Action names."""

    REACT = "react"
    ACCEPT_INVITE = "accept_invite"
    REJECT_INVITE = "reject_invite"
    SEND_FILE = "send_file"
    DOWNLOAD_FILE = "download_file"


class MatrixServiceArgument(StrEnum):
    """Action fields."""

    ROOM_ID = "room_id"
    EVENT_ID = "event_id"
    KEY = "key"
    FILE = "file"
    CAPTION = "caption"
    VOICE = "voice"
    DIRECTORY = "directory"


REACT_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required(MatrixServiceArgument.ROOM_ID): cv.string,
        probatio.Required(MatrixServiceArgument.EVENT_ID): cv.string,
        probatio.Required(MatrixServiceArgument.KEY): cv.string,
    }
)


INVITE_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required(MatrixServiceArgument.ROOM_ID): cv.string,
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""

    async def react(call: ServiceCall) -> None:
        entry = service.async_get_config_entry(
            hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
        )
        client: MatrixHaClient = entry.runtime_data
        try:
            await client.react(
                call.data[MatrixServiceArgument.ROOM_ID],
                call.data[MatrixServiceArgument.EVENT_ID],
                call.data[MatrixServiceArgument.KEY],
            )
        except MatrixHaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="send_failed"
            ) from err

    hass.services.async_register(DOMAIN, MatrixService.REACT, react, REACT_SCHEMA)

    async def invite(call: ServiceCall) -> None:
        entry = service.async_get_config_entry(
            hass, DOMAIN, call.data[ATTR_CONFIG_ENTRY_ID]
        )
        client: MatrixHaClient = entry.runtime_data
        room_id = call.data[MatrixServiceArgument.ROOM_ID]
        try:
            if call.service == MatrixService.ACCEPT_INVITE:
                await client.accept_invite(room_id)
            else:
                await client.reject_invite(room_id)
        except MatrixHaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invite_failed",
                translation_placeholders={"room_id": room_id},
            ) from err

    for name in (MatrixService.ACCEPT_INVITE, MatrixService.REJECT_INVITE):
        hass.services.async_register(DOMAIN, name, invite, INVITE_SCHEMA)

    # these read and write files on the Home Assistant host
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        MatrixService.SEND_FILE,
        admin_only=True,
        entity_domain=NOTIFY_DOMAIN,
        func="async_send_file",
        schema={
            probatio.Required(MatrixServiceArgument.FILE): cv.string,
            probatio.Optional(MatrixServiceArgument.CAPTION): cv.string,
            probatio.Optional(MatrixServiceArgument.VOICE, default=False): cv.boolean,
        },
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        MatrixService.DOWNLOAD_FILE,
        admin_only=True,
        entity_domain=EVENT_DOMAIN,
        func="async_download_file",
        schema={
            probatio.Required(MatrixServiceArgument.EVENT_ID): cv.string,
            probatio.Required(MatrixServiceArgument.DIRECTORY): cv.string,
        },
        supports_response=SupportsResponse.OPTIONAL,
    )
