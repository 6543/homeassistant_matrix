"""Tests for the Matrix config flow."""

from unittest.mock import AsyncMock

from homeassistant.config_entries import SOURCE_HASSIO, SOURCE_USER
from homeassistant.const import CONF_PASSWORD, CONF_TOKEN, CONF_URL, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from matrix_ha_client import (
    AccountStatus,
    ApprovalRequired,
    CannotConnect,
    CommandError,
    EncryptionStatus,
    HomeserverUnreachable,
    IncompatibleServer,
    InvalidAuth,
    InvalidRecoveryKey,
    InvalidToken,
    PasswordRequired,
    SetupResult,
)
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matrix.const import (
    CONF_HOMESERVER,
    CONF_RECOVERY_KEY,
    CONF_SAVED,
    DOMAIN,
)

from .conftest import HOMESERVER, TOKEN, URL, USER_ID

USER_INPUT = {CONF_URL: URL, CONF_TOKEN: TOKEN}
LOGIN_INPUT = {CONF_HOMESERVER: HOMESERVER, CONF_USERNAME: USER_ID, CONF_PASSWORD: "pw"}
ENTRY_DATA = {CONF_URL: URL, CONF_TOKEN: TOKEN}
NOT_READY = EncryptionStatus("missing", False, "disabled", False)


def discovery(token: str = TOKEN) -> HassioServiceInfo:
    return HassioServiceInfo(
        config={"host": "matrix-server", "port": 8765, CONF_TOKEN: token},
        name="Matrix",
        slug="matrix",
        uuid="1234",
    )


async def discover(hass: HomeAssistant, token: str = TOKEN) -> dict:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=discovery(token)
    )


async def start(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)


def assert_created(result: dict) -> None:
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == USER_ID
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == USER_ID


@pytest.mark.usefixtures("mock_client")
async def test_server_already_logged_in(hass: HomeAssistant) -> None:
    assert_created(await start(hass))


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (InvalidToken, "invalid_token"),
        (IncompatibleServer, "incompatible_server"),
        (CannotConnect, "cannot_connect"),
        (ValueError, "unknown"),
    ],
)
async def test_server_errors(
    hass: HomeAssistant, mock_client: AsyncMock, error: type[Exception], key: str
) -> None:
    mock_client.connect.side_effect = error
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    mock_client.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert_created(result)


async def test_login_and_new_identity(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    mock_client.account_status.return_value = AccountStatus(False)
    mock_client.encryption_status.return_value = NOT_READY
    mock_client.encryption_setup.return_value = SetupResult("created", "KEY 123")

    result = await start(hass)
    assert result["step_id"] == "login"
    for error, key in (
        (InvalidAuth("invalid_auth", ""), "invalid_auth"),
        (HomeserverUnreachable("cannot_connect", ""), "homeserver_unreachable"),
        (CommandError("invalid_args", ""), "invalid_login_input"),
        (CommandError("internal", ""), "unknown"),
    ):
        mock_client.login.side_effect = error
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], LOGIN_INPUT
        )
        assert result["errors"] == {"base": key}
    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], LOGIN_INPUT
    )
    mock_client.login.assert_called_with(HOMESERVER, USER_ID, "pw")

    assert result["step_id"] == "recovery_key"
    assert result["description_placeholders"] == {"recovery_key": "KEY 123"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SAVED: False}
    )
    assert result["errors"] == {"base": "confirm_saved"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SAVED: True}
    )
    assert_created(result)
    mock_client.disconnect.assert_called()


async def test_setup_needs_password(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    mock_client.encryption_status.return_value = NOT_READY
    mock_client.encryption_setup.side_effect = [
        PasswordRequired("password_required", ""),
        InvalidAuth("invalid_auth", ""),
        SetupResult("created", "KEY"),
    ]
    result = await start(hass)
    assert result["step_id"] == "password"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "pw"}
    )
    mock_client.encryption_setup.assert_called_with(password="pw")
    assert result["step_id"] == "recovery_key"


async def test_setup_needs_approval(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    mock_client.encryption_status.return_value = NOT_READY
    mock_client.encryption_setup.side_effect = [
        ApprovalRequired("approval_required", "", {"url": "https://approve"}),
        SetupResult("ready"),
    ]
    result = await start(hass)
    assert result["step_id"] == "approval"
    assert result["description_placeholders"] == {"url": "https://approve"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert_created(result)


async def test_unverified_restore(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    mock_client.encryption_status.return_value = NOT_READY
    mock_client.encryption_setup.side_effect = [
        SetupResult("unverified"),
        InvalidRecoveryKey("invalid_recovery_key", ""),
        SetupResult("recovered"),
    ]
    result = await start(hass)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "restore"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_RECOVERY_KEY: "bad"}
    )
    assert result["errors"] == {"base": "invalid_recovery_key"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_RECOVERY_KEY: "good"}
    )
    mock_client.encryption_setup.assert_called_with(recovery_key="good")
    assert_created(result)


async def test_unverified_reset(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    mock_client.encryption_status.return_value = NOT_READY
    mock_client.encryption_setup.return_value = SetupResult("unverified")
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reset"}
    )
    assert result["step_id"] == "reset"
    for error, key in (
        (PasswordRequired("password_required", ""), "password_required"),
        (InvalidAuth("invalid_auth", ""), "invalid_auth"),
        (
            ApprovalRequired("approval_required", "", {"url": "https://ok"}),
            "approval_required",
        ),
    ):
        mock_client.encryption_reset.side_effect = error
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "pw"}
        )
        assert result["errors"] == {"base": key}
    assert result["description_placeholders"] == {"url": "https://ok"}
    mock_client.encryption_reset.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "pw"}
    )
    assert result["step_id"] == "recovery_key"
    assert result["description_placeholders"] == {"recovery_key": "NEW KEY"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SAVED: True}
    )
    assert_created(result)


@pytest.mark.usefixtures("mock_client")
async def test_already_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    mock_client.connect.side_effect = InvalidToken
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TOKEN: "bad"}
    )
    assert result["errors"] == {"base": "invalid_token"}
    mock_client.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TOKEN: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data == {CONF_URL: URL, CONF_TOKEN: "new"}
    # the reload after reauth must finish before the test ends
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_reauth_login_other_account(
    hass: HomeAssistant, mock_client: AsyncMock, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    mock_client.account_status.return_value = AccountStatus(False)
    mock_client.login.return_value = AccountStatus(True, HOMESERVER, "@other:x", "D")
    result = await mock_config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TOKEN: TOKEN}
    )
    assert result["step_id"] == "login"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], LOGIN_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"


async def test_hassio_discovery(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    result = await discover(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "hassio_confirm"

    mock_client.connect.side_effect = CannotConnect
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "cannot_connect"}

    mock_client.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert_created(result)


@pytest.mark.usefixtures("mock_client")
async def test_hassio_discovery_new_token(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await discover(hass, "new token")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured_server"
    assert mock_config_entry.data[CONF_TOKEN] == "new token"
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


@pytest.mark.usefixtures("mock_client")
async def test_hassio_discovery_other_server(hass: HomeAssistant) -> None:
    MockConfigEntry(
        domain=DOMAIN, data={**ENTRY_DATA, CONF_URL: "ws://elsewhere:8765/ws"}
    ).add_to_hass(hass)
    result = await discover(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
