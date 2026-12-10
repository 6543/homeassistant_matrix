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

## Container

For Home Assistant installs without the Supervisor (Container, Core):

```sh
docker run -d --name matrix-ha-server -p 8765:8765 \
  -e MATRIX_HA_TOKEN=change-me -v matrix-ha-data:/data \
  code.obermui.de/6543/matrix-ha-server
```

The image is for amd64. On other machines, build it yourself:
`docker build -t matrix-ha-server server`.

Then add the Matrix integration in Home Assistant with the URL
`ws://<host>:8765/ws` and the token. Keep port 8765 off the internet.

On NixOS, `nix build .#server` gives the binary.

## Tests

`cargo test` runs the unit tests. The tests against a homeserver need the dev
shell (`nix develop`):

```sh
dev/synapse.sh reset   # the encryption test needs users without an identity
dev/synapse.sh start
for u in ha ha2 ha3 ha4 human human2; do dev/synapse.sh user $u secret1; done
cargo test -- --ignored
```
