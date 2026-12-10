"""Config flow for the Matrix integration."""

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import (
    CONF_ACTION,
    CONF_PASSWORD,
    CONF_TOKEN,
    CONF_URL,
    CONF_USERNAME,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from matrix_ha_client import (
    ApprovalRequired,
    CannotConnect,
    CommandError,
    HomeserverUnreachable,
    IncompatibleServer,
    InvalidAuth,
    InvalidRecoveryKey,
    InvalidToken,
    InviteSettings,
    MatrixHaClient,
    PasswordRequired,
    Settings,
    SetupResult,
)
import probatio

from . import MatrixConfigEntry
from .const import (
    CONF_ALLOW_SERVERS,
    CONF_ALLOW_USERS,
    CONF_ASK,
    CONF_ASSIST,
    CONF_HOMESERVER,
    CONF_RECOVERY_KEY,
    CONF_ROOM_ID,
    CONF_ROOMS,
    CONF_SAVED,
    CONF_USER_ID,
    DOMAIN,
    SUBENTRY_ROOM,
)
from .encryption import async_check_encryption

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
URL = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))

USER_SCHEMA = probatio.Schema(
    {probatio.Required(CONF_URL): URL, probatio.Required(CONF_TOKEN): PASSWORD}
)
TOKEN_SCHEMA = probatio.Schema({probatio.Required(CONF_TOKEN): PASSWORD})
LOGIN_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOMESERVER): URL,
        probatio.Required(CONF_USERNAME): str,
        probatio.Required(CONF_PASSWORD): PASSWORD,
    }
)
OPTIONAL_PASSWORD_SCHEMA = probatio.Schema({probatio.Optional(CONF_PASSWORD): PASSWORD})
RECOVERY_KEY_SCHEMA = probatio.Schema({probatio.Required(CONF_RECOVERY_KEY): PASSWORD})
SAVED_SCHEMA = probatio.Schema({probatio.Required(CONF_SAVED, default=False): bool})
LIST = TextSelector(TextSelectorConfig(multiple=True))
INVITES_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_ALLOW_USERS, default=[]): LIST,
        probatio.Optional(CONF_ALLOW_SERVERS, default=[]): LIST,
        probatio.Optional(CONF_ASK, default=False): bool,
    }
)


class MatrixConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect to the Matrix server, log in and set up the encryption."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> MatrixOptionsFlow:
        """Invite settings and the encryption of a set-up account."""
        return MatrixOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Rooms the account sends to and receives from."""
        return {SUBENTRY_ROOM: RoomSubentryFlow}

    def __init__(self) -> None:
        self._client: MatrixHaClient | None = None
        self._data: dict[str, Any] = {}
        self._user_id = ""
        self._recovery_key = ""
        self._approval_url = ""
        self._import: dict[str, Any] = {}

    @property
    def client(self) -> MatrixHaClient:
        assert self._client is not None
        return self._client

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Server URL and token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._connect(user_input[CONF_URL], user_input[CONF_TOKEN])
            if not errors:
                self._data = user_input
                return await self._after_connect()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """The YAML config of the core Matrix integration."""
        await self.async_set_unique_id(import_data[CONF_USERNAME])
        self._abort_if_unique_id_configured()
        self._import = import_data
        return await self.async_step_import_server()

    async def async_step_import_server(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """YAML has no Matrix server: ask for it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._connect(user_input[CONF_URL], user_input[CONF_TOKEN])
            if not errors:
                self._data = user_input
                return await self._after_connect()
        return self.async_show_form(
            step_id="import_server",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
            description_placeholders={"user": self._import[CONF_USERNAME]},
        )

    async def async_step_hassio(
        self, discovery_info: HassioServiceInfo
    ) -> ConfigFlowResult:
        """The Matrix server app announced itself."""
        url = f"ws://{discovery_info.config['host']}:{discovery_info.config['port']}/ws"
        token = discovery_info.config[CONF_TOKEN]
        for entry in self._async_current_entries(include_ignore=False):
            if entry.data[CONF_URL] == url:
                # the app may have a new token after a reinstall
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={CONF_TOKEN: token},
                    reason="already_configured_server",
                    reload_even_if_entry_is_unchanged=False,
                )
        await self._async_handle_discovery_without_unique_id()
        self._data = {CONF_URL: url, CONF_TOKEN: token}
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before connecting to the app."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._connect(self._data[CONF_URL], self._data[CONF_TOKEN])
            if not errors:
                return await self._after_connect()
        return self.async_show_form(step_id="hassio_confirm", errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The token or the Matrix session stopped working."""
        self._data = dict(entry_data)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Check the token, log in again if needed."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._connect(self._data[CONF_URL], user_input[CONF_TOKEN])
            if not errors:
                self._data[CONF_TOKEN] = user_input[CONF_TOKEN]
                return await self._after_connect()
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=TOKEN_SCHEMA, errors=errors
        )

    async def async_step_login(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Log in to the Matrix account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                status = await self.client.login(
                    user_input[CONF_HOMESERVER],
                    user_input[CONF_USERNAME],
                    user_input[CONF_PASSWORD],
                )
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except HomeserverUnreachable:
                errors["base"] = "homeserver_unreachable"
            except CommandError as err:
                if err.code == "invalid_args":
                    errors["base"] = "invalid_login_input"
                else:
                    _LOGGER.exception("Unexpected error")
                    errors["base"] = "unknown"
            else:
                assert status.user_id is not None
                return await self._logged_in(status.user_id)
        suggested = {k: v for k, v in (user_input or {}).items() if k != CONF_PASSWORD}
        return self.async_show_form(
            step_id="login",
            data_schema=self.add_suggested_values_to_schema(LOGIN_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_encryption(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Make the encryption usable."""
        if (await self.client.encryption_status()).identity == "ready":
            return await self._finish()
        return await self._setup()

    async def async_step_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The homeserver wants the password to create the encryption identity."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                return await self._setup(password=user_input.get(CONF_PASSWORD))
            except InvalidAuth:
                errors["base"] = "invalid_auth"
        return self.async_show_form(
            step_id="password", data_schema=OPTIONAL_PASSWORD_SCHEMA, errors=errors
        )

    async def async_step_approval(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The homeserver wants approval in a browser."""
        if user_input is not None:
            return await self._setup()
        return self.async_show_form(
            step_id="approval",
            data_schema=probatio.Schema({}),
            description_placeholders={"url": self._approval_url},
        )

    async def async_step_unverified(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The account has an encryption identity this device cannot unlock."""
        return self.async_show_menu(
            step_id="unverified", menu_options=["restore", "reset"]
        )

    async def async_step_restore(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Unlock the encryption with the recovery key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self.client.encryption_setup(
                    recovery_key=user_input[CONF_RECOVERY_KEY]
                )
            except InvalidRecoveryKey:
                errors["base"] = "invalid_recovery_key"
            else:
                return await self._finish()
        return self.async_show_form(
            step_id="restore", data_schema=RECOVERY_KEY_SCHEMA, errors=errors
        )

    async def async_step_reset(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the encryption identity."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                key = await self.client.encryption_reset(user_input.get(CONF_PASSWORD))
            except PasswordRequired:
                errors["base"] = "password_required"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except ApprovalRequired as err:
                self._approval_url = err.url
                errors["base"] = "approval_required"
            else:
                self._recovery_key = key
                return await self.async_step_recovery_key()
        return self.async_show_form(
            step_id="reset",
            data_schema=OPTIONAL_PASSWORD_SCHEMA,
            errors=errors,
            description_placeholders={"url": self._approval_url},
        )

    async def async_step_recovery_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the new recovery key once."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_SAVED]:
                return await self._finish()
            errors["base"] = "confirm_saved"
        return self.async_show_form(
            step_id="recovery_key",
            data_schema=SAVED_SCHEMA,
            errors=errors,
            description_placeholders={"recovery_key": self._recovery_key},
        )

    async def _connect(self, url: str, token: str) -> dict[str, str]:
        await self._disconnect()
        client = MatrixHaClient(url, token, async_get_clientsession(self.hass))
        try:
            await client.connect()
        except InvalidToken:
            return {"base": "invalid_token"}
        except IncompatibleServer:
            return {"base": "incompatible_server"}
        except CannotConnect:
            return {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error")
            return {"base": "unknown"}
        self._client = client
        return {}

    async def _after_connect(self) -> ConfigFlowResult:
        status = await self.client.account_status()
        if not status.logged_in and self._import:
            # log in with the YAML credentials, the form shows what failed
            return await self.async_step_login(
                {
                    CONF_HOMESERVER: self._import[CONF_HOMESERVER],
                    CONF_USERNAME: self._import[CONF_USERNAME],
                    CONF_PASSWORD: self._import[CONF_PASSWORD],
                }
            )
        if not status.logged_in:
            return await self.async_step_login()
        assert status.user_id is not None
        return await self._logged_in(status.user_id)

    async def _logged_in(self, user_id: str) -> ConfigFlowResult:
        self._user_id = user_id
        await self.async_set_unique_id(user_id)
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
        else:
            self._abort_if_unique_id_configured()
        return await self.async_step_encryption()

    async def _setup(self, password: str | None = None) -> ConfigFlowResult:
        """Run the encryption setup and go to the step its result needs."""
        try:
            result: SetupResult = await self.client.encryption_setup(password=password)
        except PasswordRequired:
            return await self.async_step_password()
        except ApprovalRequired as err:
            self._approval_url = err.url
            return await self.async_step_approval()
        if result.outcome == "created":
            assert result.recovery_key is not None
            self._recovery_key = result.recovery_key
            return await self.async_step_recovery_key()
        if result.outcome == "unverified":
            return await self.async_step_unverified()
        return await self._finish()

    async def _finish(self) -> ConfigFlowResult:
        subentries = await self._imported_rooms() if self._import else []
        await self._disconnect()
        data = {CONF_URL: self._data[CONF_URL], CONF_TOKEN: self._data[CONF_TOKEN]}
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data=data
            )
        return self.async_create_entry(
            title=self._user_id, data=data, subentries=subentries
        )

    async def _imported_rooms(self) -> list[ConfigSubentryData]:
        """The YAML rooms the account is in. Aliases and other rooms are skipped."""
        joined = {r.room_id: r.name or r.room_id for r in await self.client.rooms()}
        rooms: list[ConfigSubentryData] = []
        for room_id in self._import[CONF_ROOMS]:
            if room_id not in joined:
                _LOGGER.warning(
                    "Not importing room %s: the account is not in it", room_id
                )
                continue
            rooms.append(
                ConfigSubentryData(
                    data={CONF_ROOM_ID: room_id},
                    subentry_type=SUBENTRY_ROOM,
                    title=joined[room_id],
                    unique_id=room_id,
                )
            )
        return rooms

    async def _disconnect(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
            self._client = None

    def async_remove(self) -> None:
        """Close the connection of an abandoned flow."""
        if self._client is not None:
            self.hass.async_create_task(self._client.disconnect())


class MatrixOptionsFlow(OptionsFlow):
    """Invite settings, restore or reset the encryption."""

    config_entry: MatrixConfigEntry

    def __init__(self) -> None:
        self._recovery_key = ""
        self._approval_url = ""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the encryption status and what can be changed."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        client = self.config_entry.runtime_data
        status = await client.encryption_status()
        menu = ["invites", "restore", "reset"]
        if await client.invites():
            menu.insert(0, "pending")
        return self.async_show_menu(
            step_id="init",
            menu_options=menu,
            description_placeholders={
                "identity": status.identity,
                "device_verified": "yes" if status.device_verified else "no",
                "backup": status.backup,
            },
        )

    async def async_step_invites(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Who may invite the account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            settings = Settings(
                InviteSettings(
                    user_input[CONF_ALLOW_USERS],
                    user_input[CONF_ALLOW_SERVERS],
                    user_input[CONF_ASK],
                )
            )
            try:
                await self.config_entry.runtime_data.set_settings(settings)
            except CommandError as err:
                if err.code != "invalid_args":
                    _LOGGER.exception("Unexpected error")
                    errors["base"] = "unknown"
                else:
                    errors["base"] = "invalid_invite"
            else:
                return self.async_create_entry(
                    data={**self.config_entry.options, **user_input}
                )
        return self.async_show_form(
            step_id="invites",
            data_schema=self.add_suggested_values_to_schema(
                INVITES_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
        )

    async def async_step_pending(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Accept or reject an open invite."""
        client = self.config_entry.runtime_data
        if user_input is not None:
            room_id = user_input[CONF_ROOM_ID]
            accept = user_input[CONF_ACTION] == "accept"
            try:
                if accept:
                    await client.accept_invite(room_id)
                else:
                    await client.reject_invite(room_id)
            except CommandError as err:
                if err.code != "invalid_args":
                    raise
                return self.async_abort(reason="invite_gone")
            return self.async_abort(
                reason="invite_accepted" if accept else "invite_rejected"
            )
        invites = await client.invites()
        if not invites:
            return self.async_abort(reason="invite_gone")
        options = [
            SelectOptionDict(
                value=i.room_id,
                label=f"{i.inviter or '?'}: {i.name or i.room_id}",
            )
            for i in invites
        ]
        return self.async_show_form(
            step_id="pending",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_ROOM_ID): SelectSelector(
                        SelectSelectorConfig(options=options)
                    ),
                    probatio.Required(CONF_ACTION): SelectSelector(
                        SelectSelectorConfig(
                            options=["accept", "reject"], translation_key=CONF_ACTION
                        )
                    ),
                }
            ),
        )

    async def async_step_restore(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Unlock the encryption with the recovery key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self.config_entry.runtime_data.encryption_setup(
                    recovery_key=user_input[CONF_RECOVERY_KEY]
                )
            except InvalidRecoveryKey:
                errors["base"] = "invalid_recovery_key"
            else:
                return await self._done()
        return self.async_show_form(
            step_id="restore", data_schema=RECOVERY_KEY_SCHEMA, errors=errors
        )

    async def async_step_reset(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the encryption identity."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                key = await self.config_entry.runtime_data.encryption_reset(
                    user_input.get(CONF_PASSWORD)
                )
            except PasswordRequired:
                errors["base"] = "password_required"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except ApprovalRequired as err:
                self._approval_url = err.url
                errors["base"] = "approval_required"
            else:
                self._recovery_key = key
                return await self.async_step_recovery_key()
        return self.async_show_form(
            step_id="reset",
            data_schema=OPTIONAL_PASSWORD_SCHEMA,
            errors=errors,
            description_placeholders={"url": self._approval_url},
        )

    async def async_step_recovery_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the new recovery key once."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_SAVED]:
                return await self._done()
            errors["base"] = "confirm_saved"
        return self.async_show_form(
            step_id="recovery_key",
            data_schema=SAVED_SCHEMA,
            errors=errors,
            description_placeholders={"recovery_key": self._recovery_key},
        )

    async def _done(self) -> ConfigFlowResult:
        entry = self.config_entry
        await async_check_encryption(
            self.hass, entry.entry_id, entry.title, entry.runtime_data
        )
        return self.async_create_entry(data=dict(entry.options))


class RoomSubentryFlow(ConfigSubentryFlow):
    """Add a joined room, or open a direct chat with a user."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Pick a room or enter a Matrix ID."""
        entry: MatrixConfigEntry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        client = entry.runtime_data
        added = {s.unique_id for s in entry.subentries.values()}
        rooms = {r.room_id: r.name or r.room_id for r in await client.rooms()}
        options = [
            SelectOptionDict(value=room_id, label=name)
            for room_id, name in rooms.items()
            if room_id not in added
        ]
        errors: dict[str, str] = {}
        if user_input is not None:
            room_id = user_input.get(CONF_ROOM_ID)
            user_id = user_input.get(CONF_USER_ID)
            assist = user_input[CONF_ASSIST]
            if bool(room_id) == bool(user_id):
                errors["base"] = "room_or_user"
            elif room_id:
                return self.async_create_entry(
                    title=rooms[room_id],
                    data={CONF_ROOM_ID: room_id, CONF_ASSIST: assist},
                    unique_id=room_id,
                )
            else:
                try:
                    room_id = await client.create_dm(user_id)
                except CommandError:
                    errors["base"] = "cannot_create_dm"
                else:
                    return self.async_create_entry(
                        title=user_id,
                        data={CONF_ROOM_ID: room_id, CONF_ASSIST: assist},
                        unique_id=room_id,
                    )
        schema = probatio.Schema(
            {
                probatio.Optional(CONF_ROOM_ID): SelectSelector(
                    SelectSelectorConfig(options=options)
                ),
                probatio.Optional(CONF_USER_ID): str,
                probatio.Required(CONF_ASSIST, default=False): bool,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
