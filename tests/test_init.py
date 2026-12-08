"""Tests for setting up the Matrix integration."""

import asyncio
from unittest.mock import AsyncMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from matrix_ha_client import AccountStatus, CannotConnect, InvalidToken
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    await setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.runtime_data is mock_client

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    mock_client.disconnect.assert_called_once()


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (CannotConnect, ConfigEntryState.SETUP_RETRY),
        (InvalidToken, ConfigEntryState.SETUP_ERROR),
    ],
)
async def test_connect_errors(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
    error: type[Exception],
    state: ConfigEntryState,
) -> None:
    mock_client.connect.side_effect = error
    await setup(hass, mock_config_entry)
    assert mock_config_entry.state is state


async def test_logged_out_starts_reauth(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    mock_client.account_status.return_value = AccountStatus(False)
    await setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_reload_when_connection_closes(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    closed = asyncio.Event()
    waits = iter([closed, asyncio.Event()])

    async def wait_closed() -> None:
        await next(waits).wait()

    mock_client.wait_closed.side_effect = wait_closed
    await setup(hass, mock_config_entry)
    assert mock_client.connect.call_count == 1

    closed.set()
    # let the watcher task run, it schedules the reload
    await asyncio.sleep(0)
    await hass.async_block_till_done()
    assert mock_client.connect.call_count == 2
    assert mock_config_entry.state is ConfigEntryState.LOADED
