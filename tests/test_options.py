"""Tests for the Matrix options flow, settings and the repair issue."""

from unittest.mock import AsyncMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from matrix_ha_client import (
    ApprovalRequired,
    CommandError,
    EncryptionStatus,
    InvalidAuth,
    InvalidRecoveryKey,
    InviteSettings,
    PasswordRequired,
    PendingInvite,
    Settings,
    SetupResult,
)
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matrix.const import (
    CONF_ALLOW_SERVERS,
    CONF_ALLOW_USERS,
    CONF_ASK,
    CONF_RECOVERY_KEY,
    CONF_SAVED,
    DOMAIN,
)

INVITES = {
    CONF_ALLOW_USERS: ["@alice:example.org"],
    CONF_ALLOW_SERVERS: ["x.org"],
    CONF_ASK: True,
}
ALICE = Settings(InviteSettings(["@alice:example.org"], ["x.org"], ask=True))
PENDING = PendingInvite("!new:x", "@bob:x", True, None)
UNVERIFIED = EncryptionStatus("unverified", False, "disabled", False)
READY = EncryptionStatus("ready", True, "enabled", True)


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"encryption_{entry.entry_id}")


async def open_menu(hass: HomeAssistant, entry: MockConfigEntry, step: str) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def test_menu_shows_status(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    await setup(hass, mock_config_entry)
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["description_placeholders"] == {
        "identity": "ready",
        "device_verified": "yes",
        "backup": "enabled",
    }
    assert "pending" not in result["menu_options"]


async def test_not_loaded(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_loaded"


async def test_invites(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    await setup(hass, mock_config_entry)
    result = await open_menu(hass, mock_config_entry, "invites")
    for code, key in (("invalid_args", "invalid_invite"), ("internal", "unknown")):
        mock_client.set_settings.side_effect = CommandError(code, "")
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], INVITES
        )
        assert result["errors"] == {"base": key}
    mock_client.set_settings.side_effect = lambda s: s
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], INVITES
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == INVITES
    mock_client.set_settings.assert_called_with(ALICE)
    await hass.async_block_till_done()
    # reloaded with the new options
    assert mock_client.connect.call_count == 2
    assert mock_config_entry.state is ConfigEntryState.LOADED


async def test_pending(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    await setup(hass, mock_config_entry)
    mock_client.invites.return_value = [PENDING]
    answers = (("accept", "invite_accepted"), ("reject", "invite_rejected"))
    for action, reason in answers:
        result = await open_menu(hass, mock_config_entry, "pending")
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"room_id": "!new:x", "action": action}
        )
        assert result["reason"] == reason
    mock_client.accept_invite.assert_called_once_with("!new:x")
    mock_client.reject_invite.assert_called_once_with("!new:x")

    # answered elsewhere in the meantime
    result = await open_menu(hass, mock_config_entry, "pending")
    mock_client.accept_invite.side_effect = CommandError("invalid_args", "")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"room_id": "!new:x", "action": "accept"}
    )
    assert result["reason"] == "invite_gone"
    result = await open_menu(hass, mock_config_entry, "pending")
    mock_client.accept_invite.side_effect = CommandError("internal", "")
    with pytest.raises(CommandError):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {"room_id": "!new:x", "action": "accept"}
        )
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    mock_client.invites.return_value = []
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "pending"}
    )
    assert result["reason"] == "invite_gone"


async def test_restore(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    mock_client.encryption_status.return_value = UNVERIFIED
    await setup(hass, mock_config_entry)
    assert issue(hass, mock_config_entry) is not None

    result = await open_menu(hass, mock_config_entry, "restore")
    mock_client.encryption_setup.side_effect = InvalidRecoveryKey("x", "")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_RECOVERY_KEY: "bad"}
    )
    assert result["errors"] == {"base": "invalid_recovery_key"}
    mock_client.encryption_setup.side_effect = None
    mock_client.encryption_setup.return_value = SetupResult("recovered")
    mock_client.encryption_status.return_value = READY
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_RECOVERY_KEY: "good"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert issue(hass, mock_config_entry) is None


async def test_reset(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    await setup(hass, mock_config_entry)
    result = await open_menu(hass, mock_config_entry, "reset")
    for error, key in (
        (PasswordRequired("x", ""), "password_required"),
        (InvalidAuth("x", ""), "invalid_auth"),
        (ApprovalRequired("x", "", {"url": "https://ok"}), "approval_required"),
    ):
        mock_client.encryption_reset.side_effect = error
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
        assert result["errors"] == {"base": key}
    assert result["description_placeholders"] == {"url": "https://ok"}
    mock_client.encryption_reset.side_effect = None
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PASSWORD: "pw"}
    )
    assert result["description_placeholders"] == {"recovery_key": "NEW KEY"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SAVED: False}
    )
    assert result["errors"] == {"base": "confirm_saved"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SAVED: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(("server", "pushed"), [(Settings(), True), (ALICE, False)])
async def test_setup_pushes_settings(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    server: Settings,
    pushed: bool,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="@ha:x",
        data={"url": "u", "token": "t"},
        options=INVITES,
    )
    mock_client.settings.return_value = server
    await setup(hass, entry)
    assert mock_client.set_settings.called is pushed
    if pushed:
        mock_client.set_settings.assert_called_with(ALICE)


async def test_setup_survives_rejected_settings(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    mock_client.settings.return_value = ALICE
    mock_client.set_settings.side_effect = CommandError("invalid_args", "")
    await setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED


async def test_issue_removed_with_entry(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    mock_client.encryption_status.return_value = UNVERIFIED
    await setup(hass, mock_config_entry)
    assert issue(hass, mock_config_entry) is not None
    await hass.config_entries.async_remove(mock_config_entry.entry_id)
    assert issue(hass, mock_config_entry) is None
