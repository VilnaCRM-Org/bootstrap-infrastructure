"""Lines of the programs of the platform, and the whole of what a reader sees of each.

``safe_lines.py`` sends them through the collector. Every line has the form of the
pinned release of its program. What stands for a name, an address or a statement is
invented and must not come out. ``None`` means that there is no record at all.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
import platform_log_own  # noqa: E402

ANY_ERROR = "error: *"
# An invented word that stands for a secret, and one of digits only.
WORD = "Zorblat7quimby"
NUMBER = "84738291650"
KEY = f"pg/base/{WORD}/data.tar"
KLOG = "1231 02:27:00.123456       1"
LOG4J = "[2026-12-31 02:27:00,123]"
CACHE = "1:X 31 Dec 2026 02:27:00.123"
SENTRY = "org.apache.kafka.common.network.Selector"


# The containers whose only line is a hostile one.
FIRST = "first-"
FIRST_EVERY = 23


class Line(NamedTuple):
    """One line, where it is written, and the fields that its record has besides."""

    namespace: str
    container: str
    text: str
    record: dict[str, Any] | None
    stream: str = "stderr"


def own(event: str, **more: Any) -> dict[str, Any]:
    """The record of a failure of our own scripts."""
    return {"level": "error", "event": event, **more}


def postgres(level: str, state: str, logger: str = "postgres") -> str:
    """A line of PostgreSQL, as the instance manager of CloudNativePG prints it."""
    record = {"error_severity": level, "sql_state_code": state, "user_name": WORD}
    record |= {"message": f'duplicate key "{WORD}"', "detail": f"Key ({WORD})", "a": 1}
    record |= {"query": f"insert into t values ('{WORD}')", "database_name": WORD}
    outer = {"level": "info", "logger": logger, "msg": "record", "record": record}
    return json.dumps(outer)


LINES = (
    # The case of 2026-12-31: one object or the whole run failed.
    Line(
        "backup-copy",
        "copy",
        f"error: {KEY}: GET on backups-pg failed: TimeoutError",
        own(ANY_ERROR, reason="* failed: *", exception="TimeoutError"),
    ),
    Line(
        "backup-copy",
        "copy",
        f"error: {KEY}: PUT on backups-pg-locked failed with HTTP 503 (SlowDown)",
        own(
            ANY_ERROR,
            reason="* failed with HTTP *",
            status=503,
            error_code="SlowDown",
        ),
    ),
    Line(
        "backup-copy",
        "copy",
        f"error: GET on {WORD} failed with HTTP 403 ({WORD})",
        own(ANY_ERROR, reason="* failed with HTTP *", status=403),
    ),
    Line(
        "backup-copy",
        "copy",
        "error: the run was stopped before its end",
        own("error: the run was stopped before its end"),
    ),
    Line(
        "backup-copy",
        "copy",
        "error: the run broke (KeyError)",
        own("error: the run broke (*)", exception="KeyError"),
    ),
    Line("backup-copy", "copy", "12 objects of backups-pg without a copy", None),
    Line("backup-copy", "copy", f"password {WORD}", None),
    # A script that dies without a line of its own.
    Line("backup-copy", "copy", "Traceback (most recent call last):", None),
    Line(
        "backup-copy",
        "copy",
        '  File "/app/r2_objects.py", line 207, in _send',
        {"level": "error", "source_file": "r2_objects.py", "source_line": 207},
    ),
    Line("backup-copy", "copy", f'  File "/app/{WORD}.py", line 207, in x', None),
    Line(
        "backup-copy",
        "copy",
        f"urllib.error.URLError: <urlopen error {WORD}>",
        {"level": "error", "exception": "URLError"},
    ),
    Line("backup-copy", "copy", f"{WORD}Error: {WORD}", None),
    Line(
        "databases",
        "standby-repair",
        f"standby-repair: GET /api/v1/{WORD}: status 403",
        own("standby-repair: *", reason="*: status *", status=403),
    ),
    # Each of these needs another action of the operator.
    *(
        Line(
            "databases",
            "standby-repair",
            f"standby-repair: {said.replace('*', WORD)}",
            own("standby-repair: *", reason=said),
        )
        for said in (
            "* is the primary",
            "* is not ready for * seconds only",
            "there is no Pod *",
        )
    ),
    Line(
        "databases",
        "verdict",
        "FAIL the scratch cluster was refused: status 403",
        own("FAIL *", reason="*: status *", status=403),
        "stdout",
    ),
    # No answer of the API.
    Line(
        "databases",
        "verdict",
        "FAIL the scratch cluster was refused: status 0",
        own("FAIL *", reason="*: status *"),
        "stdout",
    ),
    Line(
        "backup-copy",
        "copy",
        "error: the listing is not readable: its next page is missing",
        own(ANY_ERROR, reason="the listing is not readable"),
    ),
    Line(
        "databases",
        "tls-copy",
        f"tls-copy: GET /api/{WORD}: ConnectionRefusedError",
        own("tls-copy: *", exception="ConnectionRefusedError"),
    ),
    Line(
        "databases",
        "verdict",
        f"FAIL no restored cluster after 40 minutes: {WORD}",
        own("FAIL *", reason="no restored cluster after * minutes: *"),
        "stdout",
    ),
    Line("databases", "verdict", f"PASS {WORD}: 3 tables, 4 rows", None, "stdout"),
    Line(
        "databases",
        "check",
        f"FAIL: {WORD}: the restored copy cannot be read",
        own("FAIL: *: the restored copy cannot be read"),
        "stdout",
    ),
    Line(
        "kafka",
        "provision",
        f"cannot remove the ACL {WORD}, which is not declared",
        own("cannot remove the ACL *, which is not declared"),
    ),
    Line(
        "valkey",
        "gateway-login",
        "the newest SealedSecret is not open yet; nothing was changed",
        own("the newest SealedSecret is not open yet*"),
    ),
    Line(
        "release-report",
        "reporter",
        f"{WORD}: no report (Unclear: the API server answers 503)",
        own("*: no report (*: *)", status=503, exception="Unclear"),
    ),
    Line("release-report", "reporter", "user-service: written", None),
    Line(
        "backup-copy",
        "copy",
        f"error: {KEY}: PUT on backups-pg-locked failed: gaierror",
        own(ANY_ERROR, reason="* failed: *", exception="gaierror"),
    ),
    Line(
        "backup-copy",
        "copy",
        f"error: the key pair is not set: {WORD} and {WORD}",
        own(ANY_ERROR, reason="the key pair is not set: * and *"),
    ),
    # argparse repeats the arguments, so only the sentence of ours counts.
    Line("backup-copy", "copy", f"backup_copy.py: error: no {WORD}", None),
    Line(
        "backup-copy",
        "copy",
        "error: the command line is not valid",
        own("error: the command line is not valid"),
    ),
    Line(
        "databases",
        "verdict",
        f"FAIL {WORD}: public.{WORD} differs: 3 rows, the source has 4",
        own("FAIL *", reason="* differs: * rows, the source has *"),
        "stdout",
    ),
    Line(
        "databases",
        "verdict",
        f"FAIL {WORD}: public.{WORD} is missing",
        own("FAIL *", reason="* is missing"),
        "stdout",
    ),
    Line(
        "databases",
        "verdict",
        f"FAIL {WORD}: the source database cannot be read",
        own("FAIL *", reason="the source database cannot be read"),
        "stdout",
    ),
    Line(
        "flags",
        "relay-metrics",
        '  File "/app/refresh_metrics.py", line 41, in refreshed',
        {"level": "error", "source_file": "refresh_metrics.py", "source_line": 41},
    ),
    # A number of a program that is no service is not written.
    Line(
        "argocd",
        "server",
        json.dumps({"level": "error", "duration_ms": 412}),
        {"level": "error"},
        "stdout",
    ),
    # A sentence of ours means nothing where none of our scripts run.
    Line("argocd", "server", "error: the run broke (KeyError)", None),
    # PostgreSQL and the programs of CloudNativePG.
    Line(
        "databases",
        "postgres",
        postgres("ERROR", "23505"),
        {"level": "error", "component": "postgres", "sql_state": "23505"},
        "stdout",
    ),
    Line(
        "databases",
        "postgres",
        postgres("FATAL", "28P01"),
        {"level": "error", "component": "postgres", "sql_state": "28P01"},
        "stdout",
    ),
    Line(
        "databases",
        "postgres",
        postgres("ERROR", "ZX9QH"),
        {"level": "error", "component": "postgres"},
        "stdout",
    ),
    Line("databases", "postgres", postgres("LOG", "00000"), None, "stdout"),
    Line("databases", "postgres", postgres("LOG", "00000", "pgaudit"), None, "stdout"),
    Line("databases", "postgres", f"  values ('{WORD}')", None, "stdout"),
    Line(
        "databases",
        "pgbouncer",
        json.dumps(
            {
                "level": "info",
                "logger": "pgbouncer",
                "msg": "record",
                "record": {"level": "WARNING", "msg": f"C-0x1: {WORD}/{WORD}@10.0.0.1"},
            }
        ),
        {"level": "warn", "component": "pgbouncer"},
    ),
    Line(
        "databases",
        "manager",
        json.dumps(
            {
                "level": "error",
                "ts": "2026-12-31T02:27:00.1Z",
                "logger": "wal-archive",
                "msg": f"failed to run {WORD}",
                "error": WORD,
            }
        ),
        {"level": "error", "component": "wal-archive"},
    ),
    Line(
        "databases",
        "manager",
        json.dumps({"level": "error", "logger": WORD, "controller": "cluster"}),
        {"level": "error", "component": "cluster"},
    ),
    # Traefik: its own log, and never an access line.
    Line(
        "edge",
        "traefik",
        json.dumps(
            {
                "level": "error",
                "providerName": "kubernetesgateway",
                "error": WORD,
                "time": "2026-12-31T02:27:00Z",
                "message": f"Unable to load {WORD}",
            }
        ),
        {"level": "error", "component": "kubernetesgateway"},
        "stdout",
    ),
    Line(
        "edge",
        "traefik",
        json.dumps({"level": "error", "RequestHost": WORD, "DownstreamStatus": 502}),
        None,
        "stdout",
    ),
    Line(
        "edge",
        "traefik",
        json.dumps({"level": "error", "ClientAddr": WORD, "status": 502}),
        None,
        "stdout",
    ),
    Line(
        "cloudflared",
        "cloudflared",
        f'2026-12-31T02:27:00Z ERR Request failed error="{WORD}" connIndex=0',
        {"level": "error"},
    ),
    Line("cloudflared", "cloudflared", f"2026-12-31T02:27:00Z INF {WORD}", None),
    Line(
        "kafka",
        "kafka",
        f"{LOG4J} ERROR Closing socket for {WORD} ({SENTRY})",
        {"level": "error", "component": SENTRY},
        "stdout",
    ),
    Line(
        "kafka",
        "kafka",
        f"{LOG4J} WARN {WORD} (com.example.{WORD})",
        {"level": "warn", "unlisted": True},
        "stdout",
    ),
    Line("kafka", "kafka", f"{LOG4J} INFO {WORD} ({SENTRY})", None, "stdout"),
    Line("kafka", "kafka", f"\tat org.{WORD}.run(X.java:1)", None, "stdout"),
    Line(
        "valkey",
        "sentinel",
        f"{CACHE} # +sdown slave {WORD} 10.42.0.7 6379 @ valkey 10.42.0.6 6379",
        {"level": "warn", "event": "+sdown"},
        "stdout",
    ),
    Line("valkey", "valkey", f"{CACHE} # {WORD}", {"level": "warn"}, "stdout"),
    Line("valkey", "valkey", f"{CACHE} * {WORD}", None, "stdout"),
    # klog: cert-manager, metrics-server, kube-state-metrics, Argo CD.
    Line(
        "kube-system",
        "metrics-server",
        f'E{KLOG} reflector.go:205] "Failed to watch" err="{WORD}"',
        {"level": "error", "source_file": "reflector.go", "source_line": 205},
    ),
    Line(
        "cert-manager",
        "controller",
        f'E{KLOG} controller.go:157] "err" logger="cert-manager.orders" err="{WORD}"',
        {
            "level": "error",
            "component": "orders",
            "source_file": "controller.go",
            "source_line": 157,
        },
    ),
    Line(
        "observability",
        "kube-state-metrics",
        f"W{KLOG} zorblat_quimby.go:12] {WORD}",
        {"level": "warn", "unlisted": True},
    ),
    Line("cert-manager", "controller", f"I{KLOG} controller.go:1] {WORD}", None),
    # logfmt: Argo CD, Argo Rollouts, Alertmanager, the exporters, sealed-secrets.
    Line(
        "argocd",
        "application-controller",
        f'time="2026-12-31T02:27:00Z" level=error msg="{WORD}" application=argocd/x',
        {"level": "error"},
    ),
    Line(
        "argo-rollouts-crm",
        "argo-rollouts",
        f'time="2026-12-31T02:27:00Z" level=warning msg="{WORD}" rollout=crm',
        {"level": "warn"},
    ),
    Line(
        "argocd",
        "repo-server",
        json.dumps({"level": "error", "msg": WORD, "time": WORD, "grpc.code": WORD}),
        {"level": "error"},
    ),
    Line(
        "observability",
        "alertmanager",
        f"time=2026-12-31T02:27:00.123Z level=ERROR source=event.go:360 msg={WORD}",
        {"level": "error", "source_file": "event.go", "source_line": 360},
    ),
    Line(
        "sealed-secrets",
        "controller",
        f'time=2026-12-31T02:27:00.123Z level=ERROR msg="{WORD}" error="{WORD}"',
        {"level": "error"},
    ),
    Line("sealed-secrets", "controller", f"level=ERROR msg={WORD}", None),
    Line(
        "observability",
        "vmagent",
        f"2026-12-31T02:27:00.123Z\terror\tlib/promscrape/scrapework.go:387\t{WORD}",
        {"level": "error", "component": "lib/promscrape"},
    ),
    Line(
        "logs",
        "victoria-logs",
        "2026-12-31T02:27:00.123Z\twarn\tvendor/github.com/VictoriaMetrics/"
        f"VictoriaMetrics/lib/fs/fs.go:33\t{WORD}",
        {"level": "warn", "component": "lib/fs"},
    ),
    Line(
        "logs",
        "victoria-logs",
        f"2026-12-31T02:27:00.123Z\terror\tlib/zorblat/fs.go:33\t{WORD}",
        {"level": "error", "unlisted": True},
    ),
    Line(
        "kube-system",
        "coredns",
        f"[ERROR] plugin/errors: 2 {WORD}. A: read udp 10.42.0.2:53: i/o timeout",
        {"level": "error", "component": "plugin/errors"},
        "stdout",
    ),
    Line(
        "uptime-page",
        "proxy",
        f"2026/12/31 02:27:00 [error] 29#29: *1 {WORD}, client: 203.0.113.9",
        {"level": "error"},
    ),
    Line(
        "holding-page",
        "server",
        f"2026-12-31T02:27:00.123456Z ERROR static_web_server::x: {WORD}",
        {"level": "error", "module": "static_web_server"},
        "stdout",
    ),
    # A request that Cloudflare blocked has its own record, which no reader gets.
    Line(
        "logs",
        "edge-blocks",
        json.dumps({"time": WORD, "level": "error"}),
        None,
        "stdout",
    ),
    # A program that says no level.
    Line("cluster-view", "radar", f"{WORD} signed in", None),
)


def quiet() -> list[Line]:
    """What each script of ours writes to stdout when it succeeds, out of its source."""
    found = []
    for script in platform_log_own.scripts_of(ROOT):
        addon = script.relative_to(ROOT / "platform/addons").parts[0]
        # Its Job runs beside the databases.
        namespace = "databases" if addon == "restore-drill" else addon
        for text in sorted(platform_log_own.quiet_rows(script)):
            said = text.replace("*", WORD)
            found.append(Line(namespace, script.stem, said, None, "stdout"))
    return found


# The fixed texts of the brokers and of Valkey (`server` in names.csv), each as its
# program writes it, with made-up values in every place of a `*`: partitions, offsets,
# addresses, paths and users. The record names the row and nothing of the line.
PART = f"{WORD}-0"
ADDRESS = f"10.42.0.7:{NUMBER}"
FETCHER = "[ReplicaFetcher replicaId=1, leaderId=2, fetcherId=0] "
MANAGER = "[ReplicaManager broker=1] "
KAFKA_TEXTS = (
    (
        "Error in response for fetch request *",
        f"{FETCHER}Error in response for fetch request (type=FetchRequest, {WORD})",
    ),
    (
        "Error for partition * at offset *",
        f"{FETCHER}Error for partition {PART} at offset {NUMBER}",
    ),
    (
        "Error while processing data for partition *",
        f"{FETCHER}Error while processing data for partition {PART} at {NUMBER}",
    ),
    (
        "Unexpected error occurred during truncation for *",
        f"{FETCHER}Unexpected error occurred during truncation for {PART} at {NUMBER}",
    ),
    (
        "Reset fetch offset for partition * from * to current *",
        f"{FETCHER}Reset fetch offset for partition {PART} from {NUMBER} to current "
        f"leader's start offset {NUMBER}",
    ),
    (
        "Truncate fully and reset fetch offset for partition * from * to the *",
        f"{FETCHER}Truncate fully and reset fetch offset for partition {PART} from "
        f"{NUMBER} to the current local log start offset {NUMBER}",
    ),
    (
        "Failed to update ISR to * due to unexpected *. Retrying.",
        f"[Partition {PART} broker=1] Failed to update ISR to PendingExpandIsr({WORD}) "
        f"due to unexpected {WORD}. Retrying.",
    ),
    (
        "The replica state of replica ID:[*] doesn't exist in the leader node*",
        f"[Partition {PART} broker=1] The replica state of replica ID:[{NUMBER}] "
        f"doesn't exist in the leader node. It might because the topic {WORD} is gone.",
    ),
    (
        "Unable to bring up new local leader *",
        f"[Broker id=1] Unable to bring up new local leader {PART} with id {WORD}",
    ),
    (
        "Unable to start fetching *",
        f"[Broker id=1] Unable to start fetching {PART} from leader {ADDRESS}",
    ),
    (
        "Renouncing the leadership due to a metadata log event*",
        "[QuorumController id=1] Renouncing the leadership due to a metadata log "
        f"event. We were the leader at epoch {NUMBER}, {WORD}",
    ),
    (
        "Error processing append operation on partition *",
        f"{MANAGER}Error processing append operation on partition {PART}",
    ),
    (
        "Error processing fetch with max size * from *",
        f"{MANAGER}Error processing fetch with max size {NUMBER} from consumer "
        f"on partition {PART}: {WORD}",
    ),
    (
        "Error while writing to highwatermark file in directory *",
        f"{MANAGER}Error while writing to highwatermark file in directory /var/{WORD}",
    ),
    (
        "Stopping serving replicas in dir * with uuid * because the log directory has "
        "failed.",
        f"{MANAGER}Stopping serving replicas in dir /var/{WORD} with uuid {WORD} "
        "because the log directory has failed.",
    ),
    (
        "Unable to start acceptor for *",
        f"[SocketServer listenerType=BROKER, nodeId=1] Unable to start acceptor for "
        f"{WORD}://{ADDRESS}",
    ),
)
VALKEY_TEXTS = (
    ("PRIMARY timeout: no data nor PING received...", None),
    ("Timeout connecting to the PRIMARY...", None),
    ("Connection with primary lost", None),
    ("Primary did not reply to PSYNC, will try later", None),
    (
        "Asynchronous AOF fsync is taking too long (disk is busy?). *",
        "Asynchronous AOF fsync is taking too long (disk is busy?). Writing the AOF "
        f"buffer without waiting for fsync to complete, {WORD}",
    ),
    ("Can't save in background: fork: *", f"Can't save in background: fork: {WORD}"),
    ("Background saving error", None),
    ("Background AOF rewrite terminated with error", None),
    ("BGSAVE for replication failed", None),
    ("SYNC failed. BGSAVE child returned an error", None),
    ("Short read or OOM loading DB. Unrecoverable error, aborting now.", None),
    ("Fatal error loading the DB, check server logs. Exiting.", None),
    ("Over client maxmemory after evicting all evictable clients", None),
    (
        "Error accepting a client connection: *",
        f"Error accepting a client connection: {WORD} (addr={ADDRESS} "
        f"laddr={ADDRESS} user={WORD})",
    ),
)


def server_lines() -> list[Line]:
    """Each text, and texts that are close to one and are none."""
    broker = f"{LOG4J} ERROR"
    found = [
        Line(
            "kafka",
            "kafka",
            f"{broker} {said} ({SENTRY})",
            {"level": "error", "component": SENTRY, "event": name},
            "stdout",
        )
        for name, said in KAFKA_TEXTS
    ]
    found += [
        Line(
            "valkey",
            "valkey",
            f"{CACHE} # {said or name}",
            {"level": "warn", "event": name},
            "stdout",
        )
        for name, said in VALKEY_TEXTS
    ]
    # Other words, words in front, more words behind a whole text, and a container that
    # is no broker: none of them is named.
    other = {"level": "error", "component": SENTRY}
    found += [
        Line("kafka", "kafka", f"{broker} {said} ({SENTRY})", other, "stdout")
        for said in (
            f"Error in response for fetch requests {WORD}",
            f"{WORD} said Error for partition {PART} at offset {NUMBER}",
            f"Unable to start the acceptor for {ADDRESS}",
        )
    ]
    found.append(
        Line(
            "kafka",
            "kafka-exporter",
            f"{broker} Unable to start acceptor for {WORD} ({SENTRY})",
            other,
            "stdout",
        )
    )
    found += [
        Line("valkey", "valkey", f"{CACHE} # {said}", {"level": "warn"}, "stdout")
        for said in (
            f"Connection with primary lost, {WORD}",
            f"{WORD}: Background saving error",
            "Timeout connecting to the PRIMARY",
        )
    ]
    return found


LINES = (*LINES, *server_lines())


# The collector never reads its own log, and a tenant without a yes stays closed.
CLOSED = (
    Line("logs", "vector", f"2026-12-31T02:27:00.123456Z ERROR vector: {WORD}", None),
    Line("core-service", "app", json.dumps({"level": "error"}), None),
    Line("kafka-evil", "kafka", f"{LOG4J} ERROR {WORD} ({SENTRY})", None),
    Line("default", "copy", "error: the run broke (KeyError)", None),
    # As they are in prod. No success is a failure.
    Line(
        "databases",
        "tls-copy",
        "tls-copy: the certificate in databases/pg is up to date",
        None,
        "stdout",
    ),
    Line(
        "databases",
        "standby-repair",
        "standby-repair: nothing to do, all instances are ready",
        None,
        "stdout",
    ),
    *quiet(),
)


def hostile() -> list[Line]:
    """Each line above, for each of its words with a secret in the place of it.

    Then some of them again as the first line of a file, which goes another way.
    """
    found = []
    for line in LINES:
        for word in re.finditer(r"\w+", line.text, re.ASCII):
            for secret in (WORD, NUMBER):
                text = line.text[: word.start()] + secret + line.text[word.end() :]
                found.append(line._replace(text=text, record=None))
    starts = [
        line._replace(container=f"{FIRST}{number}")
        for number, line in enumerate(found[::FIRST_EVERY])
    ]
    return found + starts
