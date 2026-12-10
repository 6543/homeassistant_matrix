# Server protocol

Version 2. The integration (client) talks to `matrix-ha-server` over one
WebSocket.

## Connection

- URL: `ws://<host>:<port>/ws`
- The client sends `Authorization: Bearer <token>` with the upgrade request.
  The server answers `401` without a valid token. The token is set in the
  server config.
- Each WebSocket text frame holds one JSON object.

Right after the connection opens, the server sends:

```json
{"type": "server_info", "server_version": "0.1.0", "schema_version": 2, "min_schema_version": 1}
```

`schema_version` is the newest protocol version the server speaks,
`min_schema_version` the oldest. A client that needs a version outside this
range closes the connection.

Version 2 added `invite.ask`, the `invites.*` commands and the `invite` event.

## Messages

Client to server, a command:

```json
{"id": 1, "command": "account.status", "args": {}}
```

- `id`: a number the client picks, unique on this connection.
- `args`: may be left out when the command has none.

Server to client, the answer to a command, success:

```json
{"type": "result", "id": 1, "result": {}}
```

or failure:

```json
{"type": "error", "id": 1, "code": "not_logged_in", "message": "log in first"}
```

The server answers commands in any order. `message` is for logs only; clients
act on `code`.

Server to client, an event (only after `subscribe`):

```json
{"type": "event", "event": "message", "data": {}}
```

## Error codes

| Code | Meaning |
|---|---|
| `invalid_message` | Not JSON, or not a command object. Sent with `id: null` when the id is unknown. |
| `unknown_command` | No such command. |
| `invalid_args` | Missing or wrong arguments. |
| `not_logged_in` | The command needs a logged-in account. |
| `already_logged_in` | `account.login` while logged in. |
| `invalid_auth` | The homeserver refused the user or password. |
| `cannot_connect` | The homeserver cannot be reached. |
| `password_required` | The homeserver wants the account password for this change. |
| `approval_required` | The homeserver wants approval in a browser. `data.url` is the page. |
| `invalid_recovery_key` | The recovery key does not unlock the encryption. |
| `internal` | Anything else. |

An error can carry extra fields in `data`:

```json
{"type": "error", "id": 7, "code": "approval_required", "message": "...", "data": {"url": "https://..."}}
```

## Commands

### `account.status`

Result:

```json
{"logged_in": true, "homeserver": "https://matrix.example.org", "user_id": "@ha:example.org", "device_id": "ABCDEF"}
```

When not logged in, only `{"logged_in": false}`.

### `account.login`

Args: `homeserver` (URL starting with `https://` or `http://`), `user` (full
user ID like `@ha:example.org`), `password`.

Result: `{"user_id": "...", "device_id": "..."}`

Logs in as a new device. The server keeps the session in its data folder and
restores it on restart.

Errors: `already_logged_in`, `invalid_args` (bad URL or user ID),
`invalid_auth`, `cannot_connect`.

### `account.logout`

Logs out and removes the session and the encryption store of this device.
Result: `{}`

Errors: `not_logged_in`, `cannot_connect` (nothing was removed).

### `encryption.status`

Result:

```json
{"identity": "ready", "device_verified": true, "backup": "enabled", "recovery_key_saved": true}
```

- `identity`: `ready` (this device has the cross-signing keys),
  `unverified` (the account has an identity this device cannot unlock),
  `missing` (the account has no identity yet).
- `device_verified`: this device is signed by the account's identity.
- `backup`: state of the key backup on the homeserver, `enabled` or `disabled`.
- `recovery_key_saved`: the server has a recovery key in its data folder.

### `encryption.setup`

Makes the encryption usable after a login. Never replaces an existing
identity.

Args: `recovery_key` (optional), `password` (optional, needed when the
homeserver asks for it while creating a new identity).

Result:

```json
{"outcome": "created", "recovery_key": "EsTj 3yST ..."}
```

`outcome`:

- `ready`: nothing to do.
- `recovered`: restored with the recovery key.
- `created`: the account had no identity; a new one was made.
  `recovery_key` is in the result, and only here: show it to the user once.
- `unverified`: the account has an identity, and no recovery key was given or
  it did not work. Nothing changed. Ask for the recovery key, or reset.

Errors: `not_logged_in`, `password_required`, `approval_required`,
`invalid_auth` (wrong password), `invalid_recovery_key` (a key was given and
does not work).

### `encryption.reset`

Replaces the encryption identity: new cross-signing keys, new key backup, new
recovery key. Other users see that the identity changed. Messages in the old
key backup can no longer be read.

Args: `password` (optional, needed when the homeserver asks for it).

Result: `{"recovery_key": "..."}`. Shown once, like in `encryption.setup`.

Errors: `not_logged_in`, `password_required`, `approval_required`,
`invalid_auth` (wrong password).

### `settings.get`

Result: the current settings.

```json
{"invite": {"allow_users": ["@alice:example.org"], "allow_servers": ["example.org"], "ask": false}}
```

### `settings.set`

Args: the whole settings object, as in `settings.get`. The server saves it and
applies it to the running session. Result: the saved settings.

- `invite.allow_users`, `invite.allow_servers`: invites from these users or
  servers are accepted. Both empty: nobody may invite the account.
- `invite.ask`: `false` rejects all other invites. `true` keeps them open:
  they come as `invite` events with `outcome: "pending"` and wait for
  `invites.accept` or `invites.reject`.

Errors: `invalid_args` (an entry is not a user ID or server name).

### `invites.list`

Result: the open invites.

```json
{"invites": [{"room_id": "!abc:example.org", "inviter": "@alice:example.org", "direct": true, "name": null}]}
```

`inviter` and `name` can be `null`.

### `invites.accept`

Args: `room_id`. Result: `{}` at once. The account joins in the background
(it tries again for up to an hour when the join fails); the outcome comes as
an `invite` event.

Errors: `invalid_args` (no open invite to this room).

### `invites.reject`

Args: `room_id`. Result: `{}`

Errors: `invalid_args` (no open invite to this room).

### `rooms.list`

Result:

```json
{"rooms": [{"room_id": "!abc:example.org", "name": "Home", "encrypted": true, "direct": false}]}
```

Joined rooms only.

### `rooms.create_dm`

Opens an encrypted direct chat with a user and invites them.

Args: `user_id`. Result: `{"room_id": "!..."}`

### `message.send`

Args: `room_id`, `text` (plain text).

Result: `{"event_id": "$..."}`

Errors: `invalid_args` (the account is not in the room).

### `message.react`

Args: `room_id`, `event_id`, `key` (the reaction, for example an emoji).

Result: `{"event_id": "$..."}`

Errors: `invalid_args` (the account is not in the room).

### `media.send`

Sends a file. Images, audio and video are sent as such, from the MIME type.

Args: `room_id`, `name` (file name), `data` (the file, base64), `mimetype`
(optional, guessed from `name`), `caption` (optional), `voice` (optional,
`true` sends audio as a voice message), `duration_ms` (optional, for voice).

Result: `{"event_id": "$..."}`

A message may be up to 64 MiB, so files up to about 45 MB fit.

### `media.download`

Args: `room_id`, `event_id` (a `media` event).

Result: `{"name": "photo.jpg", "mimetype": "image/jpeg", "data": "<base64>"}`

Errors: `invalid_args` (not in the room, unknown event, not a media message).

### `subscribe`

Starts the events on this connection. A second `subscribe` changes nothing.
Result: `{}`

## Events

### `message`

```json
{"room_id": "!abc:example.org", "event_id": "$...", "sender": "@alice:example.org", "text": "hello", "timestamp": 1765100000000}
```

`timestamp` is the server time of the event in milliseconds. Messages from the
server's own account are not sent.

### `media`

```json
{"room_id": "!abc:example.org", "event_id": "$...", "sender": "@alice:example.org", "kind": "audio", "voice": true, "name": "voice.ogg", "mimetype": "audio/ogg", "size": 12345, "duration_ms": 4000, "timestamp": 1765100000000}
```

`kind` is `image`, `audio`, `video` or `file`. `voice` marks a voice message.
`mimetype`, `size` and `duration_ms` can be `null`. Get the file with
`media.download`.

### `invite`

```json
{"room_id": "!abc:example.org", "inviter": "@alice:example.org", "direct": true, "outcome": "pending"}
```

`outcome`:

- `pending`: kept open (`invite.ask`). Sent again after each server restart
  while the invite is open.
- `joined`: accepted, by the allow lists or by `invites.accept`.
- `rejected`: not allowed and `invite.ask` is off.
- `too_large`: joined, but the room is too large, so the account left again.
- `join_failed`: the join failed for an hour. The invite is open again.

### `reaction`

```json
{"room_id": "!abc:example.org", "event_id": "$...", "sender": "@alice:example.org", "relates_to": "$...", "key": "👍"}
```

## Secrets

- The server keeps the Matrix session and the recovery key in its data folder.
  Home Assistant never stores them.
- A recovery key leaves the server only in the result of the command that
  created it.
- Backups of the server data folder hold these secrets. Keep them encrypted.
