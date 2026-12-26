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


def rendered_job(command: str) -> str:
    """Return what the library chart renders in the namespace of Kafka."""
    service = re.findall(r"template (\S+)", command)[0]
    name = f"provision-{service}"
    items: list[dict[str, Any]] = [
        {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name}},
        {"apiVersion": "b/v1", "kind": "SealedSecret", "metadata": {"name": "s"}},
        {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": name, "annotations": {"hook": "Sync"}},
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


def rendered_monitoring(command: str) -> str:
    """Return a CRD for one add-on and an object for the other."""
    crds = "monitoring-crds" in command
    kind = "CustomResourceDefinition" if crds else "PrometheusRule"
    return json.dumps({"apiVersion": "a/v1", "kind": kind, "metadata": {"name": kind}})


class Cluster:
    """Answers commands and keeps the clock."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.clock = 0.0
        self.jobs: dict[str, int] = {}
        self.killed = ""
        self.outbox = iter(("7\n", "7\n"))
        self.brokers = 3
        self.rules: list[tuple[str, Answer]] = [
            (r"scale .*statefulset/kafka --replicas=(\d)", self.scale),
            (r"helm template (monitoring-crds|observability)", rendered_monitoring),
            (r"vmalert .*/api/v1/rules", self.vmalert_rules),
            (r"vmalert .*/api/v1/alerts", self.vmalert_alerts),
            (r"--reset-offsets", "GROUP TOPIC\nnotification-history iam.events.v1 0 0"),
            (r"openssl .*-keyout (\S+)", self.write_files),
            (r"openssl x509", self.write_files),
            (r"k3d kubeconfig write", self.write_files),
            (r"helm template admission-policies", rendered_policies),
            (r"helm template \S*-service", rendered_job),
            (r"get job .*-o json", self.job),
            (r"logs -n kafka job/provision-(\S+)", self.job_log),
            (r"--dry-run=server", self.admission),
            (r"get pod -n \S+ kafka-[12]$", 1),
            (r"get pod -n .*-o json", self.pod),
            (r"get pods -n kafka -o json", self.pods("kafka-0", "kafka-client")),
            (r"get pods -n valkey -o json", self.pods("valkey-0", "valkey-sentinel-0")),
            (r"memory.current", str(300 * 1024**2)),
            (r"no-label .*nc -z|9095", 1),
            (r"counts", "counts 6000 0 1 0"),
            (r"wc -l", lambda _c: next(self.outbox)),
            (r"grep '\^event-'", "\n".join(f"event-{n}" for n in range(10))),
            (r"must-fail", "org.apache.kafka.common.errors.TimeoutException: x"),
            (
                r"properties acks=all.*anonymous|/client/anonymous",
                "WARN Bootstrap broker kafka:9093 (id: -1) disconnected",
            ),
            (r"/client/wrong", "SaslAuthenticationException: failed"),
            (r"iam-control\.properties .*echo|'x' \|.*iam-control", me.DENIED),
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
            (r"info replication", "role:slave"),
            (r"zcard ", "10"),
            (r"exists ", "0"),
            (r"cluster nodes", NODES),
            (r"valkey-cli .* set ", "OK"),
        ]

    def scale(self, command: str) -> str:
        """Remember how many brokers run."""
        self.brokers = int(command[-1])
        return ""

    def vmalert_rules(self, _command: str) -> str:
        """Return one measured rule per entry, beside another one."""
        rule = {"name": me.ALERT, "health": "ok", "lastEvaluation": "2026-12-26T00:00"}
        rules = [rule] * len(me.MESSAGING) + [{"name": "Other"}]
        return json.dumps({"data": {"groups": [{"rules": rules}]}})

    def vmalert_alerts(self, _command: str) -> str:
        """Report the alert while a broker is missing."""
        labels = {"workload": "kafka"}
        alert = {"name": me.ALERT, "state": "firing", "labels": labels}
        return json.dumps({"data": {"alerts": [alert] if self.brokers < 3 else None}})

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
        name = command.rpartition("provision-")[2]
        self.jobs[name] = count = self.jobs.get(name, 0) + 1
        if name == "user-service" and count in (3, 4, 5):
            return "problem: x\nnothing was changed\n"
        return f"checked\nchanges: {3 if count == 1 else int(count in (6, 7))}\n"

    def admission(self, command: str) -> str | int:
        """Admit the objects that the drill tries first."""
        count = self.jobs["dry"] = self.jobs.get("dry", 0) + 1
        assert "--- input" in command
        return "" if count <= 2 + len(me.platform_objects()) else 1

    def pod(self, _command: str) -> str:
        """Return a pod that is ready."""
        ready = [{"type": "Ready", "status": "True"}]
        return json.dumps({"metadata": {}, "status": {"conditions": ready}})

    def pods(self, *names: str) -> str:
        """Return a list of pods."""
        return json.dumps({"items": [{"metadata": {"name": name}} for name in names]})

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
                error = f"denied by {me.POLICY}" if code else ""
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


def test_the_alert_fires_and_ends(cluster: Cluster, run: Any) -> None:
    me.alert_drill(run)
    assert run.evidence[-1]["alert"] == "MessagingUnavailable"
    order = [c for c in cluster.calls if re.search(r" apply .*-n obs|Established", c)]
    assert len(order) == 3 and "crd/CustomResourceDefinition" in order[1]
    values = json.loads((run.cfg.work / "monitoring-values.json").read_text("utf-8"))
    assert values["messaging"] == list(me.MESSAGING)


@pytest.mark.parametrize(
    ("pattern", "answer", "message"),
    [
        # An alert that never fires, one that always fires, and no answer at all.
        (r"api/v1/alerts", '{"data": {"alerts": []}}', "the alert did not happen"),
        (r"scale .*--replicas=3", "", "the end of the alert did not happen"),
        (r"api/v1/rules", 1, "the evaluation of the alerts did not happen"),
    ],
)
def test_an_alert_that_does_not_follow_the_brokers_fails(
    cluster: Cluster, run: Any, pattern: str, answer: Answer, message: str
) -> None:
    cluster.add(pattern, answer)
    with pytest.raises(pt.E2EError, match=message):
        me.alert_drill(run)


def test_an_alert_without_a_reason_fails(cluster: Cluster, run: Any) -> None:
    cluster.brokers = 2
    with pytest.raises(pt.E2EError, match="although every broker is ready"):
        me.alert_drill(run)


def test_the_alert_drill_uses_the_entries_of_the_guide() -> None:
    text = (ROOT / "docs/observability.md").read_text(encoding="utf-8")
    block = re.findall(r"```yaml\n(messaging:\n.*?)```", text, re.DOTALL)
    assert pt._yaml().safe_load(block[0])["messaging"] == list(me.MESSAGING)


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
    ("broker", r"counts", "counts 0 0 0 0", "nothing was written"),
    ("quorum", r"must-fail", "", "a write succeeded with one broker"),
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
    answers = iter(("valkey-0", "valkey-0", "", "valkey-1", "valkey-1"))
    cluster.add("get-master-addr-by-name", lambda _c: next(answers))
    me.failover_drill(run)
    assert run.evidence[0]["no_writes_seconds"] == 2.0


def test_the_guide_has_the_command_that_the_drill_runs() -> None:
    guide = (ROOT / "docs/valkey.md").read_text(encoding="utf-8")
    assert f"kafka-0 -- bash -c '{me.REPLAY_HISTORY}'" in guide
