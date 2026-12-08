"""Tests for Assist in a Matrix room."""

from collections.abc import AsyncIterator
import io
import math
import shutil
import struct
from unittest.mock import AsyncMock, MagicMock, patch
import wave

from homeassistant.components.assist_pipeline import PipelineEvent, PipelineEventType
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from matrix_ha_client import CommandError, MediaEvent, MediaFile, MessageEvent
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matrix import audio
from custom_components.matrix.const import (
    CONF_ASSIST,
    CONF_ROOM_ID,
    DOMAIN,
    SUBENTRY_ROOM,
)

from .conftest import ROOM_ID, TOKEN, URL, USER_ID

SATELLITE = "assist_satellite.home_assist"
MODULE = "custom_components.matrix.assist_satellite"


@pytest.fixture
def assist_entry() -> MockConfigEntry:
    """An account with one room that answers with Assist and one that does not."""
    rooms = [(ROOM_ID, "Home", True), ("!quiet:example.org", "Quiet", False)]
    return MockConfigEntry(
        domain=DOMAIN,
        title=USER_ID,
        unique_id=USER_ID,
        data={CONF_URL: URL, CONF_TOKEN: TOKEN},
        subentries_data=[
            ConfigSubentryData(
                data={CONF_ROOM_ID: room_id, CONF_ASSIST: assist},
                subentry_type=SUBENTRY_ROOM,
                title=title,
                unique_id=room_id,
            )
            for room_id, title, assist in rooms
        ],
    )


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def satellite(hass: HomeAssistant):
    return hass.data["entity_components"]["assist_satellite"].get_entity(SATELLITE)


@pytest.mark.usefixtures("mock_client")
async def test_only_rooms_with_assist(
    hass: HomeAssistant, assist_entry: MockConfigEntry
) -> None:
    await setup(hass, assist_entry)
    satellites = [
        e.entity_id
        for e in er.async_entries_for_config_entry(
            er.async_get(hass), assist_entry.entry_id
        )
        if e.domain == "assist_satellite"
    ]
    assert satellites == [SATELLITE]


async def test_text_goes_to_the_agent(
    hass: HomeAssistant, mock_client: AsyncMock, assist_entry: MockConfigEntry
) -> None:
    await setup(hass, assist_entry)
    result = MagicMock(conversation_id="conv-1")
    result.response.speech = {"plain": {"speech": "Light is on"}}
    with patch(f"{MODULE}.async_converse", return_value=result) as converse:
        for listener in mock_client.listeners:
            listener(MessageEvent(ROOM_ID, "$1", "@alice:x", "turn on the light", 1))
        await hass.async_block_till_done()
        for listener in mock_client.listeners:
            listener(MessageEvent(ROOM_ID, "$2", "@alice:x", "and off", 2))
        await hass.async_block_till_done()
    assert converse.call_args_list[0].args[1:3] == ("turn on the light", None)
    # the second message continues the conversation
    assert converse.call_args_list[1].args[1:3] == ("and off", "conv-1")
    mock_client.send_message.assert_called_with(ROOM_ID, "Light is on")


async def test_voice_goes_through_the_pipeline(
    hass: HomeAssistant, mock_client: AsyncMock, assist_entry: MockConfigEntry
) -> None:
    await setup(hass, assist_entry)
    mock_client.download_media.return_value = MediaFile("v.ogg", "audio/ogg", b"ogg")
    heard: list[bytes] = []

    async def accept(_self: object, stream: AsyncIterator[bytes], **_: object) -> None:
        heard.extend([chunk async for chunk in stream])

    async def tts_result() -> AsyncIterator[bytes]:
        yield b"wav"

    voice = MediaEvent(
        ROOM_ID, "$v", "@alice:x", "audio", True, "v.ogg", "audio/ogg", 3, 900, 1
    )
    with (
        patch(f"{MODULE}.audio.to_pcm", return_value=b"pcm") as to_pcm,
        patch(f"{MODULE}.audio.to_voice", return_value=(b"opus", 1200)),
        patch.object(
            type(satellite(hass)), "async_accept_pipeline_from_satellite", new=accept
        ),
        patch(
            f"{MODULE}.tts.async_get_stream",
            return_value=MagicMock(async_stream_result=tts_result),
        ),
    ):
        for listener in mock_client.listeners:
            listener(voice)
        await hass.async_block_till_done()
        assert heard == [b"pcm"]
        to_pcm.assert_called_once()
        mock_client.download_media.assert_called_with(ROOM_ID, "$v")

        satellite(hass).on_pipeline_event(
            PipelineEvent(PipelineEventType.TTS_END, {"tts_output": {"token": "t"}})
        )
        await hass.async_block_till_done()
    mock_client.send_media.assert_called_with(
        ROOM_ID,
        "reply.ogg",
        b"opus",
        mimetype="audio/ogg",
        voice=True,
        duration_ms=1200,
    )


async def test_other_media_is_ignored(
    hass: HomeAssistant, mock_client: AsyncMock, assist_entry: MockConfigEntry
) -> None:
    await setup(hass, assist_entry)
    photo = MediaEvent(
        ROOM_ID, "$p", "@alice:x", "image", False, "p.jpg", None, None, None, 1
    )
    for listener in mock_client.listeners:
        listener(photo)
    await hass.async_block_till_done()
    mock_client.download_media.assert_not_called()


async def test_announce(
    hass: HomeAssistant, mock_client: AsyncMock, assist_entry: MockConfigEntry
) -> None:
    await setup(hass, assist_entry)
    await hass.services.async_call(
        "assist_satellite",
        "announce",
        {
            "entity_id": SATELLITE,
            "message": "Dinner is ready",
            "media_id": "https://example.org/dinner.mp3",
            "preannounce": False,
        },
        blocking=True,
    )
    mock_client.send_message.assert_called_with(ROOM_ID, "Dinner is ready")


@pytest.mark.usefixtures("mock_client")
async def test_configuration(
    hass: HomeAssistant, assist_entry: MockConfigEntry
) -> None:
    await setup(hass, assist_entry)
    entity = satellite(hass)
    config = entity.async_get_configuration()
    assert (config.available_wake_words, config.max_active_wake_words) == ([], 0)
    with pytest.raises(NotImplementedError):
        await entity.async_set_configuration(config)
    assert entity.tts_options == {"preferred_format": "wav"}


async def test_failures_are_logged(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    assist_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await setup(hass, assist_entry)
    entity = satellite(hass)
    voice = MediaEvent(
        ROOM_ID, "$v", "@alice:x", "audio", True, "v.ogg", "audio/ogg", 3, 900, 1
    )
    mock_client.download_media.side_effect = CommandError("internal", "")
    for listener in mock_client.listeners:
        listener(voice)
    await hass.async_block_till_done()
    assert "Cannot read the voice message" in caplog.text

    async def tts_result() -> AsyncIterator[bytes]:
        yield b"wav"

    with (
        patch(f"{MODULE}.audio.to_voice", side_effect=audio.AudioError("bad")),
        patch(
            f"{MODULE}.tts.async_get_stream",
            return_value=MagicMock(async_stream_result=tts_result),
        ),
    ):
        entity.on_pipeline_event(
            PipelineEvent(PipelineEventType.TTS_END, {"tts_output": {"token": "t"}})
        )
        await hass.async_block_till_done()
    assert "Cannot make the voice message" in caplog.text
    mock_client.send_media.assert_not_called()

    result = MagicMock(conversation_id="c")
    result.response.speech = {"plain": {"speech": "ok"}}
    mock_client.send_message.side_effect = CommandError("internal", "")
    with patch(f"{MODULE}.async_converse", return_value=result):
        for listener in mock_client.listeners:
            listener(MessageEvent(ROOM_ID, "$1", "@alice:x", "hi", 1))
        await hass.async_block_till_done()
    assert "Cannot send the answer" in caplog.text


def _wav(seconds: float) -> bytes:
    frames = int(16000 * seconds)
    samples = b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 16000)))
        for i in range(frames)
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(samples)
    return buf.getvalue()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
async def test_audio_round_trip() -> None:
    voice, duration_ms = await audio.to_voice("ffmpeg", _wav(0.5))
    assert voice.startswith(b"OggS")
    assert 450 <= duration_ms <= 550
    pcm = await audio.to_pcm("ffmpeg", voice)
    assert abs(len(pcm) - 16000) < 1600
    with pytest.raises(audio.AudioError):
        await audio.to_pcm("ffmpeg", b"not audio")
