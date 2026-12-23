#!/bin/sh
# Starts one pod of the cache, as primary or as replica (docs/valkey.md).
# shellcheck source=common.sh
. /etc/valkey/config/common.sh

self="$(address "$POD_NAME")"

sentinel_primary() {
  for i in 0 1 2; do
    found="$(ask "valkey-sentinel-$i" 26379 sentinel get-master-addr-by-name valkey | head -n 1)"
    case "$found" in
      valkey-[0-9].*) echo "$found" && return ;;
    esac
  done
}

# Who is primary now: what Sentinel says, else a peer that says so itself, else pod 0.
find_primary() {
  primary="$(sentinel_primary)"
  # This pod starts empty. While Sentinel still names it, the replica has the data, so
  # wait until Sentinel has promoted the replica. Without a replica nothing changes.
  tries=0
  while [ "$primary" = "$self" ] && [ "$tries" -lt 15 ]; do
    tries=$((tries + 1))
    sleep 2
    primary="$(sentinel_primary)"
  done
  [ -n "$primary" ] && echo "$primary" && return
  peer="valkey-$((1 - number))"
  if [ "$(ask "$peer" 6379 role | head -n 1)" = master ]; then
    address "$peer"
  else
    address valkey-0
  fi
}

write_users /etc/valkey/config/cache.users > "$run/users.acl"
{
  write_tls 6379
  cat /etc/valkey/config/store.conf
  echo "save \"\""
  echo "appendonly no"
  if [ "$REPLICAS" -gt 1 ]; then
    echo "replica-announce-ip $self"
    primary="$(find_primary)"
    [ "$primary" = "$self" ] || echo "replicaof $primary 6379"
  fi
  echo "primaryuser platform"
  echo "primaryauth $REDISCLI_AUTH"
} > "$run/valkey.conf"
unset REDISCLI_AUTH
exec valkey-server "$run/valkey.conf"
