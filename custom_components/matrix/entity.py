"""Base entity for a Matrix room."""

from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from . import MatrixConfigEntry
from .const import CONF_ROOM_ID, DOMAIN


class MatrixRoomEntity(Entity):
    """An entity of one room, on the room's device."""

    _attr_has_entity_name = True

    def __init__(
        self, entry: MatrixConfigEntry, subentry: ConfigSubentry, key: str
    ) -> None:
        self.entry = entry
        self.room_id: str = subentry.data[CONF_ROOM_ID]
        self._attr_unique_id = f"{entry.unique_id}_{self.room_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.unique_id}_{self.room_id}")},
            name=subentry.title,
            entry_type=DeviceEntryType.SERVICE,
            via_device=(DOMAIN, str(entry.unique_id)),
        )
