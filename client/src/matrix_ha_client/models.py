"""Results and events, see docs/protocol.md."""

from dataclasses import dataclass, field
from typing import Any, Self


@dataclass(frozen=True)
class ServerInfo:
    server_version: str
    schema_version: int
    min_schema_version: int


@dataclass(frozen=True)
class AccountStatus:
    logged_in: bool
    homeserver: str | None = None
    user_id: str | None = None
    device_id: str | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        return cls(
            d["logged_in"], d.get("homeserver"), d.get("user_id"), d.get("device_id")
        )


@dataclass(frozen=True)
class EncryptionStatus:
    identity: str
    device_verified: bool
    backup: str
    recovery_key_saved: bool

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        return cls(
            d["identity"], d["device_verified"], d["backup"], d["recovery_key_saved"]
        )


@dataclass(frozen=True)
class SetupResult:
    outcome: str
    # only after a new identity was made: show it to the user once
    recovery_key: str | None = None


@dataclass(frozen=True)
class Room:
    room_id: str
    name: str
    encrypted: bool
    direct: bool

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        return cls(d["room_id"], d["name"], d["encrypted"], d["direct"])


@dataclass(frozen=True)
class InviteSettings:
    allow_users: list[str] = field(default_factory=list)
    allow_servers: list[str] = field(default_factory=list)
    # keep other invites open, see `MatrixHaClient.invites`
    ask: bool = False


@dataclass(frozen=True)
class Settings:
    invite: InviteSettings = field(default_factory=InviteSettings)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        invite = d.get("invite", {})
        return cls(
            InviteSettings(
                list(invite.get("allow_users", [])),
                list(invite.get("allow_servers", [])),
                bool(invite.get("ask", False)),
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "invite": {
                "allow_users": self.invite.allow_users,
                "allow_servers": self.invite.allow_servers,
                "ask": self.invite.ask,
            }
        }


@dataclass(frozen=True)
class PendingInvite:
    room_id: str
    inviter: str | None
    direct: bool
    name: str | None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        return cls(d["room_id"], d.get("inviter"), d["direct"], d.get("name"))


@dataclass(frozen=True)
class InviteEvent:
    room_id: str
    inviter: str | None
    direct: bool
    # pending, joined, rejected, too_large or join_failed
    outcome: str

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        return cls(d["room_id"], d.get("inviter"), d["direct"], d["outcome"])


@dataclass(frozen=True)
class MessageEvent:
    room_id: str
    event_id: str
    sender: str
    text: str
    timestamp: int

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        return cls(d["room_id"], d["event_id"], d["sender"], d["text"], d["timestamp"])


@dataclass(frozen=True)
class ReactionEvent:
    room_id: str
    event_id: str
    sender: str
    relates_to: str
    key: str

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        return cls(d["room_id"], d["event_id"], d["sender"], d["relates_to"], d["key"])


@dataclass(frozen=True)
class MediaEvent:
    room_id: str
    event_id: str
    sender: str
    kind: str
    voice: bool
    name: str
    mimetype: str | None
    size: int | None
    duration_ms: int | None
    timestamp: int

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Self:
        return cls(
            d["room_id"],
            d["event_id"],
            d["sender"],
            d["kind"],
            d["voice"],
            d["name"],
            d.get("mimetype"),
            d.get("size"),
            d.get("duration_ms"),
            d["timestamp"],
        )


@dataclass(frozen=True)
class MediaFile:
    name: str
    mimetype: str | None
    data: bytes


type Event = MessageEvent | ReactionEvent | MediaEvent | InviteEvent

EVENTS: dict[
    str,
    type[MessageEvent] | type[ReactionEvent] | type[MediaEvent] | type[InviteEvent],
] = {
    "message": MessageEvent,
    "reaction": ReactionEvent,
    "media": MediaEvent,
    "invite": InviteEvent,
}
