"""Send messages to a Matrix room."""

from pathlib import Path
from typing import Any

from homeassistant.components.notify import (
    ATTR_TARGET,
    ATTR_TITLE,
    PLATFORM_SCHEMA as NOTIFY_PLATFORM_SCHEMA,
    BaseNotificationService,
    NotifyEntity,
    NotifyEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType
from matrix_ha_client import MatrixHaClient, MatrixHaError
import probatio

from . import MatrixConfigEntry
from .const import CONF_DEFAULT_ROOM, DOMAIN, SUBENTRY_ROOM
from .entity import MatrixRoomEntity

# `notify: - platform: matrix` of the core Matrix integration keeps working
PLATFORM_SCHEMA = NOTIFY_PLATFORM_SCHEMA.extend(
    {probatio.Required(CONF_DEFAULT_ROOM): cv.string}
)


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


async def async_get_service(
    hass: HomeAssistant,
    config: ConfigType,
    discovery_info: DiscoveryInfoType | None = None,
) -> BaseNotificationService:
    """The legacy notify service of the YAML config."""
    return MatrixLegacyNotifyService(config[CONF_DEFAULT_ROOM])


class MatrixLegacyNotifyService(BaseNotificationService):
    """Send to the default room or the target rooms, with the set-up account."""

    def __init__(self, default_room: str) -> None:
        self.default_room = default_room

    async def async_send_message(self, message: str = "", **kwargs: Any) -> None:
        entries = self.hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        client: MatrixHaClient = entries[0].runtime_data
        title = kwargs.get(ATTR_TITLE)
        text = f"{title}\n{message}" if title else message
        try:
            for room in kwargs.get(ATTR_TARGET) or [self.default_room]:
                await client.send_message(room, text)
        except MatrixHaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="send_failed"
            ) from err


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

    async def async_send_file(
        self, file: str, caption: str | None = None, voice: bool = False
    ) -> None:
        """Send a file from the Home Assistant host to the room."""
        if not self.hass.config.is_allowed_path(file):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="path_not_allowed",
                translation_placeholders={"path": file},
            )
        path = Path(file)
        data = await self.hass.async_add_executor_job(path.read_bytes)
        try:
            await self.entry.runtime_data.send_media(
                self.room_id, path.name, data, caption=caption, voice=voice
            )
        except MatrixHaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="send_failed"
            ) from err
