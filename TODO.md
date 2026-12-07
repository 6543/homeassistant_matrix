# TODO

One step = one commit and push. Numbers stay the same, also when a step is done.

## Steps

0. [x] Scaffold.
1. [x] Protocol: `docs/protocol.md` with the WebSocket message format, the
   handshake with `schema_version`, and the commands and events of version 1.
2. [x] Server: WebSocket skeleton (handshake, unknown command error), config
   (listen address, data folder, client token), tests.
3. [x] Server: account (password login, session restore, logout, status) with
   `matrix-bot`.
4. [x] Server: encryption (status, set up identity and return a new recovery key
   once, restore with recovery key, reset with password).
5. [ ] Server: rooms list, send text, events for messages and reactions.
6. [ ] Client: `matrix-ha-client` (connect, handshake, commands, events), tests
   against a fake server.
7. [ ] Integration: config flow (server URL, login, encryption: show new recovery
   key or enter existing one), reauth.
8. [ ] Integration: options flow (reset encryption, status), repairs for an
   unverified device or a missing key backup.
9. [ ] Integration: rooms as subentries, notify entity, event entity, actions
   `send_message` and `react`.
10. [ ] Integration: import of the old YAML `matrix:` config.
11. [ ] Server and integration: images, files and voice messages.
12. [ ] Integration: `assist_satellite` for a direct chat (voice message in,
    Assist, voice message out).
13. [ ] App: Dockerfile, `config.yaml`, discovery (`async_step_hassio`), container
    image for other install types.
14. [ ] CI.
15. [ ] GitHub mirror and `hacs.json` for the Marketplace.
16. [x] `flake.nix`: build, checks and dev shell.

## Open decisions

- Package names: `matrix-ha-server` (Rust) and `matrix-ha-client` (Python) are
  working names.
- CI host for step 14.
