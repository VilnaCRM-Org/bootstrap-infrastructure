#!/bin/sh
# Starts one of the three Sentinels of the cache (docs/valkey.md).
# shellcheck source=common.sh
. /etc/valkey/config/common.sh

primary=""
for i in 0 1 2; do
  [ "$i" = "$number" ] && continue
  found="$(ask "valkey-sentinel-$i" 26379 sentinel get-master-addr-by-name valkey | head -n 1)"
  case "$found" in
    valkey-[0-9].*) primary="$found" ;;
  esac
done
for i in 0 1; do
  [ -z "$primary" ] || break
  [ "$(ask "valkey-$i" 6379 role | head -n 1)" = master ] && primary="$(address "valkey-$i")"
done
[ -n "$primary" ] || primary="$(address valkey-0)"

{
  write_tls 26379
  echo "protected-mode no"
  echo "dir /tmp"
  write_users /etc/valkey/config/sentinel.users
  echo "sentinel resolve-hostnames yes"
  echo "sentinel announce-hostnames yes"
  echo "sentinel announce-ip $(address "$POD_NAME")"
  echo "sentinel announce-port 26379"
  echo "sentinel sentinel-user platform"
  echo "sentinel sentinel-pass $REDISCLI_AUTH"
  echo "sentinel monitor valkey $primary 6379 2"
  echo "sentinel auth-user valkey platform"
  echo "sentinel auth-pass valkey $REDISCLI_AUTH"
  echo "sentinel down-after-milliseconds valkey 5000"
  echo "sentinel failover-timeout valkey 30000"
  echo "sentinel parallel-syncs valkey 1"
} > "$run/sentinel.conf"
unset REDISCLI_AUTH
exec valkey-sentinel "$run/sentinel.conf"
