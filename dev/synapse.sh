#!/usr/bin/env bash
# Throwaway local Synapse for tests (needs the dev shell: nix develop).
#
#   dev/synapse.sh start            http://localhost:8008, server name "localhost"
#   dev/synapse.sh user NAME PASS   register a user
#   dev/synapse.sh stop
#   dev/synapse.sh reset            stop and delete all data
set -euo pipefail

dir="${SYNAPSE_DIR:-$(git rev-parse --show-toplevel)/.synapse}"
port="${SYNAPSE_PORT:-8008}"
url="http://localhost:$port"

init() {
  mkdir -p "$dir"
  [ -f "$dir/dev.yaml" ] && return
  synapse_homeserver --generate-config --server-name localhost \
    --config-path "$dir/homeserver.yaml" --data-directory "$dir" \
    --report-stats=no >/dev/null
  sed -i "s|filename: .*homeserver.log|filename: $dir/homeserver.log|" "$dir/localhost.log.config"
  # loaded after homeserver.yaml: plain HTTP, no rate limits, no federation
  cat >"$dir/dev.yaml" <<YAML
trusted_key_servers: []
listeners:
  - port: $port
    bind_addresses: ["127.0.0.1"]
    type: http
    resources:
      - names: [client]
rc_message: {per_second: 1000, burst_count: 1000}
rc_login:
  address: {per_second: 1000, burst_count: 1000}
  account: {per_second: 1000, burst_count: 1000}
  failed_attempts: {per_second: 1000, burst_count: 1000}
YAML
}

case "${1:-}" in
  start)
    init
    synapse_homeserver -c "$dir/homeserver.yaml" -c "$dir/dev.yaml" --daemonize
    for _ in $(seq 50); do curl -sf "$url/_matrix/client/versions" >/dev/null && exit 0; sleep 0.2; done
    echo "synapse did not start, see $dir/homeserver.log" >&2
    exit 1
    ;;
  user)
    register_new_matrix_user -c "$dir/homeserver.yaml" -u "$2" -p "$3" --no-admin "$url"
    ;;
  stop)
    [ -f "$dir/homeserver.pid" ] && kill "$(cat "$dir/homeserver.pid")" || true
    ;;
  reset)
    "$0" stop
    rm -rf "$dir"
    ;;
  *)
    sed -n '2,7p' "$0"
    exit 1
    ;;
esac
