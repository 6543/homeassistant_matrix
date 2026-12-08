# Architecture

```
Home Assistant                         server (Rust)              Matrix
custom_components/matrix  --ws-->  matrix-ha-server  --HTTPS-->  homeserver
   uses matrix-ha-client           uses matrix-bot
```

The same shape as the Z-Wave JS and Matter integrations: Home Assistant only
runs a thin Python client. The server runs as a Home Assistant app, or as a
container next to Home Assistant on other install types.

On Home Assistant OS the app makes a token on its first start and announces
the server through the Supervisor discovery (service `matrix`). The
integration then offers to set up that server, so the user never types the URL
or the token.

## Why a separate server

- The Matrix session, device keys, cross-signing keys and key backup stay in
  the server's data folder. Home Assistant never stores them.
- The server can use Rust and the `matrix-sdk` crypto (cross-signing, recovery,
  key backup), which no Python Matrix library offers in full.
- Home Assistant core rules apply only to the Python client library.

## Migration path

The server and its data folder do not change when the integration moves.
A later integration (a new version here, or one in core) connects to the same
server, so no encryption data moves. Only the config entry (server URL) and the
entities move.

If the server data folder is lost, the account logs in as a new device and
restores the encryption with the recovery key and the key backup on the
homeserver.

The server protocol has a `schema_version`, so old and new clients can tell
what the server supports.
