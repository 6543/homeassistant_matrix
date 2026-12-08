"""Actions of the Matrix integration."""

from enum import StrEnum

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, service
from matrix_ha_client import MatrixHaClient, MatrixHaError
import probatio

from .const import DOMAIN


class MatrixService(StrEnum):
    """Action names."""

    REACT = "react"


class MatrixServiceArgument(StrEnum):
    """Action fields."""

    ROOM_ID = "room_id"
    EVENT_ID = "event_id"
    KEY = "key"


REACT_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required(MatrixServiceArgument.ROOM_ID): cv.string,
        probatio.Required(MatrixServiceArgument.EVENT_ID): cv.string,
        probatio.Required(MatrixServiceArgument.KEY): cv.string,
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
