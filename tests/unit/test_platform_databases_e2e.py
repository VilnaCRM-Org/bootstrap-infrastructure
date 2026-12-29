"""Unit tests of the database drills with a scripted cluster (S2.3, S25.1 to S25.3).

``Cluster`` answers every command from a list of rules, the newest first. So a test
starts from a run in which everything works and changes one answer.
"""

from __future__ import annotations

import base64
import importlib
import json
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, pt

de = importlib.import_module("platform_databases_e2e")
pd = importlib.import_module("platform_databases")

Answer = str | int | Callable[[str], str | int]
WORKFLOW = ROOT / ".github/workflows/databases-e2e.yml"
VALUES = pd.load(ROOT, de.ENV)
LOGINS = {item.name: item for item in pd.logins(VALUES)}
TOKENS = {name: f"{name}-" + "p" * 40 for name in LOGINS}
CONFIG = {**VALUES["pooler"]["parameters"], "pool_mode": "transaction"}
SESSION = 'second=f\nafter=t\nfirst=true\nnotification "drill" with payload\nend=true\n'
POOLED = "second=t\nafter=f\nfirst=true\nend=true\n"
LIMITS = {"cpu": "4", "memory": "1Gi"}
PG = {
    "instances": 3,
    "switchoverDelay": 60,
    "topologySpreadConstraints": [{"maxSkew": 1}],
    "resources": {"limits": LIMITS},
    "plugins": [{"name": "barman-cloud"}],
}
ROWS = "".join(f"{host} has {row}\n" for host in de.ADDRESSES for row in (1, 2, 4))
CHART = (
    '{"apiVersion": "v1", "kind": "Service", "metadata": {"name": "a"}}\n---\n'
    '{"apiVersion": "r/v1", "kind": "ClusterRole", "metadata": {"name": "b"}}\n---\n'
    '{"apiVersion": "postgresql.cnpg.io/v1", "kind": "Cluster",'
    ' "metadata": {"name": "pg"}, "spec": ' + json.dumps(PG) + "}\n---\n"
    '{"apiVersion": "postgresql.cnpg.io/v1", "kind": "Pooler",'
    ' "metadata": {"name": "pg-pooler"}}\n'
)
SERVERS = {"Cluster": "pg-rw", "Pooler": "pg-pooler"}


PODS = json.dumps(
    {
        "items": [
            {
                "kind": kind,
                "metadata": {"name": name, "uid": f"uid-{name}", "labels": labels},
            }
            for kind, name, labels in (
                ("Pod", "pg-1", {"cnpg.io/podRole": "instance"}),
                ("Pod", "pg-pooler-x", {"cnpg.io/podRole": "pooler"}),
                ("PersistentVolumeClaim", "pg-1", {}),
            )
        ]
    }
)


def secret_list(more: dict[str, dict[str, str]]) -> str:
    """Return the Secrets of a cluster in which every password is in its place."""
    content = {
        "databases/pg-ca": {},
        "databases/core-login": {"password": TOKENS["core"]},
        "databases/gateway-login": {"password": TOKENS["iam_owner"]},
        "databases/gateway-runtime-login": {"password": TOKENS["iam_runtime"]},
        "databases/users-login": {"password": TOKENS["users"], "username": "users"},
        "core-service/pg-role-core": {"password": TOKENS["core"]},
        "user-service/pg-role-users": {"password": TOKENS["users"]},
        **more,
    }
    items = []
    for where, data in content.items():
        space, name = where.split("/")
        item: dict[str, Any] = {"metadata": {"namespace": space, "name": name}}
        if data:
            item["data"] = {
                key: base64.b64encode(value.encode()).decode()
                for key, value in data.items()
            }
        items.append(item)
    return json.dumps({"items": items})


def config_rows(**changes: str) -> str:
    """Return what SHOW CONFIG prints."""
    rows = {**CONFIG, **changes}
    return "\n".join(f"{key}|{value}|default|yes" for key, value in rows.items())


class Cluster:
    """Answers commands and keeps the clock."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.inputs: list[str] = []
        self.clock = 0.0
        self.authority = "of the operator"
        self.certified = False
        self.presented: dict[str, str] = {}
        self.spec: dict[str, Any] = {}
        self.specs: list[dict[str, Any]] = []
        # Segments that wait for the archive: before the rollout, then for each address.
        self.waiting = iter(("2\n", "0\n", "0\n"))
        self.rules: list[tuple[str, Answer]] = [
            (r"k3d kubeconfig write", self.write_kubeconfig),
            (r"helm template", self.helm),
            (r"SHOW data_checksums", "on\n"),
            (r"SHOW io_method", "worker\n"),
            (r"SHOW server_version_num", "190000\n"),
            (r"pg_size_bytes", f"{256 * 1024**2}\n"),
            (r"NOTIFY.*drill host=pg-rw", SESSION),
            (r"NOTIFY.*drill host=pg-pooler", POOLED),
            (r"get pods .*podRole=instance -o json", self.instances),
            (r"kill -STOP", self.hang),
            (r"pg_ls_archive_statusdir", lambda _c: next(self.waiting)),
            (r"get pods -n databases -l", '{"items": [{"metadata": {"name": "p"}}]}'),
            (r"pgbouncer --version", "PgBouncer 1.26.1\nlibevent"),
            (r"SHOW CONFIG", config_rows()),
            (r"pgbench", "number of transactions actually processed: 70/70\n"),
            (r"get secrets --all-namespaces", secret_list({})),
            (r"pg_postmaster_start_time", "2026-12-27 02:50\n"),
            (r"get pods,pvc", PODS),
            (r"get cluster\.\S+ pg .*-o json", self.server),
            (r"touch \S+stop", "tried 24\n1000 1\n1100 2\n4600 4\n"),
            ("' has '", ROWS),
            ("drill_rollout", ""),
            (r"kubectl .*\bapply .*-f -", self.apply),
            (r"sslrootcert=.*host=(\S+).*verify-full", self.verify),
            (r"SELECT 1$|INSERT|UPDATE|DELETE|SELECT \*", self.statement),
            (r"TRUNCATE|(ALTER|DROP) TABLE|SET ROLE|CREATE TABLE", self.statement),
            (r"drill host=", self.login),
        ]

    def add(self, pattern: str, answer: Answer) -> None:
        self.rules.insert(0, (pattern, answer))

    def write_kubeconfig(self, command: str) -> str:
        found = re.search(r"--output (\S+)", command)
        assert found
        Path(found[1]).write_text("throwaway\n", encoding="utf-8")
        return ""

    def helm(self, command: str) -> str | int:
        """Refuse a tag without a build, as the chart does."""
        file = Path(re.findall(r"--values (\S+\.json)", command)[-1])
        overlay = json.loads(file.read_text(encoding="utf-8"))
        self.certified = "certificate" in overlay.get("cluster", {})
        tag = overlay.get("cluster", {}).get("image", {}).get("tag")
        if tag is None:
            return CHART
        self.error = f"image tag {tag} moves"
        return 1

    def login(self, command: str) -> str | int:
        """Let a login into its own database only, and only with its password."""
        found = re.search(r"user=(\w+) dbname=(\w+) sslmode=(\w+)", command)
        assert found
        user, database, tls = found.groups()
        self.error = "connection failed: Connection refused"
        if de.STRANGER in command or de.UNLABELLED in command:
            return 1
        self.error = "no encryption" if "host=pg-rw" in command else "SSL required"
        if tls == "disable":
            return 1
        self.error = "password authentication failed"
        if user not in TOKENS and "host=pg-pooler" in command:
            self.error = "no such user"
        if self.inputs[-1] != f"{TOKENS.get(user)}\n":
            return 1
        self.error = f'permission denied for database "{database}"'
        return f"{user} in {database}\n" if LOGINS[user].database == database else 1

    def apply(self, _command: str) -> str:
        """Keep the certificate, and let the servers present it once they name it."""
        data = json.loads(self.inputs[-1])
        for item in data.get("items", [data]):
            if item["metadata"]["name"] == de.CERTIFICATE:
                self.authority = item["stringData"]["ca.crt"]
                # The operator loads it into PostgreSQL; the Pooler keeps the old one.
                if "pg-rw" in self.presented:
                    self.presented["pg-rw"] = self.authority
            if item["kind"] == "Cluster":
                self.spec = item["spec"]
                self.specs.append(item["spec"])
            if self.certified and item["kind"] in SERVERS:
                self.presented[SERVERS[item["kind"]]] = self.authority
        return ""

    def server(self, _command: str) -> str:
        """Return the cluster ``pg``, healthy with all its instances."""
        status = {"phase": "Cluster in healthy state"}
        ready = {"readyInstances": self.spec.get("instances")}
        return json.dumps({"spec": self.spec, "status": {**status, **ready}})

    def instances(self, _command: str) -> str:
        """Return the pods that the operator made from the last cluster."""
        names = ("postgres", "plugin-barman-cloud")
        resources = self.spec["resources"]
        pod = {
            "spec": {"containers": [{"name": n, "resources": resources} for n in names]}
        }
        return json.dumps({"items": [pod] * self.spec["instances"]})

    def verify(self, command: str) -> str | int:
        """Let a client in when it trusts what the server presents."""
        found = re.search(r"host=([\w-]+)\.", command)
        assert found
        self.error = "certificate verify failed"
        presented = self.presented.get(found[1])
        return "1\n" if presented and presented in command else 1

    def hang(self, _command: str) -> str:
        """Hold the archive, so that the writers see the long pause."""
        self.add(r"touch \S+stop", "tried 24\n1000 1\n1100 2\n67100 4\n")
        return "stopped\n"

    def statement(self, command: str) -> str | int:
        """Give the runtime login the rights that its owner left it."""
        if f"user={de.RUNTIME}" not in command or command.endswith("SELECT 1"):
            return self.login(command)
        self.error = "ERROR:  permission denied for table drill_audit"
        return 1 if command.endswith(de.DENIED) else ""

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float,
        input_text: str | None = None,
        env: Any = None,
    ) -> subprocess.CompletedProcess[str]:
        del timeout, env
        command = " ".join(argv)
        self.calls.append(command)
        self.inputs.append(input_text or "")
        self.error = "failed"
        for pattern, answer in self.rules:
            if re.search(pattern, command, re.DOTALL):
                found = answer(command) if callable(answer) else answer
                break
        else:
            found = ""
        if isinstance(found, int):
            return subprocess.CompletedProcess(argv, found, "", self.error)
        return subprocess.CompletedProcess(argv, 0, found, "")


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
    root.mkdir()
    (root / "platform").symlink_to(ROOT / "platform")
    return root


@pytest.fixture
def run(cluster: Cluster, deps: Any, repo: Path, tmp_path: Path) -> Any:
    cfg = pt.E2EConfig(repo, "k3d", "pgdrill-1", tmp_path / "work", False, 60)
    kube = pt.Kube("kubectl", None, cluster.run, 60, deps.sleep, deps.monotonic)
    return de.Run(cfg, deps, kube, "helm", tokens=dict(TOKENS))


@pytest.fixture
def fixed_passwords(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the drills choose the passwords that the scripted cluster knows."""
    names = iter(TOKENS.values())
    monkeypatch.setattr(de.secrets, "token_hex", lambda _size: next(names))


OVERLAY = {"cluster": {"enabled": True}}


def test_the_whole_run_passes_and_deletes_the_cluster(
    cluster: Cluster, deps: Any, repo: Path, tmp_path: Path, fixed_passwords: None
) -> None:
    assert de.main(["--root", str(repo)], deps) == 0
    text = (repo / de.ARTIFACT_DIR / "evidence.json").read_text(encoding="utf-8")
    evidence = json.loads(text)
    assert evidence["passed"] is True
    assert evidence["drills"] == [name for name, _drill in de.DRILLS]
    drills = {item["drill"] for item in evidence["results"]}
    assert drills == {
        *("start", "settings", "floating tags", "isolation", "network"),
        *("session", "pooler", "pool shared", "secrets", "rights", "certificate"),
        *(name for name, _method, _hangs in de.ROLLOUTS),
    }
    assert "k3d cluster delete pgdrill-1" in cluster.calls[-1]
    assert not (tmp_path / "work").exists()
    # A password is neither in the evidence nor in an argument.
    for token in TOKENS.values():
        assert token not in text
        assert not any(token in call for call in cluster.calls)


def test_objects_get_their_namespace_and_the_cluster_comes_last(
    cluster: Cluster, run: Any, fixed_passwords: None
) -> None:
    overlay = de.install(run, VALUES)
    lists = [json.loads(text) for text in cluster.inputs if '"kind": "List"' in text]
    kinds = [[item["kind"] for item in data["items"]] for data in lists]
    assert kinds == [
        ["Service", "ClusterRole", "Cluster", "Pooler"],
        ["Service", "ClusterRole"],
        ["Cluster", "Pooler"],
    ]
    service, role = lists[1]["items"]
    assert service["metadata"]["namespace"] == "databases"
    assert "namespace" not in role["metadata"]
    assert overlay["backup"] == {"enabled": False}
    assert set(overlay["databases"]["users"]) == {"encryptedPassword", "copy"}
    assert set(overlay["databases"]["core"]) == {"encryptedPassword", "copy"}
    assert set(overlay["databases"]["gateway"]) == {"encryptedPassword", "runtime"}
    assert set(overlay["databases"]["gateway"]["runtime"]) == {"encryptedPassword"}
    watched = json.loads((run.cfg.work / "sealed-secrets-values.json").read_text())
    assert watched == {
        "sealed-secrets": {
            "additionalNamespaces": ["core-service", "databases", "user-service"]
        }
    }


def test_the_webhook_may_need_a_moment(cluster: Cluster, run: Any) -> None:
    answers = iter((1, 1, ""))

    def apply(_command: str) -> str | int:
        only_cluster = '"items": [{"apiVersion": "postgresql' in cluster.inputs[-1]
        return next(answers) if only_cluster else ""

    cluster.add("apply --server-side", apply)
    de.install_databases(run, VALUES, de.render(run, "databases", {}))
    assert run.evidence[0] == {"drill": "start", "seconds": 2.0}


def test_a_cluster_that_is_never_admitted_says_why(cluster: Cluster, run: Any) -> None:
    items = [{"apiVersion": de.CNPG, "kind": "Cluster", "metadata": {"name": "pg"}}]
    cluster.add(
        "apply --server-side",
        lambda _c: 1 if de.CNPG in cluster.inputs[-1] else "",
    )
    with pytest.raises(pt.E2EError, match="the admission .* exited 1: failed"):
        de.install_databases(run, VALUES, items)


@pytest.mark.parametrize(
    ("pattern", "answer", "message"),
    [
        ("SHOW server_version_num", "180007", "PostgreSQL 18 is too old"),
        ("SHOW data_checksums", "off", "data checksums are off"),
        ("SHOW io_method", "io_uring", "io_method is io_uring"),
        ("pg_size_bytes", str(128 * 1024**2), "shared_buffers is 12% of"),
        ("helm template", CHART, "renders the floating tag 19-minimal-trixie"),
        ("helm template", 1, "was refused for another reason"),
    ],
)
def test_wrong_settings_fail(
    cluster: Cluster, run: Any, pattern: str, answer: Answer, message: str
) -> None:
    cluster.add(pattern, answer)
    with pytest.raises(pt.E2EError, match=message):
        de.settings_drill(run, VALUES, OVERLAY)


@pytest.mark.parametrize(
    ("more", "message"),
    [
        (
            {"api-gateway/x": {"url": f"postgres://core:{TOKENS['core']}@pg"}},
            r"core is in \['api-gateway/x', 'core-service/pg-role-core', 'databases/",
        ),
        ({"user-service/pg-role-users": {}}, "password of users is in"),
        ({"core-service/x": {"username": "postgres"}}, r"superuser: \['core-service/x"),
        ({"databases/pg-superuser": {}}, r"superuser: \['databases/pg-superuser"),
    ],
)
def test_a_password_in_the_wrong_place_fails(
    cluster: Cluster, run: Any, more: dict[str, dict[str, str]], message: str
) -> None:
    cluster.add("get secrets", secret_list(more))
    with pytest.raises(pt.E2EError, match=message):
        de.secrets_drill(run, VALUES, OVERLAY)


@pytest.mark.parametrize(
    ("pattern", "answer", "message"),
    [
        ("user=core dbname=core sslmode=require", 1, "does not reach its own"),
        ("host=pg-pooler.*dbname=core", "users in core", "its own database on pg-pool"),
        (
            "user=core dbname=users",
            "core in users",
            "refused as core in users on pg-rw",
        ),
        ("user=core dbname=template1", 1, "as core in template1 on pg-rw .*failed"),
        ("user=users dbname=users", "users in users", "refused as users in users"),
        ("sslmode=disable", "core in core", "with sslmode=disable: core in core"),
        ("pg-pooler.*sslmode=disable", 1, "pg-pooler with sslmode=disable: .*failed"),
    ],
)
def test_a_login_that_gets_further_fails(
    cluster: Cluster, run: Any, pattern: str, answer: Answer, message: str
) -> None:
    cluster.add(pattern, answer)
    with pytest.raises(pt.E2EError, match=message):
        de.isolation_drill(run, VALUES, OVERLAY)


def test_each_login_asks_from_the_namespace_of_its_service(
    cluster: Cluster, run: Any
) -> None:
    de.isolation_drill(run, VALUES, OVERLAY)
    # Two other databases, the three shared ones, three foreign users and no TLS. The
    # two logins of the gateway also try its retired one.
    refused = {item["login"]: item["refused"] for item in run.evidence}
    assert refused == {"core": 18, "iam_owner": 20, "iam_runtime": 20, "users": 18}
    owners = {f"{token}\n": login for login, token in TOKENS.items()}
    assert len(cluster.calls) == sum(refused.values()) + 4 * 2
    for call, password in zip(cluster.calls, cluster.inputs, strict=True):
        space = LOGINS[owners[password]].space
        assert f"exec -i -n {space} drill-client" in call
    assert any("user=gateway dbname=gateway" in call for call in cluster.calls)


@pytest.mark.parametrize(
    ("address", "answer", "message"),
    [
        ("pg-rw", 1, "the session on pg-rw failed"),
        ("pg-rw", SESSION.replace("true", "false", 1), "no lock on pg-rw"),
        ("pg-rw", SESSION.replace("end=true", ""), "ended early"),
        ("pg-rw", SESSION.replace("after=t", ""), "no session on pg-rw"),
        ("pg-rw", SESSION.replace("second=f", "second=t"), "no session on pg-rw"),
        ("pg-rw", SESSION.replace("after=t", "after=f"), "no session on pg-rw"),
        ("pg-rw", SESSION.replace("drill", "other"), "no session on pg-rw"),
        ("pg-pooler", SESSION, "not in transaction mode"),
        ("pg-pooler", POOLED.replace("after=f", "after=t"), "not in transaction mode"),
    ],
)
def test_the_session_must_be_real_only_on_the_direct_address(
    cluster: Cluster, run: Any, address: str, answer: Answer, message: str
) -> None:
    cluster.add(f"NOTIFY.*drill host={address}", answer)
    with pytest.raises(pt.E2EError, match=message):
        de.session_drill(run, VALUES, OVERLAY)


@pytest.mark.parametrize(
    ("pattern", "answer", "message"),
    [
        ("pgbouncer --version", "PgBouncer 1.20.1", "PgBouncer is too old"),
        ("pgbouncer --version", "no version", "PgBouncer is too old"),
        ("get pods -n databases -l", '{"items": []}', "the Pooler has no pod"),
        ("SHOW CONFIG", config_rows(pool_mode="session"), "is in session mode"),
        ("SHOW CONFIG", "NOTICE", "is in None mode"),
        ("SHOW CONFIG", config_rows(max_prepared_statements="0"), "no prepared"),
        (
            "SHOW CONFIG",
            config_rows(track_extra_parameters="IntervalStyle, lock_timeout"),
            "settings differ .*track_extra_parameters",
        ),
        ("pgbench", 2, "35 clients do not share the pool"),
        ("pgbench", "actually processed: 69/70", "35 clients do not share the pool"),
    ],
)
def test_a_wrong_pooler_fails(
    cluster: Cluster, run: Any, pattern: str, answer: Answer, message: str
) -> None:
    cluster.add(pattern, answer)
    with pytest.raises(pt.E2EError, match=message):
        de.pooler_drill(run, VALUES, OVERLAY)


def test_the_clients_pause_longer_than_the_pooler_lets_them_wait(
    cluster: Cluster, run: Any
) -> None:
    de.pooler_drill(run, VALUES, OVERLAY)
    bench = next(call for call in cluster.calls if "pgbench" in call)
    assert bench.endswith("sslmode=require 7 35")
    assert VALUES["pooler"]["parameters"]["query_wait_timeout"] == "5"


@pytest.mark.parametrize(
    ("pattern", "answer", "message"),
    [
        (r"CREATE TABLE drill_audit", 1, "iam_owner cannot make its tables"),
        (r"iam_runtime.*INSERT INTO drill_rows", 1, "iam_runtime cannot do its work"),
        (r"iam_runtime.*TRUNCATE", "", "was not refused, TRUNCATE drill_audit"),
        (r"iam_runtime.*SET ROLE", 2, "was not refused, SET ROLE iam_owner: .*lost"),
    ],
)
def test_a_wrong_right_of_the_gateway_fails(
    cluster: Cluster, run: Any, pattern: str, answer: Answer, message: str
) -> None:
    def fault(_command: str) -> Answer:
        cluster.error = "connection lost"
        return answer

    cluster.add(pattern, fault)
    with pytest.raises(pt.E2EError, match=message):
        de.rights_drill(run, VALUES, OVERLAY)


def test_the_certificate_goes_on_and_is_renewed(cluster: Cluster, run: Any) -> None:
    de.certificate_drill(run, VALUES, OVERLAY)
    # The start of the server, one pod and one volume; the pod of the Pooler may change.
    assert run.evidence == [{"drill": "certificate", "unchanged": 3}]


@pytest.mark.parametrize(
    ("pattern", "answers", "message"),
    [
        ("verify-full", [""], "the certificate is on already"),
        ("verify-full", [1, "", "", "", ""], "the old authority still works"),
        ("postmaster", ["1", "2"], "the cluster restarted: .*'1'.* became .*'2'"),
    ],
)
def test_a_certificate_that_is_not_taken_over_well_fails(
    cluster: Cluster, run: Any, pattern: str, answers: list[Answer], message: str
) -> None:
    given = iter(answers)
    cluster.add(pattern, lambda _c: next(given))
    with pytest.raises(pt.E2EError, match=message):
        de.certificate_drill(run, VALUES, OVERLAY)


def test_a_rollout_is_measured_with_both_ways_to_replace_the_primary(
    cluster: Cluster, run: Any
) -> None:
    de.rollout_drill(run, VALUES, OVERLAY)
    methods = [spec["primaryUpdateMethod"] for spec in cluster.specs]
    assert methods == ["restart"] * 2 + ["switchover"] * 4
    limits = [spec["resources"]["limits"] for spec in cluster.specs]
    assert limits == [{"memory": "1Gi"}, LIMITS] * 3
    spread = ["topologySpreadConstraints" in spec for spec in cluster.specs]
    assert spread == [False, True] * 3
    assert not any("plugins" in spec for spec in cluster.specs)
    assert [(item["drill"], item["address"]) for item in run.evidence] == [
        (name, address)
        for name, _method, _hangs in de.ROLLOUTS
        for address in de.ADDRESSES
    ]
    facts = {"acknowledged": 3, "failed": 21, "lost": 0}
    assert all(facts.items() <= item.items() for item in run.evidence)
    pauses = [item["longest_pause"] for item in run.evidence]
    assert pauses == [3.5] * 4 + [66.0] * 2


@pytest.mark.parametrize(
    ("pattern", "answers", "message"),
    [
        ("kill -STOP", [""], "p has no archiver"),
        ("pg_ls_archive", ["0"], "no segment waits for the archive in p"),
        ("pg_ls_archive", ["1", "1"], "1 segments of p never reached the archive"),
    ],
)
def test_an_archive_that_does_not_hang_or_catch_up_fails(
    cluster: Cluster, run: Any, pattern: str, answers: list[str], message: str
) -> None:
    given = iter(answers)
    cluster.add(pattern, lambda _c: next(given))
    with pytest.raises(pt.E2EError, match=message):
        de.judge_hanging(run, de.hang_archive(run), 60, {"longest_pause": 66.0})


@pytest.mark.parametrize(
    ("pause", "message"),
    [(6.5, "did not hang, the pause was 6.5 s"), (3600.0, "for 3600.0 s, with 60")],
)
def test_the_delay_bounds_the_pause(run: Any, pause: float, message: str) -> None:
    with pytest.raises(pt.E2EError, match=message):
        de.judge_hanging(run, "pg-1", 60, {"longest_pause": pause})


def test_only_the_archiver_is_stopped(tmp_path: Path) -> None:
    """Run the script on a copy of /proc, with a kill that writes down its target."""
    titles = {"7": "postgres: pg: checkpointer ", "9": "postgres: pg: archiver "}
    for number, title in titles.items():
        (tmp_path / number).mkdir()
        (tmp_path / number / "cmdline").write_bytes(title.encode() + b"\0")
    log = tmp_path / "log"
    stub = f'kill() {{ echo "$@" >> "{log}"; }}\n'
    script = stub + de.HANG.replace("/proc/", f"{tmp_path}/")
    argv = ["bash", "-c", script]
    found = subprocess.run(
        argv, capture_output=True, text=True, timeout=30, check=False
    )
    assert found.stdout == "stopped\n"
    assert log.read_text(encoding="utf-8") == "-STOP 9\n"


def test_a_rollout_waits_for_the_new_pods(cluster: Cluster, run: Any) -> None:
    pods = [json.loads(cluster_pods(cpu)) for cpu in ((None,) * 3, ("4", None, "4"))]
    answers = iter([*map(json.dumps, pods), cluster_pods(("4",) * 3)])
    cluster.add("podRole=instance", lambda _c: next(answers))
    found = {"kind": "Cluster", "metadata": {"name": "pg"}, "spec": PG}
    assert de.replace_cluster(run, found, "restart") == pytest.approx(2)


def test_the_pooler_learns_the_new_authority_before_the_rollout(
    cluster: Cluster, run: Any
) -> None:
    answers = iter((1, 1, *("1",) * 9))
    cluster.add("SELECT 1$", lambda _c: next(answers))
    de.rollout_drill(run, VALUES, OVERLAY)
    text = "delete pod -n databases -l cnpg.io/poolerName=pg-pooler"
    fresh = next(i for i, call in enumerate(cluster.calls) if text in call)
    first = next(i for i, call in enumerate(cluster.calls) if "INSERT INTO" in call)
    tries = [i for i, call in enumerate(cluster.calls) if call.endswith("SELECT 1")]
    assert fresh < tries[0] < tries[2] < first


def cluster_pods(limits: Sequence[str | None]) -> str:
    """Return three instances with these limits; None is no limit at all."""
    items = []
    for cpu in limits:
        resources = {"limits": {"cpu": cpu}} if cpu else {}
        items.append(
            {"spec": {"containers": [{"name": "postgres", "resources": resources}]}}
        )
    return json.dumps({"items": items})


@pytest.mark.parametrize(
    ("pattern", "answer", "message"),
    [
        ("CREATE TABLE drill_rollout", 1, "core cannot make its table"),
        ("INSERT INTO drill_rollout", 1, "the writer on pg-rw did not start"),
        (r"touch \S+stop", 1, "the writer on pg-rw did not end"),
        (r"touch \S+stop", "tried 0\n", "the writer on pg-rw tried only 0 rows"),
        (r"touch \S+stop", "1000 1\n1100 2\n", "pg-rw tried only 0 rows"),
        (
            *(r"touch \S+stop", "tried 90\nlast answer: no TLS\n"),
            "none of 90 rows got through on pg-rw: (.|\\n)*no TLS",
        ),
        ("' has '", 1, "cannot read the rows of pg-rw"),
        (
            "' has '",
            ROWS.replace("pg-rw has 4", ""),
            "pg-rw lost rows, rollout with restart",
        ),
        ("TRUNCATE drill_rollout", 1, "cannot empty the table"),
    ],
)
def test_a_rollout_that_goes_wrong_fails(
    cluster: Cluster, run: Any, pattern: str, answer: Answer, message: str
) -> None:
    cluster.add(pattern, answer)
    with pytest.raises(pt.E2EError, match=message):
        de.rollout_drill(run, VALUES, OVERLAY)


# A psql that refuses every third row.
WRITER_STUB = r"""#!/bin/bash
[ "$PGPASSWORD" = right ] || exit 2
[ -e "$STATE/broken" ] && echo "no TLS" >&2 && exit 2
echo "${@: -1}" >> "$STATE/rows"
[ $(( $(wc -l < "$STATE/rows") % 3 )) != 0 ]
"""


def test_the_writer_notes_only_the_rows_that_the_server_confirmed(
    tmp_path: Path,
) -> None:
    stub = tmp_path / "psql"
    stub.write_text(WRITER_STUB, encoding="utf-8")
    stub.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "STATE": str(tmp_path)}
    name = f"drill-{os.getpid()}"
    script = f"{de.WRITER}\nsleep 1"

    def bash(text: str, *args: str) -> str:
        return subprocess.run(
            ["bash", "-c", text, "drill", *args],
            input="right\n",
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        ).stdout

    def remove() -> None:
        for end in ("log", "stop", "done", "last"):
            Path(f"/tmp/{name}.{end}").unlink()  # noqa: S108

    bash(script, "host=a", name)
    text = bash(de.STOP, name)
    remove()
    tried = int(re.findall(r"^tried (\d+)$", text, re.MULTILINE)[0])
    rows = [int(row) for row in re.findall(r"^\d{13} (\d+)$", text, re.MULTILINE)]
    assert tried >= 3
    assert rows == [row for row in range(1, tried + 1) if row % 3]
    (tmp_path / "broken").touch()
    bash(script, "host=a", name)
    text = bash(de.STOP, name)
    remove()
    assert re.fullmatch(r"tried [1-9]\d*\nlast answer: no TLS\n", text)


def test_a_failure_shows_every_fault_and_deletes_the_cluster(
    cluster: Cluster,
    deps: Any,
    repo: Path,
    fixed_passwords: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cluster.add("SHOW io_method", "sync")
    cluster.add("pgbouncer --version", "PgBouncer 1.9.0")
    argv = ["--root", str(repo), "--only", "settings", "--only", "pooler"]
    assert de.main(argv, deps) == 1
    err = capsys.readouterr().err
    assert "settings: io_method is sync; pooler: PgBouncer is too old" in err
    text = (repo / de.ARTIFACT_DIR / "evidence.json").read_text(encoding="utf-8")
    evidence = json.loads(text)
    assert evidence["passed"] is False
    assert evidence["drills"] == ["settings", "pooler"]
    assert "k3d cluster delete pgdrill-1" in cluster.calls[-1]
    assert not any("current_database()" in call for call in cluster.calls)


def test_a_run_without_a_cluster_deletes_none(
    cluster: Cluster, deps: Any, repo: Path
) -> None:
    cluster.add("install-tools", 1)
    assert de.main(["--root", str(repo)], deps) == 1
    assert not any("cluster delete" in call for call in cluster.calls)


def test_keep_leaves_the_cluster(
    cluster: Cluster,
    deps: Any,
    repo: Path,
    tmp_path: Path,
    fixed_passwords: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert de.main(["--root", str(repo), "--keep", "--only", "secrets"], deps) == 0
    assert not any("cluster delete" in call for call in cluster.calls)
    assert (tmp_path / "work").is_dir()
    assert (
        f"kept: cluster pgdrill-1, work directory {tmp_path}" in capsys.readouterr().out
    )


def test_a_failed_cleanup_does_not_hide_the_fault(
    cluster: Cluster,
    deps: Any,
    repo: Path,
    tmp_path: Path,
    fixed_passwords: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cluster.add("SHOW io_method", "sync")
    cluster.add("cluster delete", 1)
    assert de.main(["--root", str(repo), "--only", "settings"], deps) == 1
    err = capsys.readouterr().err
    assert "the drills failed: settings: io_method is sync" in err
    assert "cluster delete pgdrill-1 exited 1" in err
    assert not (tmp_path / "work").exists()


def test_a_run_removes_the_results_of_the_one_before(
    cluster: Cluster, deps: Any, repo: Path
) -> None:
    old = repo / de.ARTIFACT_DIR / "evidence.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}", encoding="utf-8")
    cluster.add("k3d cluster create", 1)
    assert de.main(["--root", str(repo)], deps) == 1
    assert not old.exists()


@pytest.mark.parametrize(
    ("pattern", "answer"),
    [
        (f"{de.STRANGER} drill-client.*pg-rw", "1"),
        (f"{de.UNLABELLED}.*pg-pooler", "1"),
        (f"{de.UNLABELLED}.*pg-rw", 2),
    ],
)
def test_a_stranger_that_reaches_a_database_fails(
    cluster: Cluster, run: Any, pattern: str, answer: Answer
) -> None:
    cluster.add(pattern, answer)
    if isinstance(answer, int):
        # An answer of the server means that the network let the pod through.
        cluster.add(pattern, lambda _c: setattr(cluster, "error", "FATAL: x") or 1)
    with pytest.raises(pt.E2EError, match="was not kept away from pg-"):
        de.network_drill(run, VALUES, OVERLAY)


def test_a_refusal_counts_only_while_the_address_answers(
    cluster: Cluster, run: Any
) -> None:
    cluster.add("core-service|api-gateway drill-client", 1)
    with pytest.raises(pt.E2EError, match="pg-rw does not answer iam_owner any more"):
        de.network_drill(run, VALUES, OVERLAY)


def test_the_clients_may_need_a_moment_to_get_in(cluster: Cluster, run: Any) -> None:
    answers = iter((1, 1, *("1",) * 6))
    cluster.add("SELECT 1$", lambda _c: next(answers))
    de.install_clients(run, VALUES)
    assert cluster.clock == 2.0
    pods = [json.loads(text) for text in cluster.inputs if '"kind": "Pod"' in text]
    labels = {
        (pod["metadata"]["namespace"], pod["metadata"]["name"]): pod["metadata"][
            "labels"
        ]
        for pod in pods
    }
    assert labels.pop(("api-gateway", de.UNLABELLED)) == {}
    assert set(labels) == {
        (space, de.CLIENT)
        for space in ("api-gateway", "core-service", "user-service", de.STRANGER)
    }
    assert all(
        item == {"vilna.io/egress-databases": "true"} for item in labels.values()
    )


# A psql that keeps the lock in a file and knows the messages of the session.
PSQL_STUB = r"""#!/bin/bash
echo "$*" >> "$STATE/calls"
[ "$PGPASSWORD" = right ] || exit 2
case "$*" in
  *NOTIFY*) [ -e "$STATE/broken" ] && exit 1; touch "$STATE/sent"; exit 0 ;;
  *advisory*) [ -e "$STATE/lock" ] && echo f || echo t; exit 0 ;;
esac
while IFS= read -r line; do
  case "$line" in
    *first*) touch "$STATE/lock"; echo first=true ;;
    '\!'*) sh -c "${line#??}" ;;
    *end*) [ -e "$STATE/sent" ] && echo 'notification "drill"'; echo end=true ;;
  esac
done
rm "$STATE/lock"
"""


@pytest.mark.parametrize("broken", [False, True])
def test_the_session_script_ends_in_any_case(tmp_path: Path, broken: bool) -> None:
    stub = tmp_path / "psql"
    stub.write_text(PSQL_STUB, encoding="utf-8")
    stub.chmod(0o755)
    if broken:
        (tmp_path / "broken").touch()
    paths = f"{tmp_path}:{os.environ['PATH']}"
    done = subprocess.run(
        ["bash", "-c", de.SESSION, "drill", "host=a", "host=b", "7"],
        input="right\n",
        env={"PATH": paths, "STATE": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == int(broken), done.stderr
    if not broken:
        assert done.stdout.split("\n") == [
            *("second=f", "after=t", "first=true", 'notification "drill"'),
            *("end=true", ""),
        ]


def test_the_workflow_runs_for_its_paths_without_credentials() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    assert set(workflow[True]) == {"pull_request", "workflow_dispatch"}
    paths = workflow[True]["pull_request"]["paths"]
    for pattern in paths:
        assert (ROOT / pattern.removesuffix("/**")).exists(), pattern
    script = (ROOT / "scripts/platform_databases_e2e.py").read_text(encoding="utf-8")
    for module in re.findall(r"^import (_?\w+) as ", script, re.MULTILINE):
        assert f"scripts/{module}.py" in paths
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["databases_e2e"]
    assert job["needs"] == "dispatch-guard"
    assert "github.triggering_actor == github.actor" in job["if"]
    assert job["timeout-minutes"] == 30
    other = yaml.safe_load(WORKFLOW.with_name("messaging-e2e.yml").read_text("utf-8"))
    same = other["jobs"]["messaging_e2e"]["steps"][:2]
    assert job["steps"][:2] == same, "both check out and install uv in the same way"
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert runs[1:] == ["make test-platform-databases"]
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = makefile.split("\ntest-platform-databases:")[1].split("\n\n")[0]
    assert recipe.split("\n\t")[1:] == [
        "uv run python ./scripts/platform_databases.py versions",
        "uv run python ./scripts/platform_databases_e2e.py",
    ]
    for word in ("secrets.", "vars.", "AWS_", "id-token", "github.token"):
        assert word not in text, word
