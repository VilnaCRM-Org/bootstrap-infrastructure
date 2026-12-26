#!/bin/sh
# Reads every database of one cluster: collect.sh <label> <host>[:<port>] <database>...
# It writes $WORK/<label>/<database>.tsv. A database that cannot be read has no line
# `done`, and the comparison fails for it, so this script itself always ends with 0.
# $LOGINS/<database>/ holds the files `username` and `password`; the file
# $SMOKE/<database>, if there is one, holds a query that must give `t`.
label=$1
host=${2%%:*}
port=${2##*:}
[ "$port" = "$2" ] && port=5432
shift 2
mkdir -p "$WORK/$label"
for database in "$@"; do
  smoke=$(cat "${SMOKE:-/dev/null}/$database" 2>/dev/null)
  attempt=1
  # The network policy opens for a new pod only after some seconds.
  until PGPASSWORD=$(cat "$LOGINS/$database/password") \
    PGCONNECT_TIMEOUT=10 PGSSLMODE=require \
    psql --no-psqlrc --quiet --no-align --tuples-only --field-separator="$(printf '\t')" \
    --host="$host" --port="$port" --dbname="$database" \
    --username="$(cat "$LOGINS/$database/username")" \
    --set=smoke="${smoke:-SELECT true}" --file="$(dirname "$0")/collect.sql" \
    > "$WORK/$label/$database.tsv"; do
    if [ "$attempt" -ge "${ATTEMPTS:-6}" ]; then
      echo "collect: cannot read $database of $label" >&2
      break
    fi
    attempt=$((attempt + 1))
    sleep 5
  done
done
exit 0
