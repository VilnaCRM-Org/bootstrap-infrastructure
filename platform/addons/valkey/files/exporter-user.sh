#!/bin/sh
# exporter-user.sh <pod>...: gives the user of the metrics to each running server, without a
# restart (docs/valkey.md, "Metrics"). The start of a server knows only the users of the
# ConfigMap `valkey`, so a restarted pod gets this one at the next run. It writes no other
# user, and with a bad password it stops before the first connection.
set -eu
readonly secrets="${SECRETS:-/run/secrets/valkey}"
# INFO tells counters and sizes, no name of a key and no value. Both rights are read-only.
readonly rights="+info +cluster|info"

# password <name>: the file, when it has at least 24 letters and digits.
password() {
  value="$(cat "$secrets/$1/password")"
  case "$value" in
    *[!A-Za-z0-9]*) value="" ;;
  esac
  if [ "${#value}" -lt 24 ] || [ "${#value}" -gt 128 ]; then
    echo "the password of $1 must be 24 to 128 letters and digits; nothing was changed" >&2
    return 1
  fi
  printf %s "$value"
}

ask() {
  pod="$1"
  shift
  timeout 5 valkey-cli -e -h "$pod.$DOMAIN" -p 6379 --tls --cacert "$secrets/ca/ca.crt" \
    --user platform --no-auth-warning "$@"
}

# users_of <pod>: its list of users. The network rules of a new pod come some seconds late,
# and until then every connection is refused, so it asks up to 6 times.
users_of() {
  for try in 1 2 3 4 5 6; do
    [ "$try" = 1 ] || sleep 3
    if ask "$1" acl list 2>/dev/null; then
      return 0
    fi
  done
  return 1
}

own="$(password exporter)"
REDISCLI_AUTH="$(password platform)"
export REDISCLI_AUTH
if [ "$own" = "$REDISCLI_AUTH" ]; then
  echo "the user of the metrics needs a password of its own; nothing was changed" >&2
  exit 1
fi
hash="$(printf %s "$own" | sha256sum | cut -d ' ' -f 1)"
unset own
# As the server lists it.
wanted="user exporter on #$hash resetchannels -@all $rights"

failed=0
for name in "$@"; do
  if ! users="$(users_of "$name")"; then
    echo "$name does not answer or refuses the login" >&2
    failed=1
  elif printf '%s\n' "$users" | grep -qxF "$wanted"; then
    echo "$name: no change"
  # `reset` takes away what the user had, also an old password.
  # shellcheck disable=SC2086 # each right is an argument
  elif [ "$(ask "$name" acl setuser exporter reset on "#$hash" $rights 2>&1)" = OK ]; then
    echo "$name: changed"
  else
    echo "$name refused the user of the metrics" >&2
    failed=1
  fi
done
exit "$failed"
