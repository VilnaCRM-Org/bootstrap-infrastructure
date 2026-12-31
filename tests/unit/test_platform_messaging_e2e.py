"""Unit tests of the messaging drills with a scripted cluster (E5, E27).

``Cluster`` answers every command from a list of rules, the newest first. So a test
starts from a run in which everything works and changes one answer.
"""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
me = importlib.import_module("platform_messaging_e2e")
pt = importlib.import_module("platform_tree")

Answer = str | int | Callable[[str], str | int]
JOB_SPEC = {
    "containers": [{"image": "k@sha256:1", "command": ["x"], "env": [{"value": "u"}]}],
    "serviceAccountName": "kafka-provision",
    "volumes": [
        {"name": "bin"},
        {"name": "grants"},
        {"name": "declaration"},
        {"name": "users", "secret": {"secretName": "kafka-user-user-service"}},
        {"name": "admin"},
        {"name": "tls", "secret": {"secretName": "kafka-tls", "items": []}},
        {"name": "tmp"},
    ],
}
NODES = "a h:6379@16379,valkey-history-0 myself,master - 0-16383\nb slave a"


METRICS = "#\nredis_up 1\nredis_memory_max_bytes 1e+08"

# The SealedSecret of the logins with its mark, beside an object without one.
SEALED = """\
{"apiVersion": "v1", "kind": "Service", "metadata": {"name": "valkey"}}
---
{"apiVersion": "b/v1", "kind": "SealedSecret", "metadata": {"name": "valkey-acl"},
 "spec": {"template": {"data": {"_sealed": "0123"}}}}
"""


def rendered_job(command: str) -> str:
    """Return what the library chart renders in the namespace of Kafka."""
    service = re.findall(r"template (\S+)", command)[0]
    name = f"provision-{service}"
    job = f"{name}-0123456789"
    items: list[dict[str, Any]] = [
        {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name}},
        {"apiVersion": "b/v1", "kind": "SealedSecret", "metadata": {"name": "s"}},
        {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": job, "annotations": {"hook": "Sync"}},
            "spec": {"template": {"spec": JOB_SPEC}},
        },
    ]
    return "\n---\n".join(json.dumps(item) for item in items)


def rendered_policies(_command: str) -> str:
    """Return two policies, of which the drills install one."""
    names = (me.POLICY, "vilna-other")
    items = [
        {"apiVersion": "a/v1", "kind": "P", "metadata": {"name": name}}
        for name in names
    ]
    return "\n---\n".join(json.dumps(item) for item in items)


def metadata(time: int, kind: str, **data: Any) -> str:
    """Return a record as kafka-dump-log.sh prints it."""
    record = f"payload: {json.dumps({'type': kind, 'version': 0, 'data': data})}"
    if kind == "LeaderChange":
        record = f"LeaderChange: {json.dumps(data)}"
    head = f"| offset: 7 CreateTime: {time} keySize: -1 valueSize: 47 sequence: -1"
    return f"{head} headerKeys: [] {record}\n"


CHANGE = "PARTITION_CHANGE_RECORD"
# The pause starts at 5000 and takes 2.4 seconds.
LEADERS = (
    metadata(100, "TOPIC_RECORD", name=me.STREAM, topicId="a")
    + metadata(100, "TOPIC_RECORD", name="other", topicId="b")
    + metadata(4500, CHANGE, partitionId=0, topicId="a", leader=-1)
    + metadata(6000, "LeaderChange", version=0, leaderId=2)
    + metadata(7100, CHANGE, partitionId=0, topicId="b", leader=2)
    + metadata(7200, CHANGE, partitionId=0, topicId="a", leader=2)
    + metadata(90000, CHANGE, partitionId=0, topicId="a", leader=0)
)


class Cluster:
    """Answers commands and keeps the clock."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.error = f"denied by {me.POLICY}"
        self.clock = 0.0
        self.jobs: dict[str, int] = {}
        self.killed = ""
        self.outbox = iter(("7\n", "7\n"))
        self.rules: list[tuple[str, Answer]] = [
            (r"--reset-offsets", "GROUP TOPIC\nnotification-history iam.events.v1 0 0"),
            (r"openssl .*-keyout (\S+)", self.write_files),
            (r"openssl x509", self.write_files),
            (r"k3d kubeconfig write", self.write_files),
            (r"helm template admission-policies", rendered_policies),
            (r"helm template \S*-service", rendered_job),
            (r"get job .*-o json", self.job),
            (r"logs -n kafka job/provision-\S+-[0-9a-f]{10}$", self.job_log),
            (r"--dry-run=server", self.admission),
            (r"get pod -n \S+ kafka-[12]$", 1),
            (r"get pod -n .*-o json", self.pod),
            (r"get pods -n kafka -o json", self.pods("kafka-0", "kafka-client")),
            (r"get pods -n valkey -o json", self.pods("valkey-0", "valkey-sentinel-0")),
            (r"exec -n kafka deployment/kafka-exporter", self.exporter),
            (r"logs -n valkey job/exporter-user-2", "valkey-0: no change\n" * 4),
            (r"logs -n valkey job/gateway-login-sync-1", "valkey-0: changed\n" * 5),
            (r"logs -n valkey job/gateway-login-sync-2", "valkey-0: no change\n" * 5),
            (r"helm template valkey ", SEALED),
            (r"--user api-gateway-service ping", self.gateway_ping),
            (r"-n observability vmagent .*:9121/scrape", METRICS),
            (r"valkey-client .*valkey-exporter\.valkey\.svc", 1),
            (r"memory.current", str(300 * 1024**2)),
            (r"no-label .*nc -z|9095", 1),
            (r"counts", "counts 6000 0 1 0"),
            (r"kafka-dump-log", LEADERS),
            (r"grep producer_send_success", "lines 6000 pause 2400 at 5000\n"),
            (r"rollout\.done\); awk", "tried 9\nlines 7 pause 3 at 5000\nkept 5 2\n"),
            (r"wc -l", lambda _c: next(self.outbox)),
            (r"grep '\^event-'", "\n".join(f"event-{n}" for n in range(10))),
            (r"must-fail", "org.apache.kafka.common.errors.TimeoutException: x"),
            (
                r"properties acks=all.*anonymous|/client/anonymous",
                "WARN Bootstrap broker kafka:9093 (id: -1) disconnected",
            ),
            (r"/client/wrong", "SaslAuthenticationException: failed"),
            (r"echo 'x' \|.*iam-control", me.DENIED),
            (r"iam\.events\.v1.*/client/user-service", me.DENIED),
            (r"/client/user-service.*iam\.events\.v1", me.DENIED),
            (r"--group notification-history.*", me.DENIED),
            (r"cluster failover takeover", "OK"),
            (r"get-master-addr-by-name", self.primary),
        ]
        self.rules += self.valkey_rules()

    def valkey_rules(self) -> list[tuple[str, Answer]]:
        """Return the answers of the two stores."""
        return [
            (r"cli -h \S+ ping", "Error: Connection reset by peer"),
            (r"--group iam-control-user-events", "own\nTimeoutException"),
            (r"--user \S+ get \w+:own$", "NOPERM keys"),
            (r"--tls --cacert /client/ca.crt get x", "NOAUTH Authentication required."),
            (r"user-service get rl:|user-service set cs:", "NOPERM keys"),
            (r"gateway-service get us:|1 us:drill", "NOPERM keys"),
            (
                r"(scan 0|keys '\*'|flushall|config get '\*'|acl list|on bcast)$",
                "NOPERM",
            ),
            (r"valkey-client .*user notification-service get us:drill", "WRONGPASS"),
            (r"valkey-history-0.*user user-service", "WRONGPASS"),
            (r"incr |zadd |eval ", "1"),
            (r"get us:kept|get nh:\{drill\}:kept", "1"),
            (r"valkey-history-\d.* info replication", "slave0:ip=x,state=online"),
            (r"info replication", "role:slave\nslave0:ip=x,state=online"),
            (r"zcard ", "10"),
            (r"exists ", "0"),
            (r"cluster nodes", NODES),
            (r"valkey-cli .* set ", "OK"),
        ]

    def gateway_ping(self, _command: str) -> str:
        """Refuse the login until a Job has set it."""
        ran = any(
            "logs -n valkey job/gateway-login-sync" in call for call in self.calls
        )
        return "PONG" if ran else "WRONGPASS"

    def write_files(self, command: str) -> str:
        """Write what a tool would have written."""
        for path in re.findall(r"(?:-keyout|-out|--output) (\S+)", command):
            Path(path).write_text("throwaway\n", encoding="utf-8")
        return ""

    def job(self, command: str) -> str:
        """Fail for the three declarations that must be refused, the runs 3 to 5."""
        done = self.jobs.get("user-service", 0) in (2, 3, 4) and "user" in command
        return json.dumps({"status": {"failed" if done else "succeeded": 1}})

    def job_log(self, command: str) -> str:
        """Report changes the first time and none the second time."""
        name = command.rpartition("provision-")[2][:-11]
        self.jobs[name] = count = self.jobs.get(name, 0) + 1
        if name == "user-service" and count in (3, 4, 5):
            return "problem: x\nnothing was changed\n"
        return f"checked\nchanges: {3 if count == 1 else int(count in (6, 7))}\n"

    def admission(self, command: str) -> str | int:
        """Admit the objects that the drill tries first."""
        count = self.jobs["dry"] = self.jobs.get("dry", 0) + 1
        assert "--- input" in command
        admitted = 3 + len(me.platform_objects()) + len(me.unseal_objects())
        return "" if count <= admitted else 1

    def pod(self, _command: str) -> str:
        """Return a pod that is ready."""
        ready = [{"type": "Ready", "status": "True"}]
        return json.dumps({"metadata": {}, "status": {"conditions": ready}})

    def pods(self, *names: str) -> str:
        """Return a list of pods."""
        return json.dumps({"items": [{"metadata": {"name": name}} for name in names]})

    def exporter(self, _command: str) -> str:
        """Report a missing replica while the last command left two brokers."""
        scales = [call for call in self.calls if "scale" in call]
        missing = int(bool(scales) and scales[-1].endswith("=2"))
        name = "kafka_topic_partition_under_replicated_partition"
        return f'# TYPE {name} gauge\n{name}{{partition="0",topic="a.b"}} {missing}\n'

    def primary(self, _command: str) -> str:
        """Name the primary; after a kill it is the other pod."""
        killed = any("delete pod -n valkey valkey-0" in call for call in self.calls)
        return f"valkey-{1 if killed else 0}.valkey.svc.cluster.local\n6379"

    def add(self, pattern: str, answer: Answer) -> None:
        """Change one answer."""
        self.rules.insert(0, (pattern, answer))

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        input_text: str | None = None,
        env: Any = None,
    ) -> subprocess.CompletedProcess[str]:
        """Stand in for ``platform_tree._run``."""
        assert timeout > 0
        command = " ".join([Path(argv[0]).name, *argv[1:]])
        command = re.sub(r"--kubeconfig \S+ ", "", command)
        self.calls.append(command)
        text = command + (f"\n--- input\n{input_text}" if input_text else "")
        for pattern, answer in self.rules:
            if re.search(pattern, text if "--dry-run" in command else command):
                value = answer(text) if callable(answer) else answer
                code, out = (value, "") if isinstance(value, int) else (0, value)
                error = self.error if code else ""
                return subprocess.CompletedProcess(list(argv), code, out, error)
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    def sleep(self, seconds: float) -> None:
        """Let time pass."""
        self.clock += seconds


@pytest.fixture
def cluster() -> Cluster:
    return Cluster()


@pytest.fixture
def deps(cluster: Cluster, tmp_path: Path) -> Any:
    work = tmp_path / "work"
    work.mkdir()
    return pt.Deps(
        runner=cluster.run,
        sleep=cluster.sleep,
        monotonic=lambda: cluster.clock,
        free_port=lambda _host: 6550,
        run_name=lambda: "ptree-1",
        workdir=lambda _name: work,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Return a repository with the files that the drills read."""
    root = tmp_path / "repo"
    for name in ("platform", "charts", "tests/charts", "tests/fixtures/platform"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).symlink_to(ROOT / name)
    return root


@pytest.fixture
def run(cluster: Cluster, deps: Any, repo: Path, tmp_path: Path) -> Any:
    cfg = pt.E2EConfig(repo, "k3d", "msg-1", tmp_path / "work", False, 60)
    kube = pt.Kube("kubectl", None, cluster.run, 60, deps.sleep, deps.monotonic)
    found = me.Run(cfg, deps, kube, "helm")
    found.tokens = dict.fromkeys([*me.VALKEY_USERS], "p" * 40)
    return found


def evidence(repo: Path) -> dict[str, Any]:
    text = (repo / me.ARTIFACT_DIR / "evidence.json").read_text(encoding="utf-8")
    result: dict[str, Any] = json.loads(text)
    return result


def test_all_drills_pass_and_the_cluster_is_deleted(
    cluster: Cluster, deps: Any, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert me.main(["--root", str(repo)], deps) == 0
    data = evidence(repo)
    assert data["passed"] is True
    names = [item["drill"] for item in data["results"]]
    assert names[0] == "start" and names[-1] == "everything lost"
    assert {"admission", "kafka isolation", "memory", "history promoted"} <= set(names)
    memory = next(item for item in data["results"] if item["drill"] == "memory")
    assert memory["mebibytes"]["kafka-0"] == 300
    assert "kafka-client" not in memory["mebibytes"]
    assert cluster.calls[-1] == "k3d cluster delete msg-1"
    assert not deps.workdir("").exists()
    assert not any("vilna-other" in call for call in cluster.calls)
    assert "PRIVATE" not in capsys.readouterr().out


def test_a_failed_drill_leaves_evidence_and_no_cluster(
    cluster: Cluster, deps: Any, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cluster.add("counts", "counts 6000 1 0 0")
    assert me.main(["--root", str(repo), "--only", "broker"], deps) == 1
    assert "acknowledged messages are lost" in capsys.readouterr().err
    assert evidence(repo)["passed"] is False
    assert "k3d cluster delete msg-1" in cluster.calls
    # The topic must exist first, although nobody asked for that drill.
    assert any("job/provision-user-service" in call for call in cluster.calls)
    assert not any("must-fail" in call for call in cluster.calls)


def test_one_run_shows_the_faults_of_every_drill(
    cluster: Cluster, deps: Any, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cluster.add("counts", "counts 6000 1 0 0")
    cluster.add(r"get us:kept", "")
    cluster.add(r"scale .*--replicas=1", 1)
    assert me.main(["--root", str(repo)], deps) == 1
    error = capsys.readouterr().err
    assert "broker: " in error and "failover: the key is gone" in error
    # A command that fails is reported beside the others, not instead of them.
    assert "quorum: " in error
    names = [item["drill"] for item in evidence(repo)["results"]]
    assert names[-1] == "everything lost" and "one broker crashes" not in names


def test_without_the_topics_the_drills_stop(
    cluster: Cluster, deps: Any, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cluster.add(r"logs -n kafka", "changes: 1\n")
    assert me.main(["--root", str(repo)], deps) == 1
    assert "provision: " in capsys.readouterr().err
    assert [item["drill"] for item in evidence(repo)["results"]] == ["start"]


@pytest.mark.parametrize("answer", ["kafka_brokers 3\n", 1])
def test_metrics_without_a_topic_fail(cluster: Cluster, run: Any, answer: Any) -> None:
    cluster.add(r"exec -n kafka deployment/kafka-exporter", answer)
    with pytest.raises(pt.E2EError, match="the metrics"):
        me.metrics_drill(run)


def test_metrics_that_hide_a_lost_broker_fail(cluster: Cluster, run: Any) -> None:
    healthy = cluster.exporter("")
    cluster.add(r"exec -n kafka deployment/kafka-exporter", healthy)
    with pytest.raises(pt.E2EError, match="missing replicas"):
        me.metrics_drill(run)
    # The drills after it get their third broker back.
    scaled = [call for call in cluster.calls if "statefulset/kafka --replicas" in call]
    assert scaled[-1].endswith("--replicas=3")


@pytest.mark.parametrize(
    ("pattern", "answer", "problem"),
    [
        (r"job/exporter-user-2", "valkey-0: changed\n", "the second run changed"),
        (
            r"vmagent .*/scrape.*valkey-history-1",
            '\nredis_exporter_last_scrape_error{err="dial"} 1\nredis_up 0\n',
            "history-1: redis_up 1 is missing: .*dial",
        ),
        (
            r"vmagent .*/scrape.*valkey-0.*\|\| true",
            "wget: download timed out\n",
            "valkey-0: redis_up 1 is missing: .*timed out",
        ),
        (
            r"valkey-client .*valkey-exporter\.",
            "metrics",
            "a service reads the metrics",
        ),
    ],
)
def test_metrics_of_valkey_that_are_wrong_fail(
    cluster: Cluster, run: Any, pattern: str, answer: str, problem: str
) -> None:
    cluster.add(pattern, answer)
    with pytest.raises(pt.E2EError, match=problem):
        me.valkey_metrics_drill(run)


@pytest.mark.parametrize(
    ("pattern", "answer", "problem"),
    [
        (r"gateway-service ping", "PONG", "valkey-0: the login is still there"),
        (r"gateway-service ping", "WRONGPASS", "valkey-0: the login does not work"),
        (r"job/gateway-login-sync-1", "valkey-0: changed\n", "the first run"),
        (r"job/gateway-login-sync-2", "valkey-0: changed\n" * 5, "the second run"),
    ],
)
def test_a_login_of_the_gateway_that_is_wrong_fails(
    cluster: Cluster, run: Any, pattern: str, answer: str, problem: str
) -> None:
    cluster.add(pattern, answer)
    with pytest.raises(pt.E2EError, match=problem):
        me.valkey_login_drill(run)


def test_no_scheduled_run_gives_the_login_back_first(
    cluster: Cluster, run: Any
) -> None:
    active = iter(('[{"name":"gateway-login-sync-29974846"}]', "", ""))
    cluster.add(r"get cronjob -n valkey gateway-login-sync", lambda _c: next(active))
    me.valkey_login_drill(run)
    calls = cluster.calls
    steps = [
        next(i for i, call in enumerate(calls) if text in call)
        for text in (
            'gateway-login-sync -p {"spec": {"suspend": true}}',
            "acl deluser",
            "--from=cronjob/gateway-login-sync",
            'gateway-login-sync -p {"spec": {"suspend": false}}',
        )
    ]
    assert steps == sorted(steps)
    asked = [i for i, call in enumerate(calls) if "status.active" in call]
    assert len(asked) == 3
    assert asked[1] < steps[1]


def test_the_login_of_the_gateway_waits_for_the_mark(
    cluster: Cluster, run: Any
) -> None:
    me.valkey_login_drill(run)
    patch = next(call for call in cluster.calls if "patch secret" in call)
    assert patch.endswith('valkey-acl -p {"stringData": {"_sealed": "0123"}}')
    removed = [call for call in cluster.calls if "acl deluser" in call]
    assert len(removed) == 5
    assert all(call.endswith("deluser api-gateway-service") for call in removed)


@pytest.mark.parametrize("answer", ["", f"{me.NO_ANSWER} 143"])
def test_a_failed_quorum_drill_gives_the_brokers_back(
    cluster: Cluster, run: Any, answer: str
) -> None:
    cluster.add(r"must-fail", answer)
    with pytest.raises(pt.E2EError, match="one broker"):
        me.quorum_drill(run)
    scaled = [call for call in cluster.calls if "statefulset/kafka --replicas" in call]
    assert [call[-1] for call in scaled] == ["1", "3"]


def test_the_refused_write_needs_no_producer_id(cluster: Cluster, run: Any) -> None:
    me.quorum_drill(run)
    plain = [call for call in cluster.calls if "enable.idempotence=false" in call]
    assert len(plain) == 1 and "must-fail" in plain[0] and "acks=all" in plain[0]


def test_keep_leaves_the_cluster(cluster: Cluster, deps: Any, repo: Path) -> None:
    argv = ["--root", str(repo), "--keep", "--only", "memory", "--network", "own"]
    assert me.main(argv, deps) == 0
    assert any("cluster create" in c and "--network own" in c for c in cluster.calls)
    assert not any("cluster delete" in call for call in cluster.calls)
    assert deps.workdir("").exists()


def test_without_tools_there_is_no_cluster_to_delete(
    cluster: Cluster, deps: Any, repo: Path
) -> None:
    cluster.add("install-tools", 1)
    assert me.main(["--root", str(repo)], deps) == 1
    assert not any("cluster" in call for call in cluster.calls)


def test_a_setting_that_stays_after_its_removal_fails(
    cluster: Cluster, run: Any
) -> None:
    real = cluster.job_log
    cluster.add("logs -n kafka", lambda c: real(c).replace("changes: 1", "changes: 0"))
    with pytest.raises(pt.E2EError, match="a setting removed and set again"):
        me.provision_drill(run, me.stage_consumer(run))


def test_a_wait_ends(run: Any) -> None:
    with pytest.raises(pt.E2EError, match="x did not happen within 3 seconds"):
        me.wait_for(run, "x", lambda: False, 3)


def test_a_log_without_a_result_has_no_changes() -> None:
    assert me.changes("problem: x\nnothing was changed\n") == -1


FAILURES = [
    ("provision", r"get job .*-o json", '{"status": {"failed": 1}}', "failed: "),
    ("provision", r"logs -n kafka", "changes: 1\n", r"changes \[1, 1\]"),
    ("policy", r"--dry-run=server", "", "the policy admits: the grants"),
    ("isolation", r"'own'", "AuthorizationException", "own topic failed"),
    ("isolation", r"'own'", "TimeoutException", "own topic failed"),
    ("isolation", r"'own'", f"{me.NO_ANSWER} 143", "own topic failed"),
    ("isolation", r"user-events", "TimeoutException", "read shows no message"),
    ("isolation", r"/client/anonymous", "TimeoutException", "no login was not"),
    ("isolation", r"/client/wrong", "", "a wrong password was not refused"),
    ("valkey-isolation", r"core-service set cs:own", "", "core-service cannot write"),
    ("valkey-isolation", r"core-service get us:own", "1", "reads us:own of user"),
    ("isolation", r"kafka-client .*svc 9093", 1, "port of the clients is closed"),
    ("isolation", r"no-label ", "", "lets a pod through: no label"),
    ("valkey-isolation", r"set us:drill", "ERR", "user-service: set us:drill 1"),
    ("valkey-isolation", r"flushall", "OK", "flushall was not refused"),
    ("valkey-isolation", r"cluster.local ping", "PONG", "without TLS works"),
    ("valkey-isolation", r"ca.crt get x", "", "without a login works"),
    ("broker", r"nohup", 1, "the producer did not start"),
    ("broker", r"counts", "", "no counts"),
    ("kafka-rollout", r"rollout\.pid\)", 1, "the producer ended too early"),
    ("kafka-rollout", r"grep producer_send_success", "", "no pause"),
    ("kafka-rollout", r"kafka-dump-log", 1, "cannot read the changes of the leaders"),
    ("kafka-rollout", r"counts", "counts 9 0 0 1", "messages failed during the"),
    ("valkey-rollout", r"nohup|while ", 1, "the writer of the cache did not start"),
    ("valkey-rollout", r"\); awk", "", "the writer of the cache has no result"),
    (
        *("valkey-rollout", r"-client .*\); awk"),
        *("tried 9\nlines 0 pause 0 at 5000\nkept 0", "the cache took no key"),
    ),
    (
        *("valkey-rollout", r"notification-service valkey-client .*\); awk"),
        *(
            "tried 9\nlines 9 pause 0 at 5000\nkept 8",
            "the history lost keys in the rollout",
        ),
    ),
    ("broker", r"counts", "counts 0 0 0 0", "nothing was written"),
    ("quorum", r"must-fail", "", "with one broker succeeded"),
    ("quorum", r"must-fail", f"{me.NO_ANSWER} 143", "for another reason"),
    ("quorum", r"must-fail", "SaslAuthenticationException", "for another reason"),
    ("quorum", r"echo 'back'", f"{me.NO_ANSWER} 143", "the next write did not happen"),
    ("failover", r"set us:kept", "READONLY", "cannot write"),
    ("failover", r"get us:kept", "", "the key is gone"),
    ("history", r"printf 'event", "TimeoutException", "cannot write the events"),
    ("history", r"history\.valkey.* zcard", "0", "0 of 10 events are kept"),
    ("history", r"history-0\.valkey.* zcard", "0", "a restart lost the history"),
    ("history", r"exists nh:{drill}:z", "1", "the history is not empty"),
    ("history", r"exists nh:{drill}:w", "1", "the read mark came back"),
    ("history", r" -c .* set nh:{drill}:w", "MOVED 1 x", "cannot write the read mark"),
    ("promotion", r" -c .* set nh:{drill}:kept", "MOVED 1 x", "cannot write to the"),
    ("history", r"--reset-offsets", "Error: x", "the offsets were not reset"),
    ("promotion", r"takeover", "ERR", "the promotion failed"),
    ("promotion", r"get nh:{drill}:kept", "", "has lost a key"),
]


@pytest.mark.parametrize(("drill", "pattern", "answer", "message"), FAILURES)
def test_a_drill_fails_when_a_client_sees_the_wrong_thing(
    cluster: Cluster, run: Any, drill: str, pattern: str, answer: Any, message: str
) -> None:
    cluster.add(pattern, answer)
    chart = me.stage_consumer(run)
    with pytest.raises(pt.E2EError, match=message):
        dict(me.DRILLS)[drill](run, chart)


def test_a_refusal_must_say_that_nothing_was_changed(
    cluster: Cluster, run: Any
) -> None:
    cluster.jobs["user-service"] = -3
    counts = iter((3, 0, 3, 0, 3, 0, 0))
    cluster.add("logs -n kafka", lambda _c: f"changes: {next(counts)}\n")
    chart = me.stage_consumer(run)
    with pytest.raises(pt.E2EError, match="fewer partitions: not refused"):
        me.provision_drill(run, chart)


def test_the_drills_wait_until_the_replica_has_the_data(
    cluster: Cluster, run: Any
) -> None:
    nodes = iter(("a myself,master - 0-16383",))
    states = iter(("slave0:ip=x,state=wait_bgsave", "slave0:ip=x,state=online"))
    cluster.add(r"cluster nodes", lambda _c: next(nodes, NODES))
    cluster.add(r"info replication", lambda _c: next(states))
    me.wait_history(run)
    assert next(states, None) is None


def test_a_history_that_comes_back_short_fails(cluster: Cluster, run: Any) -> None:
    counts = iter((10, 9))
    kept = iter((10, 10, 9))
    cluster.add(
        r"grep '\^event-'",
        lambda _c: "\n".join(f"event-{n}" for n in range(next(counts))),
    )
    cluster.add(r" zcard ", lambda _c: str(next(kept)))
    with pytest.raises(pt.E2EError, match="10 events before, 9 after"):
        me.history_drill(run)


@pytest.mark.parametrize(
    ("pattern", "answer", "message"),
    [
        (r"get job .*-o json", '{"status": {"failed": 1}}', "failed after the loss"),
        (r"cat /tmp/outbox \|", "TimeoutException", "the replay failed"),
        (r"user-service-check", "3", "7 messages before, 3 after"),
    ],
)
def test_a_restore_that_is_not_complete_fails(
    cluster: Cluster, run: Any, pattern: str, answer: str, message: str
) -> None:
    cluster.add(pattern, answer)
    with pytest.raises(pt.E2EError, match=message):
        me.restore_drill(run, me.stage_consumer(run))


def test_the_drills_do_not_wait_for_a_pod_that_has_ended(
    cluster: Cluster, deps: Any, repo: Path
) -> None:
    """tls-copy runs every ten minutes; its finished pod would never be Ready again."""
    cluster.add(r"wait pod --all", 1)
    assert me.main(["--root", str(repo)], deps) == 0
    waits = [call for call in cluster.calls if " wait pod " in call]
    assert len(waits) == 2 + len(me.VALKEY_USERS)
    assert all("-l !batch.kubernetes.io/job-name " in call for call in waits)
    # Without its user the exporter is never Ready, so the Job comes before the waits.
    made = next(n for n, c in enumerate(cluster.calls) if "create job -n kafka" in c)
    assert "rollout status -n kafka statefulset/kafka" in cluster.calls[made - 1]
    assert made < cluster.calls.index(waits[0])


def test_a_failed_job_of_the_exporter_user_names_the_cause(
    cluster: Cluster, run: Any
) -> None:
    cluster.add(r"get job -n kafka kafka-exporter-user ", '{"status": {"failed": 1}}')
    cluster.add(r"logs -n kafka job/kafka-exporter-user", "no broker answers")
    with pytest.raises(pt.E2EError, match="was not made: no broker answers"):
        me.make_exporter_user(run)


def test_no_sealed_secret_of_prod_reaches_the_cluster(
    cluster: Cluster, run: Any
) -> None:
    """Prod has real sealed values, and the cluster of the drills cannot open them."""
    applied: list[str] = []

    def store(command: str) -> str:
        name = re.findall(r"template (\S+)", command)[0]
        sealed = {"encryptedData": {"password": "AgB" + "x" * 700}}
        items = [
            {"kind": "SealedSecret", "metadata": {"name": name}, "spec": sealed},
            {"kind": "StatefulSet", "metadata": {"name": name}},
        ]
        return "\n---\n".join(json.dumps({"apiVersion": "v1", **i}) for i in items)

    def keep(command: str) -> str:
        applied.append(command)
        return ""

    cluster.add(r"helm template (kafka|valkey) ", store)
    cluster.add(r"^kubectl apply -f -$", keep)
    me.install_addons(run)
    me.restore_drill(run, me.stage_consumer(run))
    sent = [text for text in applied if '"StatefulSet"' in text]
    assert [re.findall(r'"name": "(\w+)"', text) for text in sent] == [
        ["kafka"],
        ["valkey"],
        ["kafka"],
    ]
    assert not any("SealedSecret" in text or "AgBx" in text for text in applied)


def test_a_rollout_goes_from_no_limit_to_the_limits_of_the_chart(
    cluster: Cluster, run: Any
) -> None:
    pod = {
        "topologySpreadConstraints": [{"maxSkew": 1}],
        "containers": [{"resources": {"limits": {"cpu": "2", "memory": "1Gi"}}}],
    }
    store = {"kind": "StatefulSet", "spec": {"template": {"spec": pod}}}
    items = [store, {"kind": "Service", "spec": {}}]
    applied: list[Any] = []

    def keep(command: str) -> str:
        text = command.partition("--- input\n")[2]
        applied.append([json.loads(item) for item in text.split("\n---\n")])
        return ""

    cluster.add(r"helm template ", "\n---\n".join(json.dumps(item) for item in items))
    cluster.add(r"apply -f -", keep)
    me.kafka_rollout_drill(run)
    (before, service), after = applied
    assert before["spec"]["template"]["spec"] == {
        "containers": [{"resources": {"limits": {"memory": "1Gi"}}}]
    }
    assert after == [store, service] == items
    waits = [i for i, call in enumerate(cluster.calls) if "rollout status" in call]
    start, stop = (
        next(i for i, call in enumerate(cluster.calls) if text in call)
        for text in ("--max-messages -1", "kill $(cat")
    )
    assert waits[0] < start < waits[1] < stop
    assert run.evidence[0]["longest_pause"] == pytest.approx(2.4)
    # Not the other topic, and not what happened long before or after the pause.
    leaders = ["-0.5 partition 0: -1", "1.0 controller: 2", "2.2 partition 0: 2"]
    assert run.evidence[0]["leaders_around_it"] == leaders
    # A service repeats its writes, and the drill allows no failed one.
    assert "retries=2147483647" in cluster.calls[start]


def test_the_producer_of_a_crash_shows_each_write_to_repeat(
    cluster: Cluster, run: Any
) -> None:
    me.broker_drill(run)
    made = next(call for call in cluster.calls if "nohup" in call)
    assert "retries" not in made and "--max-messages 6000" in made


def test_a_pod_that_is_gone_or_ends_is_not_ready(cluster: Cluster, run: Any) -> None:
    assert me.pod_ready(run, "kafka", "kafka-1")
    ending = json.dumps({"metadata": {"deletionTimestamp": "now"}})
    for answer in (1, ending, '{"metadata": {}}'):
        cluster.add(r"get pod -n .*-o json", answer)
        assert not me.pod_ready(run, "kafka", "kafka-1")


def test_the_primary_of_the_history_may_be_the_second_pod(
    cluster: Cluster, run: Any
) -> None:
    cluster.add("cluster nodes", NODES.replace("history-0", "history-1"))
    me.promotion_drill(run)
    assert any("data-valkey-history-1" in call for call in cluster.calls)


def test_without_an_answer_of_sentinel_there_is_no_primary(
    cluster: Cluster, run: Any
) -> None:
    cluster.add("get-master-addr-by-name", "")
    assert me.primary(run) == ""


def test_a_failover_waits_until_sentinel_names_the_replica(
    cluster: Cluster, run: Any
) -> None:
    answers = iter(("valkey-0", "valkey-0", "", "valkey-1"))
    cluster.add("get-master-addr-by-name", lambda _c: next(answers))
    # A Sentinel that is late would lead to the old pod, which came back empty.
    cluster.add(r"-h valkey-0\..* get us:kept", "")
    me.failover_drill(run)
    assert run.evidence[0]["no_writes_seconds"] == 2.0


def test_a_failover_starts_only_when_the_replica_has_the_data(
    cluster: Cluster, run: Any
) -> None:
    states = iter(("role:master", "slave0:ip=x,state=online", "role:slave"))
    cluster.add(r"info replication", lambda _c: next(states))
    me.failover_drill(run)
    killed = next(i for i, c in enumerate(cluster.calls) if "delete pod" in c)
    asked = [i for i, c in enumerate(cluster.calls) if "info replication" in c]
    assert asked[1] < killed < asked[2]


def test_the_guide_has_the_command_that_the_drill_runs() -> None:
    guide = (ROOT / "docs/valkey.md").read_text(encoding="utf-8")
    assert f"kafka-0 -- bash -c '{me.REPLAY_HISTORY}'" in guide


# The answer of kubectl in run 52532907884, with a shorter command.
NOT_SENT = (
    "error: Internal error occurred: error sending request: Post"
    ' "https://172.18.0.3:10250/exec/notification-service/valkey-client/client'
    '?command=sh&error=1&output=1": EOF'
)


def test_a_command_that_never_reached_its_container_is_sent_again(
    cluster: Cluster, run: Any
) -> None:
    answers: Any = iter((1, ""))

    def lose_the_first(_command: str) -> Answer:
        cluster.error = NOT_SENT
        return next(answers)

    cluster.add(r"rollout\.stop", lose_the_first)
    me.start_writer(run, "history")
    sent = [call for call in cluster.calls if "rollout.stop" in call]
    assert len(sent) == 2
    assert sent[0] == sent[1]
    target = ["exec", "-n", "notification-service", "valkey-client"]
    lost = {"drill": "command not sent", "target": target, "number": 1}
    assert run.evidence == [lost]


def test_a_kubelet_that_stays_silent_is_no_refusal(cluster: Cluster, run: Any) -> None:
    def silent(_command: str) -> int:
        cluster.error = NOT_SENT
        return 1

    cluster.add(r" exec ", silent)
    with pytest.raises(pt.E2EError, match="took no command in 3 tries: .*EOF"):
        run.shell("user-service", "valkey-client", "true")
    assert len(cluster.calls) == me.SENDS


def test_an_answer_of_the_container_is_not_asked_for_again(
    cluster: Cluster, run: Any
) -> None:
    cluster.add(r" exec ", 1)
    assert run.shell("user-service", "valkey-client", "false")[0] is False
    assert len(cluster.calls) == 1
    assert run.evidence == []
