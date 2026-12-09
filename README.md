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

## Install

1. Run the server:
   - Home Assistant OS: add this repository to the app store
     (`https://code.obermui.de/6543/homeassistant_matrix`) and install the
     Matrix app. Home Assistant then finds the server on its own.
   - Other installs: run the container, see
     [server/README.md](server/README.md#container).
2. Install the integration: in the Marketplace, add
   `https://github.com/6543/homeassistant_matrix` as a custom repository
   (type Integration) and install Matrix. Or copy `custom_components/matrix`
   into the `custom_components` folder of your Home Assistant config. Restart
   Home Assistant.
3. Add the Matrix integration under Settings > Devices & services.

## Development

`nix develop` gives the tools (Rust, Python 3.14, uv, Synapse). `nix flake check`
builds the server and runs its checks, the client tests and ruff.

The integration tests run with uv, inside `nix develop` (it gives ffmpeg and
the C++ runtime that some Home Assistant dependencies need):

```sh
uv sync
uv run pytest
```

See [server/README.md](server/README.md) for the tests against a homeserver.

## License

MIT, see [LICENSE](LICENSE).
