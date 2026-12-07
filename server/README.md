# matrix-ha-server

Holds the Matrix session for the Home Assistant Matrix integration and speaks
the protocol in [../docs/protocol.md](../docs/protocol.md).

## Config

| Variable | Default | What |
|---|---|---|
| `MATRIX_HA_TOKEN` | | Token the integration must send. Required, or use `MATRIX_HA_TOKEN_FILE`. |
| `MATRIX_HA_TOKEN_FILE` | | File with the token. |
| `MATRIX_HA_LISTEN` | `0.0.0.0:8765` | Address and port to listen on. |
| `MATRIX_HA_DATA_DIR` | `/data` | Data folder: Matrix session, encryption store, recovery key. |
| `RUST_LOG` | `info` | Log level. |

## Tests

`cargo test` runs the unit tests. The tests against a homeserver need the dev
shell (`nix develop`):

```sh
dev/synapse.sh reset   # the encryption test needs users without an identity
dev/synapse.sh start
dev/synapse.sh user ha secret1
dev/synapse.sh user ha2 secret1
cargo test -- --ignored
```
