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
5. [x] Server: rooms list, send text, events for messages and reactions,
   invite allow list (`settings.get`, `settings.set`).
6. [x] Client: `matrix-ha-client` (connect, handshake, commands, events), tests
   against a fake server.
7. [x] Integration: config flow (server URL, login, encryption: show new recovery
   key or enter existing one), reauth.
8. [x] Integration: options flow (reset encryption, status), repairs for an
   unverified device or a missing key backup. Invite allow list in the
   options, pushed to the server on setup.
9. [x] Integration: rooms as subentries (a joined room, or a new direct chat
   with a user), notify entity (send with `notify.send_message`), event
   entity (messages, reactions), action `react`.
10. [x] Integration: import of the old YAML `matrix:` config (asks for the
    server, logs in with the YAML login, takes over the joined rooms), repair
    issue, legacy `notify` platform keeps working.
11. [x] Server and integration: images, files and voice messages (`media`
    event, `matrix.send_file` on the notify entity, `matrix.download_file` on
    the event entity).
12. [x] Integration: `assist_satellite` for rooms that opt in: voice message
    in, Assist pipeline, voice message out; text goes to the conversation
    agent and gets a text answer; announce sends text.
13. [x] App: Dockerfile, `config.yaml`, discovery (`async_step_hassio`), container
    image for other install types. The app compiles the server on install
    until a prebuilt image is published (needs a registry, see step 14).
14. [x] CI on Woodpecker: server (fmt, clippy, tests) and Python (ruff, mypy,
    client and integration tests). Release builds (app images, client
    package) need a registry and secrets first.
15. [x] GitHub mirror and `hacs.json` for the Marketplace. Custom repository
    only: the Marketplace default list does not take integrations that
    replace a core integration.
16. [x] `flake.nix`: build, checks and dev shell.
17. [ ] Invite mode in the integration options: either the allow list (users
    and/or homeservers) or `ask`. With `ask` the options list new invites to
    accept or decline. A new invite is an event automations can subscribe
    to; accept and decline are actions. Needs a matrix-bot change: keep
    invites instead of rejecting them.

## Open decisions

- Package names: `matrix-ha-server` (Rust) and `matrix-ha-client` (Python) are
  working names.
- Container registry for prebuilt app images, and where releases build.
- Step 17: how to change matrix-bot (patch for you, or push access).
- `matrix-ha-client` goes to the Gitea package registry on code.obermui.de for
  first real tests; PyPI later.

## Open findings

- The app is not tested on a real Home Assistant OS yet. Tested: `run.sh`
  against a fake Supervisor, the Supervisor and core code that handle a
  discovery with a custom service name, and the integration flow.

- Seen once in a manual test: after `settings.set` reconnected the session, the
  old session was still in use 10 s later (warning "the old Matrix session is
  still in use"). Not reproduced in the tests. If matrix-bot could change the
  invite rules of a running session, `settings.set` would not need to reconnect.
