#!/bin/bash
# Reads every table of every service database in the restored cluster and, with COMPARE=true,
# in `pg` too. Prints counts and checksums, never a row. Fails when a database cannot be
# read, when it has no table that `pg` has, or when a table differs.
set -uo pipefail
started=$(date +%s)
failed=0

ask_once() { # host database statement
  PGPASSWORD=$(cat "/logins/$2/password") timeout 600 psql -XAtq -v ON_ERROR_STOP=1 \
    "host=$1 user=$(cat "/logins/$2/username") dbname=$2 sslmode=require connect_timeout=5" -c "$3"
}

# The operator restarts the copy once, some seconds after its first answer. psql ends with 2
# when the connection fails or breaks, and only then the statement runs again. A table that
# cannot be read ends with another number and fails at once. A password that the operator has not
# set in the copy yet counts as a failed connection too.
errors=$(mktemp)
ask() { # host database statement
  local begin status out waited=
  begin=$(date +%s)
  while :; do
    out=$(ask_once "$@" 2>"$errors")
    status=$?
    if [ "$status" != 2 ] || [ $(($(date +%s) - begin)) -ge "${RETRY_SECONDS:-120}" ]; then
      cat "$errors" >&2
      printf '%s' "$out"
      return "$status"
    fi
    [ -n "$waited" ] || echo "$1 $2: waiting: $(tail -1 "$errors")" >&2
    waited=1
    sleep 2
  done
}

# One line per table: name, rows, and a sum over the rows that does not depend on their order.
tables="select format('%I.%I', n.nspname, c.relname)
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where c.relkind = 'r' and n.nspname !~ '^pg_' and n.nspname <> 'information_schema'
  order by 1"

summary() { # host database
  local list table line
  list=$(ask "$1" "$2" "$tables") || return 1
  while read -r table; do
    [ -n "$table" ] || continue
    line=$(ask "$1" "$2" "select count(*) || ' ' ||
      coalesce(sum(('x' || left(md5((t.*)::text), 15))::bit(60)::bigint), 0) from $table t") || return 1
    echo "$table $line"
  done <<<"$list"
}

first=${DATABASES%% *}
until ask_once pg-restore-rw "$first" 'select 1' >/dev/null 2>&1; do
  if [ $(($(date +%s) - started)) -gt "$WAIT_SECONDS" ]; then
    echo "FAIL: pg-restore does not answer after $WAIT_SECONDS s"
    exit 1
  fi
  sleep 2
done
echo "pg-restore answers $(($(date +%s) - started)) s after the start of this Job"

for database in $DATABASES; do
  if ! restored=$(summary pg-restore-rw "$database"); then
    echo "FAIL: $database: the restored copy cannot be read"
    failed=1
    continue
  fi
  echo "$database: restored tables, rows and checksums:"
  echo "${restored:-(no table)}"
  [ "$COMPARE" = true ] || continue
  if ! source=$(summary pg-rw "$database"); then
    echo "FAIL: $database: pg cannot be read"
    failed=1
  elif [ "$source" = "$restored" ]; then
    echo "OK: $database is the same in pg"
  else
    echo "FAIL: $database differs; < is pg, > is the copy"
    diff <(echo "$source") <(echo "$restored")
    failed=1
  fi
done
[ "$failed" = 0 ] && echo "PASSED"
exit "$failed"
