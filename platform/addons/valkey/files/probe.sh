#!/bin/sh
# probe.sh <port> [cluster]: ready when the server answers and, with `cluster`, has a
# primary for every slot.
REDISCLI_AUTH="$(cat /etc/valkey/acl/platform)"
export REDISCLI_AUTH
cli() {
  valkey-cli -h 127.0.0.1 -p "$PORT" --tls --cacert /etc/valkey/tls/ca.crt \
    --user platform --no-auth-warning "$@"
}
PORT="$1"
if [ "${2:-}" = cluster ]; then
  cli cluster info | grep -q '^cluster_state:ok'
else
  [ "$(cli ping)" = PONG ]
fi
