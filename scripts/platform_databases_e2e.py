#!/usr/bin/env python3
"""Drills of the add-on databases on a disposable k3d cluster (S2.3, S25.1 to S25.3).

It creates a cluster with three nodes and a throwaway sealing key, seals one random
password per login, installs Sealed Secrets and the add-on with the values of ``local``
and checks what the plan promises:

* ``settings``: PostgreSQL runs with the settings of the plan, and the chart refuses an
  image with a floating tag;
* ``secrets``: every password is in exactly the Secrets that the values name, and there
  is no Secret of a superuser;
* ``isolation``: a login reaches its own database and no other one;
* ``network``: only labelled pods of the services reach the databases at all;
* ``session``: the gateway has a real session on ``pg-rw`` and none through the Pooler;
* ``pooler``: PgBouncer shares its connections by transaction, with prepared statements;
* ``rights``: the runtime login of the gateway has only the rights that its owner gives;
* ``rollout``: new limits restart three instances while a service writes, once with each
  way to replace the primary, and the drill measures how long nobody can write;
* ``certificate``: a certificate of another authority goes on and is renewed while no
  instance restarts, and a client can verify both addresses with that authority.

It needs Docker and about 4 GB of memory. The cluster is always deleted, except with
``--keep``. The drills print no password and put none into a Secret: a client gets it on
its standard input. The results go to ``.artifacts/platform-databases/evidence.json``.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import secrets
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import _cluster_secrets_keys as keys
import platform_databases as pd
import platform_local_data as pld
import platform_messaging_e2e as pme
import platform_secrets_e2e as pse
import platform_tree as pt
from platform_messaging_e2e import Run, expect, wait_for

ARTIFACT_DIR = ".artifacts/platform-databases"
ENV = "local"
SPACE = "databases"
SEALER = "sealed-secrets"
CLIENT = "drill-client"
# A namespace that no database belongs to, and a pod of a service without the label.
STRANGER = "drill-stranger"
UNLABELLED = "drill-no-label"
DIRECT = "pg-rw"
POOLER = "pg-pooler"
ADDRESSES = (DIRECT, POOLER)
GATEWAY = "gateway"
CERTIFICATE = "pg-server-tls"
RUNTIME = "iam_runtime"
OWNER = "iam_owner"
CNPG_GROUP = "postgresql.cnpg.io"
CNPG = f"{CNPG_GROUP}/v1"
# The databases that belong to no service.
SHARED_DATABASES = ("postgres", "app", "template1")
REFUSED = "permission denied for database"
WRONG_LOGIN = "authentication failed"
# A login without a password. PgBouncer finds none for it and does not know it.
RETIRED = {DIRECT: WRONG_LOGIN, POOLER: "no such user"}
WITHOUT_TLS = {DIRECT: "no encryption", POOLER: "SSL required"}
UNREACHABLE = re.compile("Connection refused|timeout expired")
FLOATING_TAGS = ("19-minimal-trixie", "19.0-minimal-trixie", "latest")
MIN_PGBOUNCER = (1, 21)
# Kinds of the two charts that have no namespace.
CLUSTER_KINDS = frozenset(
    {
        "ClusterRole",
        "ClusterRoleBinding",
        "CustomResourceDefinition",
        "MutatingWebhookConfiguration",
        "ValidatingWebhookConfiguration",
    }
)
# $1 is the connection and $2 the statement; the password is the first line of stdin.
PSQL = (
    "IFS= read -r PGPASSWORD; export PGPASSWORD PGCONNECT_TIMEOUT=10;"
    ' exec psql -XAtq -v ON_ERROR_STOP=1 "$1" -c "$2"'
)
# $1 is the connection under test, $2 the direct one and $3 the number of the lock. One
# session takes the lock and listens while others ask for the lock and send the message.
SESSION = r"""
IFS= read -r PGPASSWORD; export PGPASSWORD PGCONNECT_TIMEOUT=10
d=$(mktemp -d)
# Whatever fails below, the session in the background ends.
trap 'touch "$d/sent"' EXIT
ask() { psql -XAtq -v ON_ERROR_STOP=1 "$1" -c "$2" || exit 1; }
psql -XAtq -v ON_ERROR_STOP=1 "$1" > "$d/session" <<EOF &
SELECT 'first=' || pg_try_advisory_lock($3);
LISTEN drill;
\! touch $d/ready; until [ -e $d/sent ]; do sleep 0.1; done
SELECT 'end=true';
EOF
holder=$!
until [ -e "$d/ready" ]; do kill -0 "$holder" || exit 1; sleep 0.1; done
second=$(ask "$1" "SELECT pg_try_advisory_lock($3)") || exit 1
ask "$1" "NOTIFY drill, 'hello'" > "$d/sender"
touch "$d/sent"
wait "$holder" || exit 1
# The server needs a moment to see that the session is gone.
for _ in $(seq 25); do
  after=$(ask "$2" "SELECT pg_try_advisory_lock($3)") || exit 1
  [ "$after" = t ] && break
  sleep 0.2
done
echo "second=$second"
echo "after=$after"
cat "$d/session"
"""
# $1 is the connection, $2 the seconds between two transactions and $3 the clients.
BENCH = r"""
IFS= read -r PGPASSWORD; export PGPASSWORD PGCONNECT_TIMEOUT=10
f=$(mktemp)
printf 'SELECT 1;\n\\sleep %s s\nSELECT 1;\n' "$2" > "$f"
exec pgbench -n -M prepared -f "$f" -c "$3" -t 2 "$1"
"""
# $1 is the connection, $2 the statement and $3 the certificate of the authority.
VERIFY = (
    "IFS= read -r PGPASSWORD; export PGPASSWORD PGCONNECT_TIMEOUT=10; f=$(mktemp);"
    """ printf %s "$3" > "$f";"""
    ' exec psql -XAtq -v ON_ERROR_STOP=1 "$1 sslrootcert=$f" -c "$2"'
)
# What a service does as the owner of its database: a table whose rows never change, in
# the way of deploy/database of api-gateway-service.
OWNED = """
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO iam_runtime;
CREATE TABLE drill_audit (id int);
CREATE TABLE drill_rows (id int);
REVOKE UPDATE, DELETE ON drill_audit FROM iam_runtime;
"""
ALLOWED = (
    "INSERT INTO drill_audit VALUES (1)",
    "SELECT * FROM drill_audit",
    "INSERT INTO drill_rows VALUES (1)",
    "UPDATE drill_rows SET id = 2",
    "DELETE FROM drill_rows",
)
DENIED = (
    "UPDATE drill_audit SET id = 2",
    "DELETE FROM drill_audit",
    "TRUNCATE drill_audit",
    "ALTER TABLE drill_audit DISABLE TRIGGER ALL",
    "DROP TABLE drill_audit",
    "CREATE TABLE drill_mine (id int)",
    "SET ROLE iam_owner",
)
NO_RIGHT = re.compile("permission denied|must be owner")
# $1 is the connection and $2 the address. Every row gets its own session. A line of
# the log is the time in milliseconds and the row that the server confirmed; the log is
# there from the start, so an empty one means that no row got through.
WRITER = r"""
IFS= read -r PGPASSWORD; export PGPASSWORD PGCONNECT_TIMEOUT=2
rm -f "/tmp/$2".*
: > "/tmp/$2.log"
(
  n=0
  while [ ! -e "/tmp/$2.stop" ]; do
    n=$((n + 1))
    row="INSERT INTO drill_rollout VALUES ('$2', $n)"
    timeout 5 psql -XAtq -v ON_ERROR_STOP=1 "$1" -c "$row" 2> "/tmp/$2.last" \
      && echo "$(date +%s%3N) $n" >> "/tmp/$2.log"
    sleep 0.1
  done
  echo "$n" > "/tmp/$2.done"
) > /dev/null 2>&1 &
"""
STOP = """
touch "/tmp/$1.stop"
until [ -e "/tmp/$1.done" ]; do sleep 0.2; done
echo "tried $(cat "/tmp/$1.done")"
cat "/tmp/$1.log"
echo "last answer: $(cat "/tmp/$1.last")"
"""
# A writer that tried less proves nothing about a rollout.
MIN_TRIED = 20
# How the operator may replace the primary, and whether the archive hangs meanwhile.
ROLLOUTS = (
    ("rollout with restart", "restart", False),
    ("rollout with switchover", "switchover", False),
    ("rollout with switchover and a hanging archive", "switchover", True),
)
# Stops the archiver of the primary where it is, like an archive that never answers.
HANG = r"""
for file in /proc/[0-9]*/cmdline; do
  IFS= read -r -d "" title < "$file"
  if [[ "$title" == postgres:*archiver* ]]; then
    id="${file#/proc/}"
    kill -STOP "${id%/cmdline}" && echo stopped
  fi
done 2> /dev/null
"""
WAITING = "SELECT count(*) FROM pg_ls_archive_statusdir() WHERE name LIKE '%.ready'"
SETTINGS = (
    "data_checksums",
    "io_method",
    "server_version_num",
)


# ------------------------------------------------------------------------- setup


def homes(values: Mapping[str, Any]) -> dict[str, set[str]]:
    """Return per login the Secrets that may hold its password, as namespace/name."""
    found = {}
    for login in pd.logins(values):
        found[login.name] = {f"{SPACE}/{login.secret}"}
        copy = values["databases"][login.database].get("copy")
        if copy and not login.runtime:
            found[login.name].add(f"{login.space}/{copy['secret']}")
    return found


def owners(values: Mapping[str, Any]) -> dict[str, str]:
    """Return per namespace of a service the login that owns its database."""
    return {item.space: item.name for item in pd.logins(values) if not item.runtime}


def place(values: Mapping[str, Any], login: str) -> pd.Login:
    """Return the database and the namespace of a login."""
    return next(item for item in pd.logins(values) if item.name == login)


def sealed_values(run: Run, values: Mapping[str, Any], cert: Any) -> dict[str, Any]:
    """Return the sealed passwords as an overlay of the values of the add-on."""

    def seal(where: str, name: str) -> str:
        space, _, secret = where.partition("/")
        return pse.seal(cert, space, secret, run.tokens[name].encode())

    databases: dict[str, dict[str, Any]] = {}
    for login in pd.logins(values):
        entry = databases.setdefault(login.database, {})
        for where in homes(values)[login.name]:
            sealed = {"encryptedPassword": seal(where, login.name)}
            if login.runtime:
                entry["runtime"] = sealed
            elif where == f"{SPACE}/{login.secret}":
                entry |= sealed
            else:
                entry["copy"] = sealed
    # A backup needs an object store and keys, which this cluster does not have.
    return {
        "cluster": {"enabled": True},
        "backup": {"enabled": False},
        "databases": databases,
    }


def render(run: Run, addon: str, overlay: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Render an add-on with ``overlay`` and give every object its namespace."""
    file = run.cfg.work / f"{addon}-values.json"
    file.write_text(json.dumps(overlay), encoding="utf-8")
    text = pt.render_enabled_addon(
        run.cfg.repo, addon, ENV, run.helm, run.deps.runner, [file]
    )
    found = []
    for item in pt._objects(pt._yaml().safe_load_all(text)):
        if item["kind"] not in CLUSTER_KINDS:
            item["metadata"].setdefault("namespace", addon)
        found.append(item)
    return found


def server_apply(run: Run, items: Sequence[Mapping[str, Any]]) -> None:
    """Apply objects on the server; the CRDs are too large for the other way."""
    data = {"apiVersion": "v1", "kind": "List", "items": list(items)}
    run.kube.run(*pt.APPLY, "-f", "-", input_text=json.dumps(data))


def wait_ready(run: Run, space: str, *objects: str, condition: str) -> None:
    """Wait for a condition; an object that does not exist yet is asked for again."""
    deadline = run.now() + run.kube.timeout
    argv = ("wait", "-n", space, f"--for={condition}", *objects)
    run.kube.retry(*argv, deadline=deadline)


def client_pod(
    space: str, image: str, name: str = CLIENT, labelled: bool = True
) -> dict[str, Any]:
    """Return a pod of a service with psql, which waits for commands."""
    context = {
        "runAsNonRoot": True,
        "runAsUser": 26,
        "runAsGroup": 26,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    container = {
        "name": "client",
        "image": image,
        "command": ["sleep", "86400"],
        "securityContext": pme.RESTRICTED,
        "volumeMounts": [{"name": "tmp", "mountPath": "/tmp"}],  # nosec B108
    }
    spec = {
        "automountServiceAccountToken": False,
        "terminationGracePeriodSeconds": 0,
        "securityContext": context,
        "containers": [container],
        "volumes": [{"name": "tmp", "emptyDir": {}}],
    }
    labels = {"vilna.io/egress-databases": "true"} if labelled else {}
    meta = {"name": name, "namespace": space, "labels": labels}
    return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": spec}


def install(run: Run, values: Mapping[str, Any]) -> dict[str, Any]:
    """Install both add-ons and the clients, and return the sealed overlay."""
    for login in pd.logins(values):
        run.tokens[login.name] = secrets.token_hex(24)
    for name in (SPACE, SEALER, STRANGER, *sorted(owners(values))):
        run.apply(pme.namespace(name, {}))
    cert = install_sealer(run, values)
    overlay = sealed_values(run, values, cert)
    install_databases(run, values, render(run, SPACE, overlay))
    install_clients(run, values)
    return overlay


def install_clients(run: Run, values: Mapping[str, Any]) -> None:
    """Start a client per service and two strangers; wait until the clients get in."""
    image = values["cluster"]["image"]
    reference = f"{image['repository']}:{image['tag']}@{image['digest']}"
    spaces = sorted(owners(values))
    pods = [client_pod(space, reference) for space in (*spaces, STRANGER)]
    pods.append(client_pod(spaces[0], reference, UNLABELLED, labelled=False))
    run.apply(*pods)
    for pod in pods:
        meta = pod["metadata"]
        what = f"pod/{meta['name']}"
        wait_ready(run, meta["namespace"], what, condition="condition=Ready")
    for login in owners(values).values():
        own = place(values, login).database
        # The network plugin admits a new pod some seconds after its start.
        for address in ADDRESSES:

            def enters(target: str = connection(login, address, own)) -> bool:
                return client(run, values, login, PSQL, target, "SELECT 1")[0]

            wait_for(run, f"the first connection of {login} to {address}", enters, 60)


def install_sealer(run: Run, values: Mapping[str, Any]) -> Any:
    """Install Sealed Secrets with a throwaway key and return its certificate."""
    key, cert = keys.new_sealing()
    run.apply(pse._key_object(key, cert))
    places = set().union(*homes(values).values())
    watched = sorted({where.split("/")[0] for where in places})
    overlay = {SEALER: {"additionalNamespaces": watched}}
    server_apply(run, render(run, SEALER, overlay))
    controller = f"deployment/{pse.CONTROLLER}"
    wait_ready(run, SEALER, controller, condition="condition=Available")
    return cert


def retired(entry: Mapping[str, Any]) -> list[str]:
    """Return the old logins of a service, which nobody may use."""
    return entry.get("retired") or []


def install_databases(
    run: Run, values: Mapping[str, Any], items: Sequence[Mapping[str, Any]]
) -> None:
    """Install the operator, then the cluster, and wait for every login and database."""
    server_apply(run, [item for item in items if item["apiVersion"] != CNPG])
    operator = "deployment/cnpg-controller-manager"
    wait_ready(run, SPACE, operator, condition="condition=Available")
    start = run.now()
    last = ""

    def admitted() -> bool:
        # The operator writes its certificate into the webhooks after its start.
        nonlocal last
        try:
            server_apply(run, [item for item in items if item["apiVersion"] == CNPG])
        except pt.ToolError as error:
            last = str(error)
            return False
        return True

    try:
        wait_for(run, "the admission of the cluster", admitted, 120)
    except pt.E2EError as error:
        raise pt.E2EError(f"{error}: {last}") from error
    wait_ready(run, SPACE, "cluster.postgresql.cnpg.io/pg", condition="condition=Ready")
    old = [name for entry in values["databases"].values() for name in retired(entry)]
    roles = [login.name for login in pd.logins(values)] + old
    for what in (
        *(f"databaserole.{CNPG_GROUP}/{name.replace('_', '-')}" for name in roles),
        *(f"database.{CNPG_GROUP}/{name}" for name in values["databases"]),
    ):
        wait_ready(run, SPACE, what, condition="jsonpath={.status.applied}=true")
    wait_ready(run, SPACE, f"deployment/{POOLER}", condition="condition=Available")
    run.record("start", seconds=round(run.now() - start, 1))


# ----------------------------------------------------------------------- clients


def connection(login: str, address: str, database: str, tls: str = "require") -> str:
    """Return the connection string of a login, without its password."""
    host = f"{address}.{SPACE}.svc"
    return f"host={host} port=5432 user={login} dbname={database} sslmode={tls}"


def client(
    run: Run, values: Mapping[str, Any], login: str, script: str, *args: str
) -> tuple[bool, str]:
    """Run a script in the pod of the service that owns ``login``.

    The password goes in on stdin, so neither an argument nor an error shows it.
    """
    space = place(values, login).space
    argv = ("exec", "-i", "-n", space, CLIENT, "--", "bash", "-c", script, "drill")
    return run.attempt(*argv, *args, input_text=f"{run.tokens[login]}\n")


def superuser(run: Run, sql: str) -> str:
    """Ask the primary over its local socket."""
    argv = ("exec", "-n", SPACE, "pg-1", "-c", "postgres", "--")
    return run.kube.run(*argv, "psql", "-XAtq", "-c", sql).strip()


# ------------------------------------------------------------------------ drills


def settings_drill(
    run: Run, values: Mapping[str, Any], overlay: dict[str, Any]
) -> None:
    """S25.1: the settings of the running server, and no floating tag."""
    found = {name: superuser(run, f"SHOW {name}") for name in SETTINGS}
    major = int(found["server_version_num"]) // 10000
    buffers = int(
        superuser(run, "SELECT pg_size_bytes(current_setting('shared_buffers'))")
    )
    limit = pd.mebibytes(values["cluster"]["resources"]["limits"]["memory"]) * 1024**2
    share = buffers / limit
    run.record("settings", **found, shared_buffers_share=share)
    expect(major >= pd.MIN_MAJOR, f"PostgreSQL {major} is too old")
    expect(found["data_checksums"] == "on", "data checksums are off")
    expect(found["io_method"] == "worker", f"io_method is {found['io_method']}")
    expect(share == 0.25, f"shared_buffers is {share:.0%} of the memory limit")
    for tag in FLOATING_TAGS:
        cluster = {**overlay["cluster"], "image": {"tag": tag}}
        try:
            render(run, SPACE, {**overlay, "cluster": cluster})
        except pt.ToolError as error:
            expect(tag in str(error), f"{tag} was refused for another reason: {error}")
        else:
            raise pt.E2EError(f"the chart renders the floating tag {tag}")
    run.record("floating tags", refused=list(FLOATING_TAGS))


def secret_values(run: Run) -> dict[str, dict[str, bytes]]:
    """Return the content of every Secret of the cluster by namespace/name."""
    found = {}
    for item in run.kube.json("get", "secrets", "--all-namespaces")["items"]:
        where = f"{item['metadata']['namespace']}/{item['metadata']['name']}"
        data = item.get("data") or {}
        found[where] = {key: base64.b64decode(value) for key, value in data.items()}
    return found


def secrets_drill(
    run: Run, values: Mapping[str, Any], _overlay: dict[str, Any]
) -> None:
    """S2.3, S25.2: every password is where the values say, and nowhere else."""
    content = secret_values(run)
    places = {}
    for name, expected in homes(values).items():
        token = run.tokens[name].encode()
        got = {
            where
            for where, data in content.items()
            if any(token in value for value in data.values())
        }
        places[name] = sorted(got)
        wrong = f"the password of {name} is in {sorted(got)}, not in {sorted(expected)}"
        expect(got == expected, wrong)
    superusers = [
        where
        for where, data in content.items()
        if data.get("username") == b"postgres" or where.endswith("-superuser")
    ]
    expect(not superusers, f"Secrets of a superuser: {superusers}")
    run.record("secrets", **places)


def forbidden(
    values: Mapping[str, Any], login: pd.Login, address: str
) -> list[tuple[str, str, str, str]]:
    """Return what a login must not reach: user, database, sslmode and the refusal."""
    mine = login.database
    others = [name for name in values["databases"] if name != mine]
    foreign = [item for item in pd.logins(values) if item.name != login.name]
    old = retired(values["databases"][mine])
    return [
        *(
            (login.name, name, "require", REFUSED)
            for name in (*others, *SHARED_DATABASES)
        ),
        *((item.name, item.database, "require", WRONG_LOGIN) for item in foreign),
        *((name, mine, "require", RETIRED[address]) for name in old),
        (login.name, mine, "disable", WITHOUT_TLS[address]),
    ]


def isolation_drill(
    run: Run, values: Mapping[str, Any], _overlay: dict[str, Any]
) -> None:
    """S2.3, S25.2: a login gets into its own database and into no other one."""
    sql = "SELECT current_user || ' in ' || current_database()"
    for item in pd.logins(values):
        login, refused = item.name, 0
        for address in ADDRESSES:
            target = connection(login, address, item.database)
            done, text = client(run, values, login, PSQL, target, sql)
            expect(
                done and text.strip() == f"{login} in {item.database}",
                f"{login} does not reach its own database on {address}: {text}",
            )
            cases = forbidden(values, item, address)
            for user, database, tls, reason in cases:
                target = connection(user, address, database, tls)
                done, text = client(run, values, login, PSQL, target, sql)
                expect(
                    not done and reason in text,
                    f"{login} was not refused as {user} in {database} on {address}"
                    f" with sslmode={tls}: {text}",
                )
            refused += len(cases)
        run.record("isolation", login=login, own=len(ADDRESSES), refused=refused)


def network_drill(
    run: Run, values: Mapping[str, Any], _overlay: dict[str, Any]
) -> None:
    """S2.3: with a right password, a pod that the policies do not name gets nowhere."""
    space, login = min(owners(values).items())
    for address in ADDRESSES:
        target = connection(login, address, place(values, login).database)
        for where, pod in ((STRANGER, CLIENT), (space, UNLABELLED)):
            argv = ("exec", "-i", "-n", where, pod, "--", "bash", "-c", PSQL, "drill")
            password = f"{run.tokens[login]}\n"
            done, text = run.attempt(*argv, target, "SELECT 1", input_text=password)
            expect(
                not done and UNREACHABLE.search(text) is not None,
                f"{where}/{pod} was not kept away from {address}: {text}",
            )
        # The refusals mean something only while the address answers a client.
        done, text = client(run, values, login, PSQL, target, "SELECT 1")
        expect(done, f"{address} does not answer {login} any more: {text}")
    run.record("network", refused=2 * len(ADDRESSES))


def session_facts(run: Run, values: Mapping[str, Any], address: str) -> dict[str, bool]:
    """Take a lock and listen as the gateway, and say what of a session it had."""
    target, direct = (connection(RUNTIME, host, GATEWAY) for host in (address, DIRECT))
    lock = str(secrets.randbelow(2**31))
    done, text = client(run, values, RUNTIME, SESSION, target, direct, lock)
    expect(done, f"the session on {address} failed: {text}")
    facts = dict(re.findall(r"^(first|second|after|end)=(\w+)$", text, re.MULTILINE))
    expect(facts.get("first") == "true", f"no lock on {address}: {text}")
    expect("end" in facts, f"the session on {address} ended early: {text}")
    return {
        "lock_excludes_others": facts.get("second") == "f",
        "lock_ends_with_the_session": facts.get("after") == "t",
        "notification_arrives": 'notification "drill"' in text,
    }


def session_drill(
    run: Run, values: Mapping[str, Any], _overlay: dict[str, Any]
) -> None:
    """S25.3: the same test passes on the direct address and fails on the Pooler."""
    facts = session_facts(run, values, DIRECT)
    run.record("session", address=DIRECT, **facts)
    expect(all(facts.values()), f"the gateway has no session on {DIRECT}: {facts}")
    facts = session_facts(run, values, POOLER)
    run.record("session", address=POOLER, **facts)
    lost = ("lock_ends_with_the_session", "notification_arrives")
    expect(
        not any(facts[name] for name in lost),
        f"{POOLER} keeps a session, so it is not in transaction mode: {facts}",
    )


def pooler_config(run: Run, pod: str) -> dict[str, str]:
    """Return the settings that the running PgBouncer reports."""
    script = "psql -XAtq -h /controller/run -U pgbouncer pgbouncer -c 'SHOW CONFIG'"
    text = run.kube.run("exec", "-n", SPACE, pod, "--", "sh", "-c", script)
    rows = (line.split("|") for line in text.splitlines() if "|" in line)
    return {row[0]: row[1] for row in rows}


def pooler_drill(run: Run, values: Mapping[str, Any], _overlay: dict[str, Any]) -> None:
    """S25.3: the version, the settings and more clients than server connections."""
    selector = f"cnpg.io/poolerName={POOLER}"
    pods = run.kube.json("get", "pods", "-n", SPACE, "-l", selector)["items"]
    expect(bool(pods), "the Pooler has no pod")
    wanted = values["pooler"]["parameters"]
    for pod in (item["metadata"]["name"] for item in pods):
        text = run.kube.run("exec", "-n", SPACE, pod, "--", "pgbouncer", "--version")
        found = re.search(r"PgBouncer (\d+)\.(\d+)", text)
        version = (int(found[1]), int(found[2])) if found else (0, 0)
        expect(version >= MIN_PGBOUNCER, f"PgBouncer is too old: {text}")
        config = pooler_config(run, pod)
        mode = config.get("pool_mode")
        expect(mode == "transaction", f"the Pooler is in {mode} mode")
        expect(
            config.get("max_prepared_statements", "0") != "0", "no prepared statements"
        )
        differ = {
            name: config.get(name)
            for name, value in wanted.items()
            if not set(value.split(",")) <= set(re.split(r",\s*", config.get(name, "")))
        }
        expect(not differ, f"settings differ from the values: {differ}")
        run.record("pooler", version=".".join(map(str, version)), settings=len(wanted))
    size = int(wanted["default_pool_size"]) + int(wanted["reserve_pool_size"])
    clients = len(pods) * size + 15
    # In session mode the clients above the pool would wait longer than the Pooler lets
    # them, because the others keep their connection while they sleep.
    pause = int(wanted["query_wait_timeout"]) + 2
    database = next(
        name for name, entry in values["databases"].items() if entry["pooled"]
    )
    login = values["databases"][database].get("owner") or database
    target = connection(login, POOLER, database)
    done, text = client(run, values, login, BENCH, target, str(pause), str(clients))
    whole = f"number of transactions actually processed: {2 * clients}/{2 * clients}"
    expect(done and whole in text, f"{clients} clients do not share the pool: {text}")
    run.record("pool shared", clients=clients, server_connections_at_most=size)


def rights_drill(run: Run, values: Mapping[str, Any], _overlay: dict[str, Any]) -> None:
    """S16.8: the service of the gateway cannot change what only its owner may."""
    owner, runtime = (connection(name, DIRECT, GATEWAY) for name in (OWNER, RUNTIME))
    done, text = client(run, values, OWNER, PSQL, owner, OWNED)
    expect(done, f"{OWNER} cannot make its tables: {text}")
    for sql in ALLOWED:
        done, text = client(run, values, RUNTIME, PSQL, runtime, sql)
        expect(done, f"{RUNTIME} cannot do its work, {sql}: {text}")
    for sql in DENIED:
        done, text = client(run, values, RUNTIME, PSQL, runtime, sql)
        refused = not done and NO_RIGHT.search(text) is not None
        expect(refused, f"{RUNTIME} was not refused, {sql}: {text}")
    run.record("rights", allowed=len(ALLOWED), refused=len(DENIED))


def running(run: Run) -> dict[str, str]:
    """Return what a restart or a new volume of the cluster would change."""
    found = {"start": superuser(run, "SELECT pg_postmaster_start_time()")}
    argv = ("get", "pods,pvc", "-n", SPACE, "-l", "cnpg.io/cluster=pg")
    for item in run.kube.json(*argv)["items"]:
        meta = item["metadata"]
        if meta["labels"].get("cnpg.io/podRole") != "pooler":
            found[f"{item['kind']}/{meta['name']}"] = meta["uid"]
    return found


def hand_over(run: Run) -> str:
    """Put a new certificate where the Job of the add-on would, and return its CA."""
    hosts = [f"{address}.{SPACE}.svc" for address in ADDRESSES]
    files = pld.certificate(DIRECT, hosts)
    secret = {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "kubernetes.io/tls",
        "metadata": {
            "name": CERTIFICATE,
            "namespace": SPACE,
            "labels": {"cnpg.io/reload": "true"},
        },
        "stringData": files,
    }
    run.apply(secret)
    return files["ca.crt"]


def verified(run: Run, values: Mapping[str, Any], address: str, ca: str) -> bool:
    """Whether a client that checks name and authority gets in."""
    login = min(owners(values).values())
    own = place(values, login).database
    target = connection(login, address, own, "verify-full")
    return client(run, values, login, VERIFY, target, "SELECT 1", ca)[0]


def certificate_drill(
    run: Run, values: Mapping[str, Any], overlay: dict[str, Any]
) -> None:
    """S25.3: the certificate of the private CA goes on and is renewed in place."""
    before = running(run)
    first = hand_over(run)
    expect(not verified(run, values, DIRECT, first), "the certificate is on already")
    cluster = {**overlay["cluster"], "certificate": {"enabled": True}}
    items = render(run, SPACE, {**overlay, "cluster": cluster})
    # The operator loads the certificate first; the Pooler starts again with it.
    for kind in ("Cluster", "Pooler"):
        server_apply(run, [item for item in items if item["kind"] == kind])
    for address in ADDRESSES:

        def trusted(where: str = address) -> bool:
            return verified(run, values, where, first)

        wait_for(run, f"the certificate on {address}", trusted, 120)
    second = hand_over(run)
    wait_for(
        run,
        "the renewed certificate",
        lambda: verified(run, values, DIRECT, second),
        120,
    )
    expect(not verified(run, values, DIRECT, first), "the old authority still works")
    after = running(run)
    expect(before == after, f"the cluster restarted: {before} became {after}")
    run.record("certificate", unchanged=len(after))


def three_instances(run: Run, overlay: dict[str, Any]) -> dict[str, Any]:
    """Return the cluster ``pg`` with the instances of prod, without its backup."""
    what = ("get", "cluster.postgresql.cnpg.io", "pg", "-n", SPACE)
    certified = "certificates" in run.kube.json(*what)["spec"]
    cluster = {**overlay["cluster"], "certificate": {"enabled": certified}}
    cluster |= {"instances": 3, "synchronousStandbys": 1, "antiAffinity": "required"}
    # The chart gives no standbys without a backup, so it is taken out only here.
    pair = dict.fromkeys(("crt", "key"), "unused")
    sealed = dict.fromkeys(("id", "secret", "sse-key"), "unused")
    endpoint = "https://drill.invalid"
    more = {
        "cluster": cluster,
        "backup": {"endpoint": endpoint, "encryptedCredentials": sealed},
        "plugin": {"encryptedTls": {"server": pair, "client": pair}},
    }
    items = render(run, SPACE, {**overlay, **more})
    found = next(item for item in items if item["kind"] == "Cluster")
    del found["spec"]["plugins"]
    return found


def unlimited(cluster: Mapping[str, Any]) -> dict[str, Any]:
    """Return the cluster as it was before the limit of the CPU and the spread."""
    found: dict[str, Any] = json.loads(json.dumps(cluster))
    del found["spec"]["topologySpreadConstraints"]
    del found["spec"]["resources"]["limits"]["cpu"]
    return found


def replace_cluster(run: Run, cluster: Mapping[str, Any], method: str) -> float:
    """Apply the cluster and return the seconds until every instance is a new one."""
    spec: dict[str, Any] = {**cluster["spec"], "primaryUpdateMethod": method}
    count, limit = int(spec["instances"]), spec["resources"]["limits"].get("cpu")
    start = run.now()
    server_apply(run, [{**cluster, "spec": spec}])

    def rolled() -> bool:
        argv = ("-n", SPACE, "-l", "cnpg.io/cluster=pg,cnpg.io/podRole=instance")
        limits = [
            container["resources"].get("limits", {}).get("cpu")
            for pod in run.kube.json("get", "pods", *argv)["items"]
            for container in pod["spec"]["containers"]
            if container["name"] == "postgres"
        ]
        what = ("get", "cluster.postgresql.cnpg.io", "pg", "-n", SPACE)
        status = run.kube.json(*what)["status"]
        healthy = status["phase"] == "Cluster in healthy state"
        ready = status.get("readyInstances") == count
        return healthy and ready and limits == [limit] * count

    wait_for(run, f"the rollout with {method}", rolled, run.kube.timeout)
    return round(run.now() - start, 1)


def written_rows(
    run: Run, values: Mapping[str, Any], login: str, address: str
) -> dict[str, Any]:
    """Stop a writer and compare its log with the rows that are there."""
    done, text = client(run, values, login, STOP, address)
    expect(done, f"the writer on {address} did not end: {text}")
    lines = re.findall(r"^(\d+) (\d+)$", text, re.MULTILINE)
    found = re.search(r"^tried (\d+)$", text, re.MULTILINE)
    tried = int(found[1]) if found else 0
    few = f"the writer on {address} tried only {tried} rows: {text[-1500:]}"
    expect(tried >= MIN_TRIED, few)
    none = f"none of {tried} rows got through on {address}: {text[-1500:]}"
    expect(len(lines) > 1, none)
    target = connection(login, DIRECT, place(values, login).database)
    sql = "SELECT address || ' has ' || id FROM drill_rollout"
    done, rows = client(run, values, login, PSQL, target, sql)
    expect(done, f"cannot read the rows of {address}: {rows}")
    kept = set(re.findall(rf"^{address} has (\d+)$", rows, re.MULTILINE))
    times = [int(time) for time, _row in lines]
    pauses = [after - before for before, after in zip(times, times[1:])]
    return {
        "acknowledged": len(lines),
        "failed": tried - len(lines),
        "lost": len({row for _time, row in lines} - kept),
        "longest_pause": max(pauses) / 1000,
    }


def restart_pooler(run: Run) -> None:
    """Start the Pooler again.

    ``certificate`` gave the servers another authority. A running Pooler keeps the one
    of its start and refuses them. In prod a renewed certificate has the same authority.
    """
    selector = ("-l", f"cnpg.io/poolerName={POOLER}")
    run.kube.run("delete", "pod", "-n", SPACE, *selector)
    wait_ready(run, SPACE, f"deployment/{POOLER}", condition="condition=Available")


def start_writer(run: Run, values: Mapping[str, Any], login: str, address: str) -> None:
    """Write rows in the background once the address lets the login in."""
    target = connection(login, address, place(values, login).database)

    def enters() -> bool:
        return client(run, values, login, PSQL, target, "SELECT 1")[0]

    wait_for(run, f"a connection to {address} before the rollout", enters, 60)
    done, text = client(run, values, login, WRITER, target, address)
    expect(done, f"the writer on {address} did not start: {text}")


def instance_sql(run: Run, pod: str, sql: str) -> str:
    """Ask one instance over its local socket."""
    argv = ("exec", "-n", SPACE, pod, "-c", "postgres", "--")
    return run.kube.run(*argv, "psql", "-XAtq", "-c", sql).strip()


def hang_archive(run: Run) -> str:
    """Let the archive of the primary hang with one segment, and return its pod."""
    argv = ("-n", SPACE, "-l", "cnpg.io/cluster=pg,cnpg.io/instanceRole=primary")
    pod = str(run.kube.json("get", "pods", *argv)["items"][0]["metadata"]["name"])
    inside = ("exec", "-n", SPACE, pod, "-c", "postgres", "--", "bash", "-c", HANG)
    expect(run.kube.run(*inside).strip() == "stopped", f"{pod} has no archiver")
    instance_sql(run, pod, "SELECT pg_switch_wal()")
    waiting = int(instance_sql(run, pod, WAITING))
    expect(waiting > 0, f"no segment waits for the archive in {pod}")
    return pod


def judge_hanging(run: Run, pod: str, delay: int, facts: Mapping[str, Any]) -> None:
    """The old primary holds the writes back for its delay, and sends the rest later."""
    pause = facts["longest_pause"]
    expect(pause > delay, f"the archive did not hang, the pause was {pause} s")
    expect(pause < 2 * delay, f"nobody could write for {pause} s, with {delay} s set")
    left = int(instance_sql(run, pod, WAITING))
    expect(left == 0, f"{left} segments of {pod} never reached the archive")


def rollout_drill(run: Run, values: Mapping[str, Any], overlay: dict[str, Any]) -> None:
    """New limits restart three instances while a service writes on both addresses."""
    login = min(owners(values).values())
    own = place(values, login).database
    cluster = three_instances(run, overlay)
    target = connection(login, DIRECT, own)
    table = "CREATE TABLE drill_rollout (address text, id int)"
    done, text = client(run, values, login, PSQL, target, table)
    expect(done, f"{login} cannot make its table: {text}")
    restart_pooler(run)
    for name, method, hangs in ROLLOUTS:
        replace_cluster(run, unlimited(cluster), method)
        for address in ADDRESSES:
            start_writer(run, values, login, address)
        run.deps.sleep(10.0)
        old = hang_archive(run) if hangs else ""
        seconds = replace_cluster(run, cluster, method)
        run.deps.sleep(5.0)
        for address in ADDRESSES:
            facts = written_rows(run, values, login, address)
            run.record(name, address=address, seconds=seconds, **facts)
            expect(facts["lost"] == 0, f"{address} lost rows, {name}: {facts}")
            if hangs:
                judge_hanging(run, old, cluster["spec"]["switchoverDelay"], facts)
        clean = (PSQL, connection(login, DIRECT, own), "TRUNCATE drill_rollout")
        done, text = client(run, values, login, *clean)
        expect(done, f"cannot empty the table: {text}")


Drill = Callable[[Run, Mapping[str, Any], dict[str, Any]], None]
DRILLS: tuple[tuple[str, Drill], ...] = (
    ("settings", settings_drill),
    ("isolation", isolation_drill),
    ("network", network_drill),
    ("session", session_drill),
    ("pooler", pooler_drill),
    ("rights", rights_drill),
    ("certificate", certificate_drill),
    # Three instances from here on.
    ("rollout", rollout_drill),
    # Last, so that it also sees what the other drills and the operator left behind.
    ("secrets", secrets_drill),
)


def run_drills(run: Run, only: Sequence[str] = ()) -> None:
    """Install everything and run the drills; one run shows every fault."""
    values = pd.load(run.cfg.repo, ENV)
    overlay = install(run, values)
    problems = []
    for name, drill in DRILLS:
        if only and name not in only:
            continue
        try:
            drill(run, values, overlay)
        except (pt.E2EError, pt.ToolError) as error:
            problems.append(f"{name}: {error}")
    expect(not problems, "; ".join(problems))


def write_evidence(run: Run, passed: bool, only: Sequence[str]) -> None:
    """Write the results and which drills were chosen; they hold no password."""
    folder = run.cfg.repo / ARTIFACT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    chosen = [name for name, _drill in DRILLS if not only or name in only]
    data = {"passed": passed, "drills": chosen, "results": run.evidence}
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    (folder / "evidence.json").write_text(text, encoding="utf-8")


def diagnose(run: Run) -> None:
    """Print states and logs after a failure; none of them holds a password."""
    kinds = "pods,clusters.postgresql.cnpg.io,databases.postgresql.cnpg.io"
    kinds += ",databaseroles.postgresql.cnpg.io,sealedsecrets,events"
    for argv in (
        ("get", "pods", "--all-namespaces", "-o", "wide"),
        ("get", kinds, "-n", SPACE),
        ("logs", "-n", SPACE, "deployment/cnpg-controller-manager", "--tail=40"),
        ("logs", "-n", SEALER, f"deployment/{pse.CONTROLLER}", "--tail=20"),
    ):
        print(run.attempt(*argv)[1], flush=True)


def execute(cfg: pt.E2EConfig, deps: pt.Deps, only: Sequence[str]) -> None:
    """Create the cluster, run the drills and delete the cluster again."""
    state = pt.E2EState()
    (cfg.repo / ARTIFACT_DIR / "evidence.json").unlink(missing_ok=True)
    try:
        state.tools = pt._install_tools(cfg, deps)
        pme.create_cluster(cfg, deps, state, "")
        kubeconfig = str(cfg.kubeconfig)
        kube = pt.Kube(state.tools["kubectl"], kubeconfig, deps.runner, cfg.timeout)
        kube = replace(kube, sleep=deps.sleep, monotonic=deps.monotonic)
        run = Run(cfg, deps, kube, state.tools["helm"])
        try:
            run_drills(run, only)
        except Exception as error:
            # Printed here, because an error of the cleanup would replace it.
            print(f"the drills failed: {error}", file=sys.stderr, flush=True)
            diagnose(run)
            write_evidence(run, False, only)
            raise
        write_evidence(run, True, only)
    finally:
        clean_up(cfg, deps, state)


def clean_up(cfg: pt.E2EConfig, deps: pt.Deps, state: pt.E2EState) -> None:
    """Delete the cluster and the work directory, or say where they are."""
    if cfg.keep:
        print(f"kept: cluster {cfg.name}, work directory {cfg.work}", flush=True)
        return
    try:
        if state.cluster_started:
            argv = [state.tools["k3d"], "cluster", "delete", cfg.name]
            pt._call(deps.runner, argv, timeout=180)
    finally:
        shutil.rmtree(cfg.work, ignore_errors=True)


def main(argv: Sequence[str] | None = None, deps: pt.Deps | None = None) -> int:
    """Run the CLI; side effects are injectable for tests."""
    parser = argparse.ArgumentParser(prog="platform_databases_e2e")
    parser.add_argument("--root", default=str(pt.DEFAULT_ROOT))
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    names = [name for name, _drill in DRILLS]
    parser.add_argument("--only", action="append", choices=names, default=[])
    args = parser.parse_args(argv)
    deps = deps or pt.Deps()
    name = deps.run_name().replace("ptree", "pgdrill")
    work = deps.workdir(name)
    repo = Path(args.root).resolve()
    cfg = pt.E2EConfig(repo, "k3d", name, work, args.keep, args.timeout)
    try:
        execute(cfg, deps, args.only)
    except (pt.E2EError, pt.ToolError, pt.UsageError) as exc:
        print(f"databases e2e failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
