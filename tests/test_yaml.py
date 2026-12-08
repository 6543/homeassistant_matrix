"""Tests for the import of the YAML config and the legacy notify service."""

from unittest.mock import AsyncMock

from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.const import CONF_PASSWORD, CONF_TOKEN, CONF_URL, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from matrix_ha_client import AccountStatus, CannotConnect, CommandError, InvalidAuth
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matrix.const import CONF_HOMESERVER, CONF_ROOM_ID, DOMAIN

from .conftest import HOMESERVER, ROOM_ID, TOKEN, URL, USER_ID

YAML = {
    CONF_HOMESERVER: HOMESERVER,
    CONF_USERNAME: USER_ID,
    CONF_PASSWORD: "pw",
    "rooms": [ROOM_ID, "#alias:example.org", "!gone:example.org"],
    "commands": [{"word": "ping", "name": "ping"}],
}
SERVER_INPUT = {CONF_URL: URL, CONF_TOKEN: TOKEN}


def logged_out_until_login(mock_client: AsyncMock) -> None:
    async def status() -> AccountStatus:
        if mock_client.login.await_count:
            return AccountStatus(True, HOMESERVER, USER_ID, "D")
        return AccountStatus(False)

    mock_client.account_status.side_effect = status


async def import_flow(hass: HomeAssistant) -> dict:
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: YAML})
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == SOURCE_IMPORT
    assert flow["step_id"] == "import_server"
    return flow


async def test_import(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    logged_out_until_login(mock_client)
    flow = await import_flow(hass)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "deprecated_yaml")
    assert issue is not None

    mock_client.connect.side_effect = CannotConnect
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], SERVER_INPUT
    )
    assert result["errors"] == {"base": "cannot_connect"}
    mock_client.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], SERVER_INPUT
    )
    mock_client.login.assert_called_once_with(HOMESERVER, USER_ID, "pw")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.data == SERVER_INPUT
    # only the YAML room the account is in
    assert [s.data[CONF_ROOM_ID] for s in entry.subentries.values()] == [ROOM_ID]
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_import_login_fails(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    mock_client.account_status.return_value = AccountStatus(False)
    mock_client.login.side_effect = InvalidAuth("invalid_auth", "")
    flow = await import_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], SERVER_INPUT
    )
    assert result["step_id"] == "login"
    assert result["errors"] == {"base": "invalid_auth"}


@pytest.mark.usefixtures("mock_client")
async def test_no_import_when_set_up(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: YAML})
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f for f in flows if f["context"]["source"] == SOURCE_IMPORT] == []
    assert ir.async_get(hass).async_get_issue(DOMAIN, "deprecated_yaml") is not None


@pytest.mark.usefixtures("mock_client")
async def test_import_same_account_aborts(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_IMPORT}, data=YAML
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def setup_legacy_notify(hass: HomeAssistant) -> None:
    assert await async_setup_component(
        hass, "notify", {"notify": [{"platform": DOMAIN, "default_room": ROOM_ID}]}
    )
    await hass.async_block_till_done()


async def test_legacy_notify(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    await setup_legacy_notify(hass)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)

    await hass.services.async_call(
        "notify", "notify", {"message": "hi", "title": "Door"}, blocking=True
    )
    mock_client.send_message.assert_called_with(ROOM_ID, "Door\nhi")
    await hass.services.async_call(
        "notify", "notify", {"message": "hi", "target": ["!a:x", "!b:x"]}, blocking=True
    )
    assert [c.args for c in mock_client.send_message.call_args_list[-2:]] == [
        ("!a:x", "hi"),
        ("!b:x", "hi"),
    ]

    mock_client.send_message.side_effect = CommandError("internal", "")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "notify", "notify", {"message": "hi"}, blocking=True
        )


@pytest.mark.usefixtures("mock_client")
async def test_legacy_notify_not_loaded(hass: HomeAssistant) -> None:
    await setup_legacy_notify(hass)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "notify", "notify", {"message": "hi"}, blocking=True
        )
