"""Fixtures for the Matrix integration tests."""

import asyncio
from collections.abc import Callable, Generator
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from matrix_ha_client import (
    AccountStatus,
    EncryptionStatus,
    Event,
    Room,
    Settings,
    SetupResult,
)
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matrix.const import CONF_ROOM_ID, DOMAIN, SUBENTRY_ROOM

URL = "ws://matrix-server:8765/ws"
TOKEN = "token"
HOMESERVER = "https://matrix.example.org"
USER_ID = "@ha:example.org"
ROOM_ID = "!home:example.org"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components in every test."""


@pytest.fixture(autouse=True)
async def setup_core(hass: HomeAssistant) -> None:
    """Conversation, a dependency, needs the core integration."""
    assert await async_setup_component(hass, "homeassistant", {})


async def _forever() -> None:
    await asyncio.Event().wait()


@pytest.fixture
def mock_client() -> Generator[AsyncMock]:
    """A logged-in server with a ready encryption identity."""
    with (
        patch(
            "custom_components.matrix.config_flow.MatrixHaClient", autospec=True
        ) as cls,
        patch("custom_components.matrix.MatrixHaClient", new=cls),
    ):
        client = cls.return_value
        status = AccountStatus(True, HOMESERVER, USER_ID, "DEVICE")
        client.account_status.return_value = status
        client.login.return_value = status
        client.encryption_status.return_value = EncryptionStatus(
            "ready", True, "enabled", True
        )
        client.encryption_setup.return_value = SetupResult("ready")
        client.encryption_reset.return_value = "NEW KEY"
        client.settings.return_value = Settings()
        client.set_settings.side_effect = lambda s: s
        client.wait_closed.side_effect = _forever
        client.rooms.return_value = [
            Room(ROOM_ID, "Home", True, False),
            Room("!other:example.org", "", False, False),
        ]
        client.create_dm.return_value = "!dm:example.org"
        client.invites.return_value = []
        client.listeners = []

        async def subscribe(listener: Callable[[Event], None]) -> Callable[[], None]:
            client.listeners.append(listener)
            return lambda: client.listeners.remove(listener)

        client.subscribe.side_effect = subscribe
        yield client


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """A set-up Matrix account."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=USER_ID,
        unique_id=USER_ID,
        data={CONF_URL: URL, CONF_TOKEN: TOKEN},
    )


@pytest.fixture
def room_entry() -> MockConfigEntry:
    """A set-up Matrix account with one room."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=USER_ID,
        unique_id=USER_ID,
        data={CONF_URL: URL, CONF_TOKEN: TOKEN},
        subentries_data=[
            ConfigSubentryData(
                data={CONF_ROOM_ID: ROOM_ID},
                subentry_type=SUBENTRY_ROOM,
                title="Home",
                unique_id=ROOM_ID,
            )
        ],
    )
