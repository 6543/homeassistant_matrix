"""Messages and reactions in a Matrix room as events."""

from dataclasses import asdict

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from matrix_ha_client import Event, MessageEvent

from . import MatrixConfigEntry
from .const import SUBENTRY_ROOM, signal_room_event
from .entity import MatrixRoomEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MatrixConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One event entity per room."""
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type == SUBENTRY_ROOM:
            async_add_entities(
                [MatrixEventEntity(entry, subentry, "event")],
                config_subentry_id=subentry_id,
            )


class MatrixEventEntity(MatrixRoomEntity, EventEntity):
    """Fires for each message and reaction in the room."""

    _attr_translation_key = "room"
    _attr_event_types = ["message", "reaction"]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_room_event(self.entry.entry_id, self.room_id),
                self._handle,
            )
        )

    @callback
    def _handle(self, event: Event) -> None:
        data = asdict(event)
        data.pop("room_id")
        kind = "message" if isinstance(event, MessageEvent) else "reaction"
        self._trigger_event(kind, data)
        self.async_write_ha_state()
