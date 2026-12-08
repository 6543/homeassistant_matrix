"""Tests for rooms: subentries, notify and event entities, the react action."""

from pathlib import Path
from unittest.mock import AsyncMock

from homeassistant.components.notify import (
    ATTR_MESSAGE,
    ATTR_TITLE,
    DOMAIN as NOTIFY_DOMAIN,
    SERVICE_SEND_MESSAGE,
)
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import ATTR_CONFIG_ENTRY_ID, ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from matrix_ha_client import (
    CommandError,
    MediaEvent,
    MediaFile,
    MessageEvent,
    ReactionEvent,
)
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matrix.const import (
    CONF_ROOM_ID,
    CONF_USER_ID,
    DOMAIN,
    SUBENTRY_ROOM,
)

from .conftest import ROOM_ID, USER_ID

NOTIFY = "notify.home"
EVENT = "event.home_messages"


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def start_subentry(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_ROOM), context={"source": SOURCE_USER}
    )


@pytest.mark.usefixtures("mock_client")
async def test_entities(hass: HomeAssistant, room_entry: MockConfigEntry) -> None:
    await setup(hass, room_entry)
    registry = er.async_get(hass)
    assert registry.async_get(NOTIFY).unique_id == f"{USER_ID}_{ROOM_ID}_notify"
    assert registry.async_get(EVENT).unique_id == f"{USER_ID}_{ROOM_ID}_event"


async def test_notify(
    hass: HomeAssistant, mock_client: AsyncMock, room_entry: MockConfigEntry
) -> None:
    await setup(hass, room_entry)
    for data, text in (
        ({ATTR_MESSAGE: "hello"}, "hello"),
        ({ATTR_MESSAGE: "hello", ATTR_TITLE: "Door"}, "Door\nhello"),
    ):
        await hass.services.async_call(
            NOTIFY_DOMAIN,
            SERVICE_SEND_MESSAGE,
            {ATTR_ENTITY_ID: NOTIFY, **data},
            blocking=True,
        )
        mock_client.send_message.assert_called_with(ROOM_ID, text)

    mock_client.send_message.side_effect = CommandError("internal", "")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            NOTIFY_DOMAIN,
            SERVICE_SEND_MESSAGE,
            {ATTR_ENTITY_ID: NOTIFY, ATTR_MESSAGE: "x"},
            blocking=True,
        )


async def test_events(
    hass: HomeAssistant, mock_client: AsyncMock, room_entry: MockConfigEntry
) -> None:
    await setup(hass, room_entry)
    (listener,) = mock_client.listeners
    listener(MessageEvent(ROOM_ID, "$1", "@alice:x", "hi", 5))
    await hass.async_block_till_done()
    state = hass.states.get(EVENT)
    assert state.attributes["event_type"] == "message"
    assert state.attributes["text"] == "hi"
    assert state.attributes["sender"] == "@alice:x"

    listener(ReactionEvent(ROOM_ID, "$2", "@alice:x", "$1", "👍"))
    await hass.async_block_till_done()
    state = hass.states.get(EVENT)
    assert state.attributes["event_type"] == "reaction"
    assert state.attributes["key"] == "👍"

    # other rooms are not ours
    listener(MessageEvent("!elsewhere:x", "$3", "@alice:x", "no", 6))
    await hass.async_block_till_done()
    assert hass.states.get(EVENT).attributes["event_id"] == "$2"

    await hass.config_entries.async_unload(room_entry.entry_id)
    assert mock_client.listeners == []


async def test_react_action(
    hass: HomeAssistant, mock_client: AsyncMock, room_entry: MockConfigEntry
) -> None:
    await setup(hass, room_entry)
    data = {
        ATTR_CONFIG_ENTRY_ID: room_entry.entry_id,
        "room_id": ROOM_ID,
        "event_id": "$1",
        "key": "👍",
    }
    await hass.services.async_call(DOMAIN, "react", data, blocking=True)
    mock_client.react.assert_called_with(ROOM_ID, "$1", "👍")

    mock_client.react.side_effect = CommandError("internal", "")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "react", data, blocking=True)


async def test_add_room(
    hass: HomeAssistant, mock_client: AsyncMock, room_entry: MockConfigEntry
) -> None:
    await setup(hass, room_entry)
    result = await start_subentry(hass, room_entry)
    assert result["type"] is FlowResultType.FORM
    # the room already added is not offered again
    options = result["data_schema"].schema[CONF_ROOM_ID].config["options"]
    assert options == [{"value": "!other:example.org", "label": "!other:example.org"}]

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_ROOM_ID: "!other:example.org", CONF_USER_ID: "@a:x"}
    )
    assert result["errors"] == {"base": "room_or_user"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_ROOM_ID: "!other:example.org"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert len(room_entry.subentries) == 2
    # reloaded: the new room has its entities
    assert hass.states.get("notify.other_example_org") is not None


async def test_add_direct_chat(
    hass: HomeAssistant, mock_client: AsyncMock, room_entry: MockConfigEntry
) -> None:
    await setup(hass, room_entry)
    result = await start_subentry(hass, room_entry)
    mock_client.create_dm.side_effect = CommandError("invalid_args", "")
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_USER_ID: "@alice:x"}
    )
    assert result["errors"] == {"base": "cannot_create_dm"}
    mock_client.create_dm.side_effect = None
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_USER_ID: "@alice:x"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "@alice:x"
    mock_client.create_dm.assert_called_with("@alice:x")


@pytest.mark.usefixtures("mock_client")
async def test_add_room_not_loaded(
    hass: HomeAssistant, room_entry: MockConfigEntry
) -> None:
    room_entry.add_to_hass(hass)
    result = await start_subentry(hass, room_entry)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_loaded"


async def test_media_event(
    hass: HomeAssistant, mock_client: AsyncMock, room_entry: MockConfigEntry
) -> None:
    await setup(hass, room_entry)
    (listener,) = mock_client.listeners
    listener(
        MediaEvent(
            ROOM_ID, "$v", "@alice:x", "audio", True, "v.ogg", "audio/ogg", 9, 900, 1
        )
    )
    await hass.async_block_till_done()
    state = hass.states.get(EVENT)
    assert state.attributes["event_type"] == "media"
    assert state.attributes["voice"] is True
    assert state.attributes["name"] == "v.ogg"


async def test_send_file(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    room_entry: MockConfigEntry,
    tmp_path: Path,
) -> None:
    file = tmp_path / "snap.jpg"
    file.write_bytes(b"jpeg")
    hass.config.allowlist_external_dirs = {str(tmp_path)}
    await setup(hass, room_entry)
    data = {ATTR_ENTITY_ID: NOTIFY, "file": str(file), "caption": "Door"}
    await hass.services.async_call(DOMAIN, "send_file", data, blocking=True)
    mock_client.send_media.assert_called_with(
        ROOM_ID, "snap.jpg", b"jpeg", caption="Door", voice=False
    )

    mock_client.send_media.side_effect = CommandError("internal", "")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "send_file", data, blocking=True)

    outside = {ATTR_ENTITY_ID: NOTIFY, "file": "/etc/passwd"}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "send_file", outside, blocking=True)


async def test_download_file(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    room_entry: MockConfigEntry,
    tmp_path: Path,
) -> None:
    hass.config.allowlist_external_dirs = {str(tmp_path)}
    mock_client.download_media.return_value = MediaFile(
        "../../evil.txt", "text/plain", b"hello"
    )
    await setup(hass, room_entry)
    data = {ATTR_ENTITY_ID: EVENT, "event_id": "$f", "directory": str(tmp_path)}
    response = await hass.services.async_call(
        DOMAIN, "download_file", data, blocking=True, return_response=True
    )
    saved = tmp_path / "evil.txt"
    assert response == {EVENT: {"path": str(saved), "mimetype": "text/plain"}}
    assert saved.read_bytes() == b"hello"
    mock_client.download_media.assert_called_with(ROOM_ID, "$f")

    mock_client.download_media.side_effect = CommandError("invalid_args", "")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "download_file", data, blocking=True)

    outside = {ATTR_ENTITY_ID: EVENT, "event_id": "$f", "directory": "/etc"}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "download_file", outside, blocking=True)
