"""Fixtures for the Matrix integration tests."""

import asyncio
from collections.abc import Generator
from unittest.mock import AsyncMock, patch

from homeassistant.const import CONF_TOKEN, CONF_URL
from matrix_ha_client import AccountStatus, EncryptionStatus, Settings, SetupResult
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matrix.const import DOMAIN

URL = "ws://matrix-server:8765/ws"
TOKEN = "token"
HOMESERVER = "https://matrix.example.org"
USER_ID = "@ha:example.org"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components in every test."""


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
