"""Messages and reactions in a Matrix room, and invites, as events."""

from dataclasses import asdict
from pathlib import Path

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, ServiceResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from matrix_ha_client import (
    Event,
    InviteEvent,
    MatrixHaError,
    MediaEvent,
    MessageEvent,
    ReactionEvent,
)

from . import MatrixConfigEntry
from .const import DOMAIN, SUBENTRY_ROOM, signal_invite, signal_room_event
from .entity import MatrixRoomEntity

EVENT_TYPES: dict[type, str] = {
    MessageEvent: "message",
    ReactionEvent: "reaction",
    MediaEvent: "media",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MatrixConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One event entity per room, one for the invites of the account."""
    async_add_entities([MatrixInviteEntity(entry)])
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type == SUBENTRY_ROOM:
            async_add_entities(
                [MatrixEventEntity(entry, subentry, "event")],
                config_subentry_id=subentry_id,
            )


class MatrixInviteEntity(EventEntity):
    """Fires for each invite: pending ones wait for accept_invite or reject_invite."""

    _attr_has_entity_name = True
    _attr_translation_key = "invite"
    # https://code.obermui.de/6543/homeassistant_matrix/src/branch/main/docs/protocol.md
    _attr_event_types = ["pending", "joined", "rejected", "too_large", "join_failed"]

    def __init__(self, entry: MatrixConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = f"{entry.unique_id}_invite"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(entry.unique_id))}
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_invite(self.entry.entry_id), self._handle
            )
        )

    @callback
    def _handle(self, event: InviteEvent) -> None:
        data = asdict(event)
        self._trigger_event(data.pop("outcome"), data)
        self.async_write_ha_state()


class MatrixEventEntity(MatrixRoomEntity, EventEntity):
    """Fires for each message and reaction in the room."""

    _attr_translation_key = "room"
    _attr_event_types = list(EVENT_TYPES.values())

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
        self._trigger_event(EVENT_TYPES[type(event)], data)
        self.async_write_ha_state()

    async def async_download_file(
        self, event_id: str, directory: str
    ) -> ServiceResponse:
        """Save the file of a media message on the Home Assistant host."""
        if not self.hass.config.is_allowed_path(directory):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="path_not_allowed",
                translation_placeholders={"path": directory},
            )
        try:
            media = await self.entry.runtime_data.download_media(self.room_id, event_id)
        except MatrixHaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="download_failed"
            ) from err
        # the name comes from the sender: keep only the last part
        path = Path(directory) / (Path(media.name).name or event_id)
        await self.hass.async_add_executor_job(path.write_bytes, media.data)
        return {"path": str(path), "mimetype": media.mimetype}
