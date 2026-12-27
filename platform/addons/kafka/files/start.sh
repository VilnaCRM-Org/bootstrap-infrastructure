#!/bin/bash
# Starts one combined KRaft broker and controller (docs/kafka.md).
set -euo pipefail
umask 077

readonly run=/run/kafka
readonly tls=/etc/kafka/tls
# Never below /var/lib/kafka/data: the image declares a volume there, so every new pod would
# get an empty directory in place of its data.
readonly data=/data/kafka
readonly node_id="${POD_NAME##*-}"
readonly host="${POD_NAME}.${HEADLESS_DOMAIN}"

if [[ ! "$node_id" =~ ^[0-9]+$ ]]; then
  echo "the host name $POD_NAME does not end in the number of the pod" >&2
  exit 1
fi

# One PEM file with the PKCS#8 key first and the chain after it, in memory only.
{
  openssl pkcs8 -topk8 -nocrypt -in "$tls/tls.key"
  cat "$tls/tls.crt"
} > "$run/keystore.pem"
cat "$tls/ca.crt" > "$run/truststore.pem"

{
  cat /etc/kafka/config/server.properties
  echo "node.id=$node_id"
  echo "advertised.listeners=CLIENT://$host:9093,REPLICATION://$host:9094"
} > "$run/server.properties"

# Only the first start of a volume formats it. The passwords of admin and of the exporter get
# into the metadata only when the whole cluster is new; docs/kafka.md has the later change.
if [[ ! -f "$data/meta.properties" ]]; then
  users=()
  for name in admin kafka-exporter; do
    file="/etc/kafka/${name#kafka-}/password"
    # Without the exporter there is no Secret of it.
    [[ "$name" == admin || -f "$file" ]] || continue
    password="$(< "$file")"
    if [[ ! "$password" =~ ^[A-Za-z0-9]{24,128}$ ]]; then
      echo "the password of $name must be 24 to 128 letters and digits" >&2
      exit 1
    fi
    users+=(--add-scram "SCRAM-SHA-512=[name=$name,password=$password]")
  done
  /opt/kafka/bin/kafka-storage.sh format --cluster-id "$CLUSTER_ID" \
    --config "$run/server.properties" "${users[@]}"
  unset password users
fi

exec /opt/kafka/bin/kafka-run-class.sh kafka.Kafka "$run/server.properties"
