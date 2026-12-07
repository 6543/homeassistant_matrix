"""Errors of the client."""

from typing import Any


class MatrixHaError(Exception):
    """Base error."""


class CannotConnect(MatrixHaError):
    """The server cannot be reached."""


class InvalidToken(MatrixHaError):
    """The server refused the client token."""


class IncompatibleServer(MatrixHaError):
    """The server does not speak a protocol version this client knows."""


class ConnectionClosed(MatrixHaError):
    """The connection closed before the answer came."""


class CommandError(MatrixHaError):
    """The server answered a command with an error."""

    def __init__(
        self, code: str, message: str, data: dict[str, Any] | None = None
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.data = data or {}


class NotLoggedIn(CommandError):
    """The command needs a logged-in account."""


class InvalidAuth(CommandError):
    """The homeserver refused the user or password."""


class HomeserverUnreachable(CommandError):
    """The server cannot reach the homeserver."""


class PasswordRequired(CommandError):
    """The homeserver wants the account password for this change."""


class ApprovalRequired(CommandError):
    """The homeserver wants approval in a browser, see `url`."""

    @property
    def url(self) -> str:
        return str(self.data.get("url", ""))


class InvalidRecoveryKey(CommandError):
    """The recovery key does not unlock the encryption."""


_BY_CODE: dict[str, type[CommandError]] = {
    "not_logged_in": NotLoggedIn,
    "invalid_auth": InvalidAuth,
    "cannot_connect": HomeserverUnreachable,
    "password_required": PasswordRequired,
    "approval_required": ApprovalRequired,
    "invalid_recovery_key": InvalidRecoveryKey,
}


def command_error(msg: dict[str, Any]) -> CommandError:
    """The exception for an error message of the server."""
    code = str(msg.get("code", "internal"))
    cls = _BY_CODE.get(code, CommandError)
    return cls(code, str(msg.get("message", "")), msg.get("data"))
