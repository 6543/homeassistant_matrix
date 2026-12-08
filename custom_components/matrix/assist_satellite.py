"""Talk to Assist in a Matrix room: voice messages and text."""

from collections.abc import AsyncIterator
import logging
from typing import Any

from homeassistant.components import tts
from homeassistant.components.assist_pipeline import (
    PipelineEvent,
    PipelineEventType,
    async_get_pipeline,
)
from homeassistant.components.assist_satellite import (
    AssistSatelliteAnnouncement,
    AssistSatelliteConfiguration,
    AssistSatelliteEntity,
    AssistSatelliteEntityFeature,
)
from homeassistant.components.conversation import async_converse
from homeassistant.components.ffmpeg import get_ffmpeg_manager
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from matrix_ha_client import Event, MatrixHaError, MediaEvent, MessageEvent

from . import MatrixConfigEntry, audio
from .const import CONF_ASSIST, SUBENTRY_ROOM, signal_room_event
from .entity import MatrixRoomEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MatrixConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """A satellite for each room that answers with Assist."""
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type == SUBENTRY_ROOM and subentry.data.get(CONF_ASSIST):
            async_add_entities(
                [MatrixAssistSatellite(entry, subentry, "assist_satellite")],
                config_subentry_id=subentry_id,
            )


class MatrixAssistSatellite(MatrixRoomEntity, AssistSatelliteEntity):
    """Voice messages go through the Assist pipeline, text to the agent."""

    _attr_translation_key = "assist"
    _attr_supported_features = AssistSatelliteEntityFeature.ANNOUNCE
    _conversation_id: str | None = None

    @property
    def tts_options(self) -> dict[str, Any] | None:
        """Ask for WAV, ffmpeg turns it into a voice message."""
        return {tts.ATTR_PREFERRED_FORMAT: "wav"}

    @callback
    def async_get_configuration(self) -> AssistSatelliteConfiguration:
        """A chat has no wake words."""
        return AssistSatelliteConfiguration(
            available_wake_words=[], active_wake_words=[], max_active_wake_words=0
        )

    async def async_set_configuration(
        self, config: AssistSatelliteConfiguration
    ) -> None:
        """A chat has no wake words."""
        raise NotImplementedError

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
        if isinstance(event, MessageEvent):
            job = self._chat(event.text)
        elif isinstance(event, MediaEvent) and event.voice:
            job = self._listen(event)
        else:
            return
        self.entry.async_create_task(self.hass, job, "matrix assist")

    async def _chat(self, text: str) -> None:
        pipeline = async_get_pipeline(self.hass)
        result = await async_converse(
            self.hass,
            text,
            self._conversation_id,
            Context(),
            language=pipeline.conversation_language,
            agent_id=pipeline.conversation_engine,
            satellite_id=self.entity_id,
        )
        self._conversation_id = result.conversation_id
        speech = result.response.speech.get("plain", {}).get("speech")
        if speech:
            await self._send(self.entry.runtime_data.send_message(self.room_id, speech))

    async def _listen(self, event: MediaEvent) -> None:
        try:
            media = await self.entry.runtime_data.download_media(
                self.room_id, event.event_id
            )
            pcm = await audio.to_pcm(self._ffmpeg, media.data)
        except MatrixHaError, audio.AudioError:
            _LOGGER.exception("Cannot read the voice message")
            return

        async def stream() -> AsyncIterator[bytes]:
            yield pcm

        await self.async_accept_pipeline_from_satellite(stream())

    @callback
    def on_pipeline_event(self, event: PipelineEvent) -> None:
        """Send the spoken answer back as a voice message."""
        if (
            event.type is PipelineEventType.TTS_END
            and event.data
            and (output := event.data.get("tts_output"))
            and (stream := tts.async_get_stream(self.hass, output["token"]))
        ):
            self.entry.async_create_task(
                self.hass, self._reply(stream), "matrix assist reply"
            )

    async def _reply(self, stream: tts.ResultStream) -> None:
        data = b"".join([chunk async for chunk in stream.async_stream_result()])
        try:
            voice, duration_ms = await audio.to_voice(self._ffmpeg, data)
        except audio.AudioError:
            _LOGGER.exception("Cannot make the voice message")
            return
        await self._send(
            self.entry.runtime_data.send_media(
                self.room_id,
                "reply.ogg",
                voice,
                mimetype="audio/ogg",
                voice=True,
                duration_ms=duration_ms,
            )
        )

    async def async_announce(self, announcement: AssistSatelliteAnnouncement) -> None:
        """Send the announcement as text."""
        await self.entry.runtime_data.send_message(self.room_id, announcement.message)

    @property
    def _ffmpeg(self) -> str:
        return get_ffmpeg_manager(self.hass).binary

    async def _send(self, job: Any) -> None:
        try:
            await job
        except MatrixHaError:
            _LOGGER.exception("Cannot send the answer to the Matrix room")
