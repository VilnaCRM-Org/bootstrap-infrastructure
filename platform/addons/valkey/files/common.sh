# Shared by the scripts of both stores and of Sentinel. Sourced by sh.
set -eu
umask 077
# shellcheck disable=SC2034 # used by the scripts
run=/run/valkey
# shellcheck disable=SC2034
number="${POD_NAME##*-}"

# address <pod>: the Service of one pod. Its address never changes, unlike that of a pod.
address() { echo "$1.$DOMAIN"; }

# ask <pod> <port> <command>...: one command as the user platform, or nothing.
ask() {
  pod="$1" port="$2"
  shift 2
  timeout 3 valkey-cli -h "$(address "$pod")" -p "$port" --tls \
    --cacert /etc/valkey/tls/ca.crt --user platform --no-auth-warning "$@" 2>/dev/null || true
}

# The ACL: the rules are in git, the hashes come from the Secret. The user default is off.
write_users() {
  hash="$(printf %s "$REDISCLI_AUTH" | sha256sum | cut -d ' ' -f 1)"
  echo "user default reset"
  echo "user platform on #$hash ~* &* +@all"
  while read -r name rules; do
    [ -n "$name" ] || continue
    hash="$(cat "/etc/valkey/acl/$name")"
    case "$hash" in
      *[!0-9a-f]*) hash="" ;;
    esac
    if [ "${#hash}" -ne 64 ]; then
      echo "the key $name of the Secret must be a SHA-256 in lowercase hex" >&2
      return 1
    fi
    echo "user $name on #$hash $rules"
  done < "$1"
}

write_tls() {
  echo "port 0"
  echo "tls-port $1"
  echo "tls-cert-file /etc/valkey/tls/tls.crt"
  echo "tls-key-file /etc/valkey/tls/tls.key"
  echo "tls-ca-cert-file /etc/valkey/tls/ca.crt"
  echo "tls-auth-clients no"
  echo "tls-replication yes"
  echo "tls-protocols \"TLSv1.2 TLSv1.3\""
}

REDISCLI_AUTH="$(cat /etc/valkey/acl/platform)"
case "$REDISCLI_AUTH" in
  *[!A-Za-z0-9]*) REDISCLI_AUTH="" ;;
esac
if [ "${#REDISCLI_AUTH}" -lt 24 ]; then
  echo "the key platform of the Secret must be at least 24 letters and digits" >&2
  exit 1
fi
export REDISCLI_AUTH
# For probe.sh: the server knows the password of its start until it restarts, but the file
# of the Secret changes under it.
printf %s "$REDISCLI_AUTH" > "$run/password"
