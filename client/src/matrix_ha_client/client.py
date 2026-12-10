"""WebSocket client for matrix-ha-server."""

import asyncio
import base64
import itertools
import logging
from collections.abc import Callable
from typing import Any

import aiohttp

from .errors import (
    CannotConnect,
    ConnectionClosed,
    IncompatibleServer,
    InvalidToken,
    command_error,
)
from .models import (
    EVENTS,
    AccountStatus,
    EncryptionStatus,
    Event,
    MediaFile,
    PendingInvite,
    Room,
    ServerInfo,
    Settings,
    SetupResult,
)

SCHEMA_VERSION = 2

# the server takes messages up to this size, files travel base64 encoded
MAX_MESSAGE = 64 << 20

_LOGGER = logging.getLogger(__name__)


class MatrixHaClient:
    """One connection to the server. Use `connect`, then the commands."""

    def __init__(self, url: str, token: str, session: aiohttp.ClientSession) -> None:
        self._url = url
        self._token = token
        self._session = session
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task[None] | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._listeners: list[Callable[[Event], None]] = []
        self.server_info: ServerInfo | None = None

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def connect(self) -> ServerInfo:
        try:
            self._ws = await self._session.ws_connect(
                self._url,
                headers={"Authorization": f"Bearer {self._token}"},
                max_msg_size=MAX_MESSAGE,
            )
        except aiohttp.WSServerHandshakeError as err:
            if err.status == 401:
                raise InvalidToken from err
            raise CannotConnect(str(err)) from err
        except (aiohttp.ClientError, OSError) as err:
            raise CannotConnect(str(err)) from err

        msg = await self._ws.receive_json()
        info = ServerInfo(
            msg["server_version"], msg["schema_version"], msg["min_schema_version"]
        )
        if not info.min_schema_version <= SCHEMA_VERSION <= info.schema_version:
            await self._ws.close()
            raise IncompatibleServer(
                f"server speaks {info.min_schema_version}-{info.schema_version}, "
                f"client {SCHEMA_VERSION}"
            )
        self.server_info = info
        self._reader = asyncio.create_task(self._read())
        return info

    async def disconnect(self) -> None:
        if self._ws is not None:
            await self._ws.close()
        if self._reader is not None:
            await self._reader

    async def wait_closed(self) -> None:
        """Return when the connection is closed."""
        if self._reader is not None:
            await self._reader

    async def command(self, command: str, args: dict[str, Any] | None = None) -> Any:
        if self._ws is None or self._ws.closed:
            raise ConnectionClosed("not connected")
        msg_id = next(self._ids)
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = future
        try:
            await self._ws.send_json(
                {"id": msg_id, "command": command, "args": args or {}}
            )
            return await future
        finally:
            self._pending.pop(msg_id, None)

    async def _read(self) -> None:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                if raw.type is not aiohttp.WSMsgType.TEXT:
                    continue
                self._handle(raw.json())
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(ConnectionClosed("connection closed"))

    def _handle(self, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind in ("result", "error"):
            future = self._pending.get(msg.get("id"))  # type: ignore[arg-type]
            if future is None or future.done():
                _LOGGER.debug("answer for an unknown command: %s", msg)
            elif kind == "result":
                future.set_result(msg["result"])
            else:
                future.set_exception(command_error(msg))
        elif kind == "event":
            cls = EVENTS.get(msg.get("event", ""))
            if cls is None:
                return
            event = cls.from_dict(msg["data"])
            for listener in list(self._listeners):
                listener(event)

    async def subscribe(self, listener: Callable[[Event], None]) -> Callable[[], None]:
        """Call `listener` for each event. Returns a function that removes it."""
        self._listeners.append(listener)
        await self.command("subscribe")
        return lambda: self._listeners.remove(listener)

    async def account_status(self) -> AccountStatus:
        return AccountStatus.from_dict(await self.command("account.status"))

    async def login(self, homeserver: str, user: str, password: str) -> AccountStatus:
        args = {"homeserver": homeserver, "user": user, "password": password}
        result = await self.command("account.login", args)
        return AccountStatus(True, homeserver, result["user_id"], result["device_id"])

    async def logout(self) -> None:
        await self.command("account.logout")

    async def encryption_status(self) -> EncryptionStatus:
        return EncryptionStatus.from_dict(await self.command("encryption.status"))

    async def encryption_setup(
        self, recovery_key: str | None = None, password: str | None = None
    ) -> SetupResult:
        args = {
            k: v
            for k, v in (("recovery_key", recovery_key), ("password", password))
            if v
        }
        result = await self.command("encryption.setup", args)
        return SetupResult(result["outcome"], result.get("recovery_key"))

    async def encryption_reset(self, password: str | None = None) -> str:
        """Replace the identity. Returns the new recovery key."""
        result = await self.command(
            "encryption.reset", {"password": password} if password else {}
        )
        return str(result["recovery_key"])

    async def rooms(self) -> list[Room]:
        result = await self.command("rooms.list")
        return [Room.from_dict(r) for r in result["rooms"]]

    async def create_dm(self, user_id: str) -> str:
        return str(
            (await self.command("rooms.create_dm", {"user_id": user_id}))["room_id"]
        )

    async def send_message(self, room_id: str, text: str) -> str:
        result = await self.command("message.send", {"room_id": room_id, "text": text})
        return str(result["event_id"])

    async def react(self, room_id: str, event_id: str, key: str) -> str:
        args = {"room_id": room_id, "event_id": event_id, "key": key}
        return str((await self.command("message.react", args))["event_id"])

    async def send_media(
        self,
        room_id: str,
        name: str,
        data: bytes,
        *,
        mimetype: str | None = None,
        caption: str | None = None,
        voice: bool = False,
        duration_ms: int | None = None,
    ) -> str:
        """Send a file; `voice` sends audio as a voice message."""
        args: dict[str, Any] = {
            "room_id": room_id,
            "name": name,
            "data": base64.b64encode(data).decode(),
            "voice": voice,
        }
        optional = {
            "mimetype": mimetype,
            "caption": caption,
            "duration_ms": duration_ms,
        }
        args |= {k: v for k, v in optional.items() if v is not None}
        return str((await self.command("media.send", args))["event_id"])

    async def download_media(self, room_id: str, event_id: str) -> MediaFile:
        args = {"room_id": room_id, "event_id": event_id}
        result = await self.command("media.download", args)
        return MediaFile(
            result["name"], result.get("mimetype"), base64.b64decode(result["data"])
        )

    async def invites(self) -> list[PendingInvite]:
        """Open invites, kept because `InviteSettings.ask` is on."""
        result = await self.command("invites.list")
        return [PendingInvite.from_dict(i) for i in result["invites"]]

    async def accept_invite(self, room_id: str) -> None:
        """Join in the background; the outcome comes as an `InviteEvent`."""
        await self.command("invites.accept", {"room_id": room_id})

    async def reject_invite(self, room_id: str) -> None:
        await self.command("invites.reject", {"room_id": room_id})

    async def settings(self) -> Settings:
        return Settings.from_dict(await self.command("settings.get"))

    async def set_settings(self, settings: Settings) -> Settings:
        return Settings.from_dict(
            await self.command("settings.set", settings.to_dict())
        )
