"""Send messages to a Matrix room."""

from homeassistant.components.notify import NotifyEntity, NotifyEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from matrix_ha_client import MatrixHaError

from . import MatrixConfigEntry
from .const import DOMAIN, SUBENTRY_ROOM
from .entity import MatrixRoomEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MatrixConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One notify entity per room."""
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type == SUBENTRY_ROOM:
            async_add_entities(
                [MatrixNotifyEntity(entry, subentry, "notify")],
                config_subentry_id=subentry_id,
            )


class MatrixNotifyEntity(MatrixRoomEntity, NotifyEntity):
    """Send text to the room."""

    _attr_name = None
    _attr_supported_features = NotifyEntityFeature.TITLE

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        text = f"{title}\n{message}" if title else message
        try:
            await self.entry.runtime_data.send_message(self.room_id, text)
        except MatrixHaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="send_failed"
            ) from err
