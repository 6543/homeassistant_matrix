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
