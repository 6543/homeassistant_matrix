"""Constants for the Matrix integration."""

DOMAIN = "matrix"

CONF_HOMESERVER = "homeserver"
CONF_ROOMS = "rooms"
CONF_COMMANDS = "commands"
CONF_DEFAULT_ROOM = "default_room"
CONF_RECOVERY_KEY = "recovery_key"
CONF_SAVED = "saved"
CONF_ALLOW_USERS = "allow_users"
CONF_ALLOW_SERVERS = "allow_servers"
CONF_ASK = "ask"
CONF_ROOM_ID = "room_id"
CONF_USER_ID = "user_id"
CONF_ASSIST = "assist"

SUBENTRY_ROOM = "room"


def signal_room_event(entry_id: str, room_id: str) -> str:
    """Dispatcher signal for the events of one room."""
    return f"{DOMAIN}_{entry_id}_{room_id}"


def signal_invite(entry_id: str) -> str:
    """Dispatcher signal for the invites of the account."""
    return f"{DOMAIN}_{entry_id}_invite"
