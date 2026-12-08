import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import aiohttp
import pytest
from aiohttp import web

from matrix_ha_client import (
    AccountStatus,
    ApprovalRequired,
    CannotConnect,
    CommandError,
    ConnectionClosed,
    IncompatibleServer,
    InvalidAuth,
    InvalidToken,
    MatrixHaClient,
    MediaEvent,
    MediaFile,
    MessageEvent,
    ReactionEvent,
    Settings,
)

TOKEN = "test-token"

Handler = Callable[[dict[str, Any]], Any]


@dataclass
class FakeServer:
    """Speaks the protocol with canned answers."""

    url: str = ""
    schema: tuple[int, int] = (1, 1)
    handlers: dict[str, Handler] = field(default_factory=dict)
    received: list[dict[str, Any]] = field(default_factory=list)
    sockets: list[web.WebSocketResponse] = field(default_factory=list)

    async def ws(self, request: web.Request) -> web.StreamResponse:
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return web.Response(status=401)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets.append(ws)
        await ws.send_json(
            {
                "type": "server_info",
                "server_version": "0.1.0",
                "schema_version": self.schema[1],
                "min_schema_version": self.schema[0],
            }
        )
        async for msg in ws:
            cmd = msg.json()
            self.received.append(cmd)
            handler = self.handlers.get(cmd["command"])
            if handler is None:
                await ws.send_json(
                    {
                        "type": "error",
                        "id": cmd["id"],
                        "code": "unknown_command",
                        "message": "",
                    }
                )
                continue
            answer = handler(cmd.get("args", {}))
            if answer is None:  # leave it unanswered
                continue
            if "code" in answer:
                await ws.send_json({"type": "error", "id": cmd["id"], **answer})
            else:
                await ws.send_json(
                    {"type": "result", "id": cmd["id"], "result": answer}
                )
        return ws

    async def event(self, name: str, data: dict[str, Any]) -> None:
        for ws in self.sockets:
            await ws.send_json({"type": "event", "event": name, "data": data})


@pytest.fixture
async def server() -> AsyncIterator[FakeServer]:
    fake = FakeServer()
    app = web.Application()
    app.router.add_get("/ws", fake.ws)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    fake.url = f"ws://127.0.0.1:{port}/ws"
    yield fake
    await runner.cleanup()


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as s:
        yield s


@pytest.fixture
async def client(
    server: FakeServer, session: aiohttp.ClientSession
) -> AsyncIterator[MatrixHaClient]:
    c = MatrixHaClient(server.url, TOKEN, session)
    await c.connect()
    yield c
    await c.disconnect()


async def test_connect(server: FakeServer, session: aiohttp.ClientSession) -> None:
    c = MatrixHaClient(server.url, TOKEN, session)
    info = await c.connect()
    assert info.schema_version == 1
    assert c.connected
    await c.disconnect()
    assert not c.connected


async def test_wrong_token(server: FakeServer, session: aiohttp.ClientSession) -> None:
    with pytest.raises(InvalidToken):
        await MatrixHaClient(server.url, "wrong", session).connect()


async def test_unreachable(session: aiohttp.ClientSession) -> None:
    with pytest.raises(CannotConnect):
        await MatrixHaClient("ws://127.0.0.1:1/ws", TOKEN, session).connect()


@pytest.mark.parametrize("schema", [(2, 3), (0, 0)])
async def test_incompatible_server(
    server: FakeServer, session: aiohttp.ClientSession, schema: tuple[int, int]
) -> None:
    server.schema = schema
    with pytest.raises(IncompatibleServer):
        await MatrixHaClient(server.url, TOKEN, session).connect()


async def test_results(server: FakeServer, client: MatrixHaClient) -> None:
    server.handlers["account.status"] = lambda _: {"logged_in": False}
    server.handlers["account.login"] = lambda _: {"user_id": "@ha:x", "device_id": "D"}
    server.handlers["encryption.setup"] = lambda _: {
        "outcome": "created",
        "recovery_key": "K",
    }
    server.handlers["rooms.list"] = lambda _: {
        "rooms": [
            {"room_id": "!r:x", "name": "Home", "encrypted": True, "direct": False}
        ]
    }
    server.handlers["settings.set"] = lambda args: args

    assert await client.account_status() == AccountStatus(False)
    status = await client.login("https://x", "@ha:x", "pw")
    assert (status.user_id, status.device_id) == ("@ha:x", "D")
    assert server.received[-1]["args"] == {
        "homeserver": "https://x",
        "user": "@ha:x",
        "password": "pw",
    }
    setup = await client.encryption_setup()
    assert (setup.outcome, setup.recovery_key) == ("created", "K")
    assert server.received[-1]["args"] == {}
    rooms = await client.rooms()
    assert [r.name for r in rooms] == ["Home"]
    settings = Settings.from_dict({"invite": {"allow_users": ["@a:x"]}})
    assert await client.set_settings(settings) == settings


@pytest.mark.parametrize(
    ("code", "data", "cls"),
    [
        ("invalid_auth", None, InvalidAuth),
        ("approval_required", {"url": "https://approve"}, ApprovalRequired),
        ("something_new", None, CommandError),
    ],
)
async def test_errors(
    server: FakeServer,
    client: MatrixHaClient,
    code: str,
    data: dict[str, Any] | None,
    cls: type[CommandError],
) -> None:
    server.handlers["encryption.reset"] = lambda _: {
        "code": code,
        "message": "m",
        "data": data,
    }
    with pytest.raises(cls) as err:
        await client.encryption_reset("pw")
    assert err.value.code == code
    if cls is ApprovalRequired:
        assert err.value.url == "https://approve"  # type: ignore[attr-defined]


async def test_events(server: FakeServer, client: MatrixHaClient) -> None:
    server.handlers["subscribe"] = lambda _: {}
    got: list[object] = []
    remove = await client.subscribe(got.append)
    msg = {
        "room_id": "!r:x",
        "event_id": "$1",
        "sender": "@a:x",
        "text": "hi",
        "timestamp": 5,
    }
    reaction = {
        "room_id": "!r:x",
        "event_id": "$2",
        "sender": "@a:x",
        "relates_to": "$1",
        "key": "👍",
    }
    await server.event("message", msg)
    await server.event("not_known_yet", {})
    await server.event("reaction", reaction)
    # a command answer comes after the events on the same connection
    server.handlers["account.status"] = lambda _: {"logged_in": False}
    await client.account_status()
    assert got == [MessageEvent.from_dict(msg), ReactionEvent.from_dict(reaction)]
    remove()
    await server.event("message", msg)
    await client.account_status()
    assert len(got) == 2


async def test_pending_command_fails_on_close(
    server: FakeServer, client: MatrixHaClient
) -> None:
    server.handlers["account.logout"] = lambda _: None
    pending = asyncio.create_task(client.logout())
    while not server.received:
        await asyncio.sleep(0.01)
    await server.sockets[0].close()
    with pytest.raises(ConnectionClosed):
        await pending
    await client.wait_closed()
    with pytest.raises(ConnectionClosed):
        await client.account_status()


async def test_media(server: FakeServer, client: MatrixHaClient) -> None:
    server.handlers["media.send"] = lambda _: {"event_id": "$m"}
    server.handlers["media.download"] = lambda _: {
        "name": "a.txt",
        "mimetype": None,
        "data": "aGVsbG8=",
    }
    event_id = await client.send_media("!r:x", "v.ogg", b"hello", voice=True)
    assert event_id == "$m"
    assert server.received[-1]["args"] == {
        "room_id": "!r:x",
        "name": "v.ogg",
        "data": "aGVsbG8=",
        "voice": True,
    }
    assert await client.download_media("!r:x", "$m") == MediaFile(
        "a.txt", None, b"hello"
    )


async def test_media_event(server: FakeServer, client: MatrixHaClient) -> None:
    server.handlers["subscribe"] = lambda _: {}
    server.handlers["account.status"] = lambda _: {"logged_in": False}
    got: list[object] = []
    await client.subscribe(got.append)
    data = {
        "room_id": "!r:x",
        "event_id": "$1",
        "sender": "@a:x",
        "kind": "audio",
        "voice": True,
        "name": "v.ogg",
        "mimetype": "audio/ogg",
        "size": None,
        "duration_ms": 900,
        "timestamp": 1,
    }
    await server.event("media", data)
    await client.account_status()
    assert got == [MediaEvent.from_dict(data)]
