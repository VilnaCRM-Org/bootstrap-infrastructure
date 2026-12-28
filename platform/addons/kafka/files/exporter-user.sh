#!/bin/bash
# Gives Kafka the user of the metrics, also while it runs (docs/kafka.md, "Alerts"). It
# changes only the user kafka-exporter, and only when its login or a right is missing, so a
# second run changes nothing. It removes nothing.
set -euo pipefail
umask 077

readonly user=kafka-exporter
readonly root="${EXPORTER_ROOT:-/exporter-user}"
readonly bin="${KAFKA_BIN:-/opt/kafka/bin}"
readonly bootstrap="${BOOTSTRAP:?}"
readonly work="${WORK_DIR:-/tmp}/exporter-user"
export KAFKA_HEAP_OPTS="-Xmx160m" LOG_DIR=/tmp
changes=0

# write_client <user> <password>
write_client() {
  {
    echo "security.protocol=SASL_SSL"
    echo "sasl.mechanism=SCRAM-SHA-512"
    echo "sasl.jaas.config=org.apache.kafka.common.security.scram.ScramLoginModule required username=\"$1\" password=\"$2\";"
    echo "ssl.truststore.type=PEM"
    echo "ssl.truststore.location=$root/tls/ca.crt"
    echo "default.api.timeout.ms=60000"
  } > "$work/$1"
}

# tool <user> <name> <argument>...
tool() {
  "$bin/$2" --bootstrap-server "$bootstrap" --command-config "$work/$1" "${@:3}"
}

changed() {
  echo "changed: $1"
  changes=$((changes + 1))
}

password="$(< "$root/user/password")"
if [[ ! "$password" =~ ^[A-Za-z0-9]{24,128}$ ]]; then
  echo "refused: the password of $user must be 24 to 128 letters and digits; nothing was changed" >&2
  exit 1
fi
rm -rf "$work"
mkdir -p "$work"
write_client admin "$(< "$root/admin/password")"
write_client "$user" "$password"

if ! tool "$user" kafka-topics.sh --list > "$work/login" 2>&1; then
  # A broken connection is an error, not a wrong password.
  if ! grep -q "SaslAuthenticationException" "$work/login"; then
    echo "cannot check the login of $user:" >&2
    grep -m 3 "Exception" "$work/login" >&2 || true
    exit 1
  fi
  # The file keeps the password off the command line.
  echo "SCRAM-SHA-512=iterations=8192,password=$password" > "$work/scram"
  tool admin kafka-configs.sh --alter --entity-type users --entity-name "$user" \
    --add-config-file "$work/scram" > /dev/null
  changed "password of user $user"
fi

# Describe shows names, offsets and replicas, never a message.
for type in topic group; do
  tool admin kafka-acls.sh --list --principal "User:$user" "--$type" '*' > "$work/acls"
  if ! grep -q "principal=User:$user, host=\*, operation=DESCRIBE, permissionType=ALLOW" "$work/acls"; then
    tool admin kafka-acls.sh --add --allow-principal "User:$user" --operation Describe \
      "--$type" '*' > /dev/null
    changed "right of $user to describe every $type"
  fi
done
echo "changes: $changes"
