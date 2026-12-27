#!/bin/bash
# Creates the topics, users, quotas and ACLs that one service declares (docs/kafka.md,
# "kafka-provision"). It reads the cluster first and changes only what differs, so a second
# run changes nothing. It removes only rights that a user of the service has without a line,
# never data: no topic and no partition. It refuses the whole declaration before its first
# change when one line breaks a rule. Every run also gives the user of the metrics the right
# to list topics and groups, because no service declares that user.
set -euo pipefail
umask 077

readonly service="${SERVICE:?}"
readonly root="${PROVISION_ROOT:-/provision}"
readonly bin="${KAFKA_BIN:-/opt/kafka/bin}"
bootstrap="${BOOTSTRAP:-$(< "$root/bin/bootstrap")}"
readonly bootstrap
readonly work="${WORK_DIR:-/tmp}/provision"
export KAFKA_HEAP_OPTS="-Xmx160m" LOG_DIR=/tmp

readonly name_re='[a-z][a-z0-9.-]{2,99}'
# What check_topic lets a declaration set, and so what the Job may set back.
readonly settings=(cleanup.policy message.timestamp.type min.cleanable.dirty.ratio
  retention.ms retention.bytes max.message.bytes segment.bytes segment.ms
  min.compaction.lag.ms max.compaction.lag.ms delete.retention.ms)
readonly topic_re='^([a-z][a-z0-9-]*\.){1,6}v[1-9][0-9]*(\.(retry|dlq))?$'

declare -A owned_topic=() owned_user=() granted=() granted_group=()
declare -a topic_prefixes=() group_prefixes=() transactional_prefixes=()
declare -A topics=() users=() acls=() passwords=()
declare -a problems=()
exporter=""
changes=0

problem() { problems+=("$1"); }

stop_on_problems() {
  ((${#problems[@]} == 0)) && return
  printf 'refused: %s\n' "${problems[@]}" >&2
  echo "nothing was changed" >&2
  exit 1
}

# has_prefix <name> <prefix>...
has_prefix() {
  local name="$1" prefix
  shift
  for prefix in "$@"; do
    [[ "$name" == "$prefix"* ]] && return 0
  done
  return 1
}

# subset <a,b> <allowed>...: every item of the list is allowed
subset() {
  local item allowed=" ${*:2} "
  local -a items
  IFS=, read -ra items <<< "$1"
  ((${#items[@]} > 0)) || return 1
  for item in "${items[@]}"; do
    [[ -n "$item" && "$allowed" == *" $item "* ]] || return 1
  done
}

# at_most <number> <limit>
at_most() { [[ "$1" =~ ^[1-9][0-9]{0,14}$ ]] && (($1 <= $2)); }

read_grants() {
  local kind owner name operations group
  local -a consumers=()
  while read -r kind owner name operations group; do
    if [[ "$kind" == grant ]]; then
      consumers+=("$owner $name $operations $group")
      continue
    fi
    if [[ "$kind" == exporter ]]; then
      exporter="$owner"
      continue
    fi
    [[ "$owner" == "$service" ]] || continue
    case "$kind" in
      topic-prefix) topic_prefixes+=("$name") ;;
      topic) owned_topic["$name"]=1 ;;
      user) owned_user["$name"]=1 ;;
      group-prefix) group_prefixes+=("$name") ;;
      transactional-prefix) transactional_prefixes+=("$name") ;;
      *) problem "unknown line in the grants: $kind" ;;
    esac
  done < "$root/grants/grants"
  local entry
  for entry in "${consumers[@]}"; do
    read -r owner name operations group <<< "$entry"
    [[ -n "${owned_user[$owner]:-}" ]] || continue
    granted["$owner $name"]="$operations"
    granted_group["$owner $group"]=1
  done
  ((${#owned_user[@]} > 0)) || problem "$service owns nothing in the grants"
}

owns_topic() {
  [[ -n "${owned_topic[$1]:-}" ]] || has_prefix "$1" "${topic_prefixes[@]}"
}

check_topic() {
  local name="$1" partitions="$2" config="$3" pair key value bounded="" seen=" "
  local -a pairs
  if ! owns_topic "$name"; then
    problem "topic $name does not belong to $service"
  elif [[ -z "${owned_topic[$name]:-}" && ! "$name" =~ $topic_re ]]; then
    problem "topic $name is not named <context>.<stream>.v<major>[.retry|.dlq]"
  fi
  [[ "$partitions" =~ ^[1-9][0-9]?$ ]] || problem "topic $name: bad partitions"
  [[ -z "${topics[$name]:-}" ]] || problem "topic $name is declared twice"
  topics["$name"]="$partitions $config"
  IFS=, read -ra pairs <<< "${config#-}"
  for pair in "${pairs[@]}"; do
    key="${pair%%=*}" value="${pair#*=}"
    [[ "$seen" != *" $key "* ]] || problem "topic $name: $key is set twice"
    seen+="$key "
    case "$pair" in retention.* | cleanup.policy=compact) bounded=1 ;; esac
    case "$key" in
      cleanup.policy) [[ "$value" =~ ^(delete|compact)$ ]] ;;
      message.timestamp.type) [[ "$value" =~ ^(CreateTime|LogAppendTime)$ ]] ;;
      min.cleanable.dirty.ratio) [[ "$value" =~ ^(0(\.[0-9]{1,3})?|1)$ ]] ;;
      max.message.bytes) at_most "$value" 1048576 ;;
      retention.ms) at_most "$value" 7776000000 ;;
      retention.bytes) at_most "$value" 2147483648 ;;
      # Small segments use up the open files of a broker that all services share.
      segment.bytes) at_most "$value" 1073741824 && ((value >= 1048576)) ;;
      # A compacted topic starts a segment after the smaller of these two.
      segment.ms | max.compaction.lag.ms)
        at_most "$value" 7776000000 && ((value >= 3600000))
        ;;
      min.compaction.lag.ms | delete.retention.ms) at_most "$value" 7776000000 ;;
      *) false ;;
    esac || problem "topic $name: the setting $pair is not allowed"
  done
  [[ -n "$bounded" ]] || problem "topic $name needs retention.ms or retention.bytes"
}

check_user() {
  local name="$1" rate password=""
  [[ -n "${owned_user[$name]:-}" ]] || problem "user $name does not belong to $service"
  for rate in "$2" "$3"; do
    { ((${#rate} > 3)) && at_most "$rate" 104857600; } ||
      problem "user $name: bad byte rate"
  done
  [[ -z "${users[$name]:-}" ]] || problem "user $name is declared twice"
  users["$name"]="$2 $3"
  # Read once: the file follows the Secret, so a second read could return a value that
  # nobody checked.
  if [[ -f "$root/users/$name" ]]; then password="$(< "$root/users/$name")"; fi
  if [[ -z "$password" ]]; then
    problem "user $name has no password in the Secret kafka-user-$service"
  elif [[ ! "$password" =~ ^[A-Za-z0-9]{24,128}$ ]]; then
    problem "the password of user $name must be 24 to 128 letters and digits"
  fi
  passwords["$name"]="$password"
}

check_acl() {
  local user="$1" type="$2" pattern="$3" name="$4" operations="$5"
  local what="ACL of $user on $type $name" allowed
  [[ "$pattern" =~ ^(literal|prefixed)$ ]] || problem "$what: bad pattern $pattern"
  [[ "$name" =~ ^$name_re$ ]] || problem "$what: bad name"
  case "$type" in
    topic)
      if owns_topic "$name" && { [[ "$pattern" == literal ]] ||
        has_prefix "$name" "${topic_prefixes[@]}"; }; then
        allowed="Read Write Describe DescribeConfigs"
      else
        allowed=""
        [[ "$pattern" == literal ]] && allowed="${granted["$user $name"]:-}"
        if [[ -z "$allowed" ]]; then
          problem "$what: the topic belongs to another service and no grant names it"
          return
        fi
      fi
      ;;
    group)
      if ! has_prefix "$name" "${group_prefixes[@]}" &&
        ! [[ "$pattern" == literal && -n "${granted_group["$user $name"]:-}" ]]; then
        problem "$what: the group does not belong to $service"
      fi
      allowed="Read Describe"
      ;;
    transactional-id)
      has_prefix "$name" "${transactional_prefixes[@]}" ||
        problem "$what: the transactional id does not belong to $service"
      allowed="Write Describe"
      ;;
    cluster)
      [[ "$name $pattern" == "kafka-cluster literal" ]] || problem "$what: bad cluster name"
      allowed="Describe DescribeConfigs IdempotentWrite"
      ;;
    *)
      problem "$what: bad type"
      return
      ;;
  esac
  # shellcheck disable=SC2086 # a list of words
  subset "$operations" ${allowed//,/ } ||
    problem "$what: only these operations are allowed: ${allowed//,/ }"
  [[ -z "${acls["$user $type $pattern $name"]:-}" ]] || problem "$what is declared twice"
  acls["$user $type $pattern $name"]="$operations"
}

read_declaration() {
  local kind rest line=0 key
  local -a fields
  while read -r kind rest || [[ -n "$kind" ]]; do
    line=$((line + 1))
    [[ -z "$kind" ]] && continue
    read -ra fields <<< "$rest"
    case "$kind ${#fields[@]}" in
      "topic 3") check_topic "${fields[@]}" ;;
      "user 3") check_user "${fields[@]}" ;;
      "acl 5") check_acl "${fields[@]}" ;;
      *) problem "line $line of the declaration is not known" ;;
    esac
  done < "$root/declaration/declaration"
  for key in "${!acls[@]}"; do
    [[ -n "${users["${key%% *}"]:-}" ]] ||
      problem "ACL of ${key%% *}: the user is not declared"
  done
}

write_client() {
  local file="$1" user="$2" password="$3"
  {
    echo "security.protocol=SASL_SSL"
    echo "sasl.mechanism=SCRAM-SHA-512"
    echo "sasl.jaas.config=org.apache.kafka.common.security.scram.ScramLoginModule required username=\"$user\" password=\"$password\";"
    echo "ssl.truststore.type=PEM"
    echo "ssl.truststore.location=$root/tls/ca.crt"
    echo "default.api.timeout.ms=60000"
  } > "$file"
}

tool() {
  local name="$1"
  shift
  "$bin/$name" --bootstrap-server "$bootstrap" --command-config "$work/admin" "$@"
}

declare -A live_topics=() live_configs=() live_acls=()
# kafka-acls.sh lists DESCRIBE_CONFIGS and wants DescribeConfigs.
declare -rA operation_names=([all]=All [alter]=Alter [alterconfigs]=AlterConfigs
  [create]=Create [delete]=Delete [describe]=Describe [describeconfigs]=DescribeConfigs
  [idempotentwrite]=IdempotentWrite [read]=Read [write]=Write)

read_cluster() {
  local line resource type name pattern user operation
  local topic_line='^Topic: ([^[:space:]]+).*PartitionCount: ([0-9]+)'
  local config_topic='^Dynamic configs for topic (.*) are:'
  local config_line='^ +([a-z.]+)=(.*) sensitive=(true|false) '
  local acl_resource='resourceType=([A-Z_]+), name=([^,]+), patternType=([A-Z]+)'
  local acl_entry='principal=User:([^,]+), host=\*, operation=([A-Z_]+), permissionType=ALLOW'
  tool kafka-topics.sh --describe > "$work/topics"
  while IFS= read -r line; do
    [[ "$line" =~ $topic_line ]] || continue
    live_topics["${BASH_REMATCH[1]}"]="${BASH_REMATCH[2]}"
  done < "$work/topics"
  # Only what was set on a topic; the list above also shows settings of the brokers.
  tool kafka-configs.sh --describe --entity-type topics > "$work/configs"
  name=""
  while IFS= read -r line; do
    if [[ "$line" =~ $config_topic ]]; then
      name="${BASH_REMATCH[1]}"
    elif [[ -n "$name" && "$line" =~ $config_line ]]; then
      live_configs["$name ${BASH_REMATCH[1]}"]="${BASH_REMATCH[2]}"
    fi
  done < "$work/configs"
  tool kafka-acls.sh --list > "$work/acls"
  resource=""
  while IFS= read -r line; do
    if [[ "$line" =~ $acl_resource ]]; then
      type="${BASH_REMATCH[1],,}" name="${BASH_REMATCH[2]}" pattern="${BASH_REMATCH[3],,}"
      resource="${type//_/-} $pattern $name"
    elif [[ "$line" =~ $acl_entry ]]; then
      user="${BASH_REMATCH[1]}" operation="${BASH_REMATCH[2]//_/}"
      live_acls["$user $resource ${operation,,}"]=1
    fi
  done < "$work/acls"
  tool kafka-configs.sh --describe --entity-type users > "$work/users"
}

# Topics that exist but are gone from the declaration, and fewer partitions, are the two
# ways to lose data. An operator does that by hand (docs/kafka.md).
check_losses() {
  local name partitions
  for name in "${!live_topics[@]}"; do
    owns_topic "$name" && [[ -z "${topics[$name]:-}" ]] &&
      problem "topic $name exists but is not declared any more; this Job deletes nothing"
  done
  for name in "${!topics[@]}"; do
    [[ -n "${live_topics[$name]:-}" ]] || continue
    partitions="${live_topics[$name]}"
    ((${topics[$name]%% *} >= partitions)) ||
      problem "topic $name has $partitions partitions and cannot get fewer"
  done
  return 0
}

changed() {
  changes=$((changes + 1))
  echo "changed: $1"
}

apply_topics() {
  local name partitions config pair missing key extra
  local -a pairs arguments
  for name in "${!topics[@]}"; do
    read -r partitions config <<< "${topics[$name]}"
    [[ "$config" == - ]] && config=""
    IFS=, read -ra pairs <<< "$config"
    if [[ -z "${live_topics[$name]:-}" ]]; then
      arguments=()
      for pair in "${pairs[@]}"; do arguments+=(--config "$pair"); done
      tool kafka-topics.sh --create --topic "$name" --partitions "$partitions" \
        "${arguments[@]}" > /dev/null
      changed "created topic $name"
      continue
    fi
    if ((partitions > live_topics["$name"])); then
      tool kafka-topics.sh --alter --topic "$name" --partitions "$partitions" > /dev/null
      changed "topic $name has $partitions partitions"
    fi
    missing=""
    for pair in "${pairs[@]}"; do
      [[ "${live_configs["$name ${pair%%=*}"]:-}" == "${pair#*=}" ]] || missing+="${missing:+,}$pair"
    done
    if [[ -n "$missing" ]]; then
      tool kafka-configs.sh --alter --entity-type topics --entity-name "$name" \
        --add-config "$missing" > /dev/null
      changed "topic $name: $missing"
    fi
    extra=""
    for key in "${settings[@]}"; do
      [[ -z "${live_configs["$name $key"]:-}" || ",$config" == *",$key="* ]] ||
        extra+="${extra:+,}$key"
    done
    if [[ -n "$extra" ]]; then
      tool kafka-configs.sh --alter --entity-type topics --entity-name "$name" \
        --delete-config "$extra" > /dev/null
      changed "topic $name without $extra"
    fi
  done
}

# Whether the password of the Secret already works. A broken connection is an error, not
# a wrong password.
password_works() {
  write_client "$work/user" "$1" "$2"
  if "$bin/kafka-topics.sh" --bootstrap-server "$bootstrap" --command-config "$work/user" \
    --list > "$work/login" 2>&1; then
    return 0
  fi
  grep -q "SaslAuthenticationException" "$work/login" && return 1
  echo "cannot check the login of $1:" >&2
  grep -m 3 "Exception" "$work/login" >&2 || true
  exit 1
}

# rate <line of kafka-configs> <quota>: the quota as a whole number. Kafka prints it as a
# Java double, for example 1.048576E7.
rate() {
  local quota="$2=([0-9.]+(E[0-9]+)?)"
  if [[ "$1" =~ $quota ]]; then LC_ALL=C printf '%.0f' "${BASH_REMATCH[1]}"; fi
}

apply_users() {
  local name password produce consume rates line
  for name in "${!users[@]}"; do
    password="${passwords[$name]}"
    if ! password_works "$name" "$password"; then
      # The file keeps the password off the command line.
      echo "SCRAM-SHA-512=iterations=8192,password=$password" > "$work/scram"
      tool kafka-configs.sh --alter --entity-type users --entity-name "$name" \
        --add-config-file "$work/scram" > /dev/null
      changed "password of user $name"
    fi
    read -r produce consume <<< "${users[$name]}"
    rates=""
    line="$(grep "^Quota configs for user-principal '$name' " "$work/users" || true)"
    [[ "$(rate "$line" producer_byte_rate)" == "$produce" ]] ||
      rates="producer_byte_rate=$produce"
    [[ "$(rate "$line" consumer_byte_rate)" == "$consume" ]] ||
      rates+="${rates:+,}consumer_byte_rate=$consume"
    if [[ -n "$rates" ]]; then
      tool kafka-configs.sh --alter --entity-type users --entity-name "$name" \
        --add-config "$rates" > /dev/null
      changed "quota of user $name: $rates"
    fi
  done
}

apply_acls() {
  local key user type pattern name operation id
  local -a operations arguments
  local -A wanted=()
  for key in "${!acls[@]}"; do
    read -r user type pattern name <<< "$key"
    IFS=, read -ra operations <<< "${acls[$key]}"
    arguments=()
    for operation in "${operations[@]}"; do
      id="$key ${operation,,}"
      wanted["$id"]=1
      [[ -n "${live_acls[$id]:-}" ]] || arguments+=(--operation "$operation")
    done
    ((${#arguments[@]} > 0)) || continue
    case "$type" in
      cluster) arguments+=(--cluster) ;;
      *) arguments+=("--$type" "$name" --resource-pattern-type "$pattern") ;;
    esac
    tool kafka-acls.sh --add --allow-principal "User:$user" "${arguments[@]}" > /dev/null
    changed "ACL of $user on $type $name"
  done
  for id in "${!live_acls[@]}"; do
    read -r user type pattern name operation <<< "$id"
    [[ -n "${owned_user[$user]:-}" && -z "${wanted[$id]:-}" ]] || continue
    case "$type" in
      cluster) arguments=(--cluster) ;;
      topic | group | transactional-id)
        arguments=("--$type" "$name" --resource-pattern-type "$pattern")
        ;;
      *) arguments=() ;;
    esac
    if ((${#arguments[@]} == 0)) || [[ -z "${operation_names[$operation]:-}" ]]; then
      echo "cannot remove the ACL \"$id\", which is not declared" >&2
      exit 1
    fi
    tool kafka-acls.sh --remove --force --allow-principal "User:$user" \
      --operation "${operation_names[$operation]}" "${arguments[@]}" > /dev/null
    changed "removed the ACL of $user on $type $name: $operation"
  done
}

# Describe shows names, offsets and replicas, never a message.
apply_exporter() {
  local type
  [[ -n "$exporter" ]] || return 0
  for type in topic group; do
    [[ -z "${live_acls["$exporter $type literal * describe"]:-}" ]] || continue
    tool kafka-acls.sh --add --allow-principal "User:$exporter" --operation Describe \
      "--$type" '*' > /dev/null
    changed "ACL of $exporter on every $type"
  done
}

rm -rf "$work"
mkdir -p "$work"
read_grants
read_declaration
stop_on_problems
write_client "$work/admin" admin "$(< "$root/admin/password")"
read_cluster
check_losses
stop_on_problems
apply_topics
apply_users
apply_acls
apply_exporter
echo "changes: $changes"
