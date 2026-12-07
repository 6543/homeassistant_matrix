# Home Assistant Matrix

First-class [Matrix](https://matrix.org) support for Home Assistant: log in from
the UI, cross-signing, recovery key, encrypted rooms, commands and voice messages
in both directions.

Status: early work, not usable yet. See [TODO.md](TODO.md).

## Layout

| Path | What |
|---|---|
| `server/` | Matrix server (Rust, uses `matrix-bot`). Holds the Matrix session and the encryption keys. |
| `client/` | Python client library (`matrix-ha-client`) that talks to the server. |
| `custom_components/matrix/` | Home Assistant integration. Thin wrapper around the client library. |
| `app/` | Home Assistant app (formerly add-on) that runs the server. |
| `docs/` | Architecture and the server protocol. |

The integration uses the domain `matrix`, so it replaces the built-in Matrix
integration while installed.

## License

MIT, see [LICENSE](LICENSE).
