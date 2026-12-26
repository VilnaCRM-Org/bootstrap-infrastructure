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

# Who is primary now. This pod starts empty, so as a primary it would empty its peer too. It
# may be primary only when a Sentinel names it and the peer has no keys or is silent for 30
# seconds. No answer at all proves nothing: the network of a new pod can need some seconds.
find_primary() {
  peer="valkey-$((1 - number))"
  start="$(date +%s)"
  heard=0
  while elapsed="$(($(date +%s) - start))" && [ "$elapsed" -lt 90 ]; do
    primary="$(sentinel_primary)"
    if [ -n "$primary" ] && [ "$primary" != "$self" ]; then
      echo "$primary"
      return
    fi
    case "$(ask "$peer" 6379 role | head -n 1)" in
      master)
        address "$peer"
        return
        ;;
      slave)
        # With keys there, Sentinel promotes it soon.
        heard="$elapsed"
        [ "$(ask "$peer" 6379 dbsize)" != 0 ] || heard=-30
        ;;
    esac
    if [ -n "$primary" ] && [ "$((elapsed - heard))" -ge 30 ]; then
      echo "$self"
      return
    fi
    sleep 2
  done
  echo "nobody says who is primary; not starting empty beside a peer with data" >&2
  return 1
}

write_users /etc/valkey/config/cache.users > "$run/users.acl"
primary="$self"
if [ "$REPLICAS" -gt 1 ]; then primary="$(find_primary)"; fi
{
  write_tls 6379
  cat /etc/valkey/config/store.conf
  echo "save \"\""
  echo "appendonly no"
  if [ "$REPLICAS" -gt 1 ]; then
    echo "replica-announce-ip $self"
    [ "$primary" = "$self" ] || echo "replicaof $primary 6379"
  fi
  echo "primaryuser platform"
  echo "primaryauth $REDISCLI_AUTH"
} > "$run/valkey.conf"
unset REDISCLI_AUTH
exec valkey-server "$run/valkey.conf"
