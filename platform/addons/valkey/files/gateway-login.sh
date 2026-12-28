#!/bin/sh
# gateway-login.sh <pod>...: gives the running servers of the cache, and the Sentinels, the
# present login of one service, without a restart (docs/valkey.md, "The login of the gateway").
# Rules and hash are those that a server reads when it starts, so a restarted pod has the same
# user. It writes no other user, and with a bad Secret it stops before the first connection.
set -eu
# No pattern of a rule may become the name of a file.
set -f
readonly secrets="${SECRETS:-/run/secrets/valkey}"
readonly rules="${RULES:-/run/rules}"

# The mark is in the same SealedSecret as the login. Until Sealed Secrets has opened the newest
# one, this pod does not start or sees the mark of the one before.
tries=0
while [ -n "$SEALED" ] && [ "$(cat "$secrets/acl/_sealed")" != "$SEALED" ]; do
  tries=$((tries + 1))
  if [ "$tries" -gt 24 ]; then
    echo "the newest SealedSecret is not open yet; nothing was changed" >&2
    exit 1
  fi
  sleep 5
done

REDISCLI_AUTH="$(cat "$secrets/acl/platform")"
case "$REDISCLI_AUTH" in
  *[!A-Za-z0-9]*) REDISCLI_AUTH="" ;;
esac
if [ "${#REDISCLI_AUTH}" -lt 24 ]; then
  echo "the key platform of the Secret must be at least 24 letters and digits; nothing was changed" >&2
  exit 1
fi
export REDISCLI_AUTH
hash="$(cat "$secrets/acl/$LOGIN")"
case "$hash" in
  *[!0-9a-f]*) hash="" ;;
esac
if [ "${#hash}" -ne 64 ]; then
  echo "the key $LOGIN of the Secret must be a SHA-256 in lowercase hex; nothing was changed" >&2
  exit 1
fi

# rules_of <file>: what the user may do, as in the ConfigMap of the servers.
rules_of() {
  while read -r name rest; do
    if [ "$name" = "$LOGIN" ] && [ -n "$rest" ]; then
      echo "$rest"
      return 0
    fi
  done < "$rules/$1"
  echo "$1 has no rules for $LOGIN; nothing was changed" >&2
  return 1
}
cache="$(rules_of cache.users)"
sentinel="$(rules_of sentinel.users)"

# An error of the server can repeat the hash, so nothing that it says is printed.
ask() {
  timeout 5 valkey-cli -e -h "$pod.$DOMAIN" -p "$port" --tls --cacert "$secrets/ca/ca.crt" \
    --user platform --no-auth-warning "$@" 2>/dev/null
}

# The network rules of a new pod come some seconds late, and until then every connection is
# refused, so it asks up to 6 times.
user_of() {
  for try in 1 2 3 4 5 6; do
    [ "$try" = 1 ] || sleep 3
    if ask acl getuser "$LOGIN"; then
      return 0
    fi
  done
  return 1
}

# set_user <rules>: the server applies the whole list at once, so open connections stay.
# `reset` takes away what the user had, also the old password.
set_user() {
  # shellcheck disable=SC2086 # each rule is an argument
  ask acl setuser "$LOGIN" reset on "#$hash" $1
}

failed=0
for pod in "$@"; do
  case "$pod" in
    valkey-sentinel-*) port=26379 want="$sentinel" ;;
    *) port=6379 want="$cache" ;;
  esac
  if ! before="$(user_of)"; then
    echo "$pod does not answer or refuses the login" >&2
    failed=1
  elif [ "$(set_user "$want")" != OK ] || ! after="$(user_of)"; then
    echo "$pod refused the login of $LOGIN" >&2
    failed=1
  elif [ "$before" = "$after" ]; then
    echo "$pod: no change"
  else
    echo "$pod: changed"
  fi
done
exit "$failed"
