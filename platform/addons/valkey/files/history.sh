#!/bin/sh
# Starts one pod of the history, a cluster with one shard (docs/valkey.md).
# shellcheck source=common.sh
. /etc/valkey/config/common.sh

self="valkey-history-$number"
peer="valkey-history-$((1 - number))"

info() { ask "$1" 6379 cluster info | tr -d '\r' | sed -n "s/^$2://p"; }
service_address() { getent hosts "$(address "$1")" | awk '{print $1; exit}'; }

# A new and empty pod joins the one that has the slots. Only when nobody has them, pod 0
# takes them. While the other pod does not answer, it waits: two owners never appear.
join() {
  while sleep 2; do
    slots="$(info "$self" cluster_slots_assigned)"
    [ -n "$slots" ] || continue
    [ "$slots" = 0 ] || return 0
    if [ "$REPLICAS" -eq 1 ]; then
      ask "$self" 6379 cluster addslotsrange 0 16383
      continue
    fi
    case "$(info "$peer" cluster_slots_assigned)" in
      0) [ "$number" -ne 0 ] || ask "$self" 6379 cluster addslotsrange 0 16383 ;;
      16384) ask "$self" 6379 cluster meet "$(service_address "$peer")" 6379 ;;
    esac
  done
}

# After `meet` the slots of the other pod are known here; then follow its owner.
follow() {
  while sleep 2; do
    nodes="$(ask "$self" 6379 cluster nodes)"
    case "$nodes" in
      *myself,master*) ;;
      *myself,slave*) return 0 ;;
      *) continue ;;
    esac
    echo "$nodes" | grep 'myself' | grep -q ' 0-16383' && return 0
    owner="$(echo "$nodes" | grep ' 0-16383' | cut -d ' ' -f 1)"
    [ -z "$owner" ] || ask "$self" 6379 cluster replicate "$owner"
  done
}

# A pod that came back without its volume has a new id. The old one stays in the lists of
# both pods as a failed node with the name of this pod, until somebody removes it.
forget() {
  id="$(ask "$self" 6379 cluster myid)"
  [ -n "$id" ] || return 0
  for pod in "$self" "$peer"; do
    ask "$pod" 6379 cluster nodes | grep -F ",$(address "$self") " | cut -d ' ' -f 1 |
      while read -r node; do
        [ "$node" = "$id" ] || ask "$pod" 6379 cluster forget "$node"
      done
  done
}

write_users /etc/valkey/config/history.users > "$run/users.acl"
{
  write_tls 6379
  cat /etc/valkey/config/store.conf
  echo "appendonly yes"
  echo "appendfsync everysec"
  echo "cluster-enabled yes"
  echo "cluster-config-file /data/nodes.conf"
  echo "cluster-node-timeout 5000"
  echo "tls-cluster yes"
  echo "cluster-announce-ip $(service_address "$self")"
  echo "cluster-announce-hostname $(address "$self")"
  echo "cluster-preferred-endpoint-type hostname"
  echo "primaryuser platform"
  echo "primaryauth $REDISCLI_AUTH"
} > "$run/valkey.conf"
(join && follow && forget) &
unset REDISCLI_AUTH
exec valkey-server "$run/valkey.conf"
