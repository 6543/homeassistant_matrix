"""Tests for the invites of the Matrix account: event entity and actions."""

from unittest.mock import AsyncMock

from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from matrix_ha_client import CommandError, InviteEvent, MessageEvent
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matrix.const import DOMAIN

from .conftest import ROOM_ID

INVITES = "event.ha_example_org_invites"


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_invite_event(
    hass: HomeAssistant, mock_client: AsyncMock, room_entry: MockConfigEntry
) -> None:
    await setup(hass, room_entry)
    (listener,) = mock_client.listeners
    listener(InviteEvent("!new:x", "@bob:x", True, "pending"))
    await hass.async_block_till_done()
    state = hass.states.get(INVITES)
    assert state.attributes["event_type"] == "pending"
    assert state.attributes["room_id"] == "!new:x"
    assert state.attributes["inviter"] == "@bob:x"
    assert state.attributes["direct"] is True

    # room messages do not go to the invites
    listener(MessageEvent(ROOM_ID, "$1", "@alice:x", "hi", 5))
    await hass.async_block_till_done()
    assert hass.states.get(INVITES).attributes["room_id"] == "!new:x"


@pytest.mark.parametrize(
    ("action", "method"),
    [("accept_invite", "accept_invite"), ("reject_invite", "reject_invite")],
)
async def test_invite_actions(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
    action: str,
    method: str,
) -> None:
    await setup(hass, mock_config_entry)
    data = {ATTR_CONFIG_ENTRY_ID: mock_config_entry.entry_id, "room_id": "!new:x"}
    await hass.services.async_call(DOMAIN, action, data, blocking=True)
    getattr(mock_client, method).assert_called_with("!new:x")

    getattr(mock_client, method).side_effect = CommandError("invalid_args", "")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, action, data, blocking=True)
