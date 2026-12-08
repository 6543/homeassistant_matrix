#!/usr/bin/with-contenv sh
set -eu

# a token only Home Assistant gets, through the discovery below
token_file=/data/token
if [ ! -s "$token_file" ]; then
    (umask 077 && head -c 32 /dev/urandom | base64 | tr -d '/+=\n' > "$token_file")
fi

supervisor() {
    curl -sSf -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" "$@"
}

# https://developers.home-assistant.io/docs/api/supervisor/endpoints
announce() {
    host=$(supervisor http://supervisor/addons/self/info | jq -er .data.hostname) || return 1
    jq -n --arg host "$host" --rawfile token "$token_file" \
        '{service: "matrix", config: {host: $host, port: 8765, token: $token}}' |
        supervisor -X POST -H "Content-Type: application/json" -d @- \
            http://supervisor/discovery > /dev/null
}
announce || echo "Could not announce the server to Home Assistant" >&2

export MATRIX_HA_TOKEN_FILE="$token_file" MATRIX_HA_DATA_DIR=/data
exec /usr/bin/matrix-ha-server
