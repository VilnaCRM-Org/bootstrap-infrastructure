"""Contracts between the add-ons kafka and valkey and the rest of the tree (E5, E27).

The real script ``provision.sh`` runs here with the real grants and a stand-in for the
tools of Kafka, so the rights of every service entry are checked without a cluster
(S5.6). ``platform_messaging_e2e.py`` checks the same on a real one.
"""

from __future__ import annotations

import importlib
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
pt = importlib.import_module("platform_tree")
ADDONS = ROOT / "platform/addons"
KAFKA = ADDONS / "kafka"
VALKEY = ADDONS / "valkey"
FIXTURES = ROOT / "tests/fixtures/platform/messaging"
GRANTS = yaml.safe_load((KAFKA / "files/grants.yaml").read_text(encoding="utf-8"))
KINDS = {
    "topicPrefixes": "topic-prefix",
    "topics": "topic",
    "users": "user",
    "groupPrefixes": "group-prefix",
    "transactionalPrefixes": "transactional-prefix",
}
# Lists of the three tools that the script asks. Everything else succeeds and is logged.
FAKE_TOOL = """#!/bin/bash
name="$(basename "$0")"
kind=""
case "$*" in *"--describe --entity-type topics"*) kind="-topics" ;; esac
case "$name $*" in
  *--describe*|*--list*) cat "$FAKE/$name$kind.txt" 2>/dev/null || true ;;
  *) echo "$name $*" >> "$FAKE/log" ;;
esac
"""


def load(path: str) -> Any:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def grant_lines() -> list[str]:
    lines = [
        f"{KINDS[key]} {service} {name}"
        for service, owned in GRANTS["owners"].items()
        for key, names in owned.items()
        for name in names
    ]
    for item in GRANTS["grants"]:
        operations = ",".join(item["operations"])
        lines.append(
            f"grant {item['consumer']} {item['topic']} {operations} {item['group']}"
        )
    return lines


class Provision:
    """The real script with a stand-in for Kafka in one directory."""

    def __init__(self, root: Path) -> None:
        self.root = root
        for name in ("grants", "declaration", "users", "admin", "tls", "bin", "tmp"):
            (root / name).mkdir()
        text = "\n".join(grant_lines()) + "\n"
        (root / "grants/grants").write_text(text, encoding="utf-8")
        (root / "admin/password").write_text("a" * 32, encoding="utf-8")
        for tool in ("topics", "acls", "configs"):
            path = root / "bin" / f"kafka-{tool}.sh"
            path.write_text(FAKE_TOOL, encoding="utf-8")
            path.chmod(0o755)
        (root / "bin/bootstrap").write_text("kafka.kafka.svc:9093", encoding="utf-8")

    def run(self, service: str, *lines: str, **more: str) -> tuple[int, str]:
        text = "\n".join(lines) + "\n"
        (self.root / "declaration/declaration").write_text(text, encoding="utf-8")
        for name in GRANTS["owners"][service]["users"]:
            (self.root / "users" / name).write_text("b" * 32, encoding="utf-8")
        env = {
            "PATH": os.environ["PATH"],
            "SERVICE": service,
            "PROVISION_ROOT": str(self.root),
            "KAFKA_BIN": str(self.root / "bin"),
            "WORK_DIR": str(self.root / "tmp"),
            "FAKE": str(self.root / "bin"),
            **more,
        }
        result = subprocess.run(
            ["bash", str(KAFKA / "files/provision.sh")],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return result.returncode, result.stdout + result.stderr

    def answer(self, tool: str, *lines: str) -> None:
        text = "\n".join(lines) + "\n"
        name = "configs.sh-topics" if tool == "topic-configs" else f"{tool}.sh"
        (self.root / "bin" / f"kafka-{name}.txt").write_text(text, encoding="utf-8")

    def calls(self) -> list[str]:
        log = self.root / "bin/log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.fixture
def provision(tmp_path: Path) -> Provision:
    return Provision(tmp_path)


def declaration(service: str) -> list[str]:
    """Return the lines that the library chart writes for a fixture."""
    values = yaml.safe_load((FIXTURES / f"{service}.yaml").read_text(encoding="utf-8"))
    kafka = values["vilna-service"]["kafka"]
    lines = []
    for topic in kafka.get("topics", []):
        settings = ",".join(f"{k}={v}" for k, v in sorted(topic["config"].items()))
        lines.append(f"topic {topic['name']} {topic['partitions']} {settings or '-'}")
    for user in kafka["users"]:
        rates = f"{user['producerByteRate']} {user['consumerByteRate']}"
        lines.append(f"user {user['name']} {rates}")
    for acl in kafka["acls"]:
        operations = ",".join(acl["operations"])
        what = f"{acl['type']} {acl['pattern']} {acl['name']}"
        lines.append(f"acl {acl['user']} {what} {operations}")
    return lines


SERVICES = sorted(path.stem for path in FIXTURES.glob("*.yaml"))


@pytest.mark.parametrize("service", SERVICES)
def test_what_a_service_declares_today_is_allowed(
    provision: Provision, service: str
) -> None:
    code, output = provision.run(service, *declaration(service))
    assert code == 0, output
    # A line of the declaration may need two calls (a new user has a quota too).
    assert re.search(r"^changes: [1-9]\d*$", output, re.MULTILINE), output
    log = "\n".join(provision.calls())
    assert "--delete" not in log and "--remove" not in log
    # No password reaches a command line.
    assert "b" * 32 not in log and "a" * 32 not in log
    # A name that the certificate has.
    calls = [line for line in provision.calls() if "--bootstrap-server" in line]
    assert calls and all("kafka.kafka.svc:9093" in line for line in calls)


@pytest.mark.parametrize("service", sorted(GRANTS["owners"]))
@pytest.mark.parametrize("operation", ["Read", "Write", "All"])
def test_no_service_reaches_a_topic_of_another_without_a_grant(
    provision: Provision, service: str, operation: str
) -> None:
    """S5.6: every service entry against every other, and against the wildcard."""
    user = GRANTS["owners"][service]["users"][0]
    foreign = [
        f"{prefix}private.v1"
        for other, owned in GRANTS["owners"].items()
        if other != service
        for prefix in owned["topicPrefixes"]
    ]
    lines = [f"acl {user} topic literal {name} {operation}" for name in foreign]
    lines += [f"acl {user} topic prefixed {name[:-10]} {operation}" for name in foreign]
    lines += [f"acl {user} topic literal * {operation}"]
    code, output = provision.run(service, f"user {user} 1048576 1048576", *lines)
    assert code == 1 and provision.calls() == []
    refused = [line for line in output.splitlines() if "belongs to another" in line]
    assert len(refused) == len(lines), output


@pytest.mark.parametrize("grant", GRANTS["grants"], ids=lambda g: g["topic"])
def test_a_grant_never_lets_a_consumer_write(
    provision: Provision, grant: dict[str, Any]
) -> None:
    owners = GRANTS["owners"].items()
    service = next(name for name, own in owners if grant["consumer"] in own["users"])
    user = f"user {grant['consumer']} 1048576 1048576"
    line = f"acl {grant['consumer']} topic literal {grant['topic']}"
    assert provision.run(service, user, f"{line} Read,Describe")[0] == 0
    code, output = provision.run(service, user, f"{line} Write")
    assert code == 1 and "only these operations are allowed" in output


def test_an_unchanged_declaration_changes_nothing(provision: Provision) -> None:
    """S27.3, with answers in the format that Kafka 4.3.2 printed in the drill."""
    provision.answer(
        "topics",
        "Topic: user.events.v1\tTopicId: erWAaEwZRCyk1ACpnh3zuQ\tPartitionCount: 3"
        "\tReplicationFactor: 1\tConfigs: min.insync.replicas=1,retention.ms=86400000",
        "\tTopic: user.events.v1\tPartition: 0\tLeader: 0\tReplicas: 0\tIsr: 0",
    )
    provision.answer(
        "acls",
        "Current ACLs for resource `ResourcePattern(resourceType=TOPIC, "
        "name=user.events.v1, patternType=LITERAL)`: ",
        " \t(principal=User:user-service, host=*, operation=WRITE, "
        "permissionType=ALLOW)",
    )
    provision.answer(
        "configs",
        "Quota configs for user-principal 'user-service' are "
        "consumer_byte_rate=1.048576E7, producer_byte_rate=1048576.0",
    )
    provision.answer(
        "topic-configs",
        "Dynamic configs for topic user.events.v1 are:",
        "  retention.ms=86400000 sensitive=false "
        "synonyms={DYNAMIC_TOPIC_CONFIG:retention.ms=86400000}",
        "  follower.x=1 sensitive=false synonyms={}",
    )
    lines = (
        "topic user.events.v1 3 retention.ms=86400000",
        "user user-service 1048576 10485760",
        "acl user-service topic literal user.events.v1 Write",
    )
    code, output = provision.run("user-service", *lines)
    assert (code, output.splitlines()[-1]) == (0, "changes: 0"), output
    assert provision.calls() == []
    fewer = lines[0].replace(" 3 ", " 2 ")
    code, output = provision.run("user-service", fewer, *lines[1:])
    assert code == 1 and "has 3 partitions and cannot get fewer" in output
    code, output = provision.run("user-service", *lines[1:])
    assert code == 1 and "this Job deletes nothing" in output


def test_a_setting_that_is_not_declared_any_more_is_removed(
    provision: Provision,
) -> None:
    provision.answer("topics", "Topic: user.a.v1\tTopicId: x\tPartitionCount: 1")
    provision.answer(
        "topic-configs",
        "Dynamic configs for topic user.b.v1 are:",
        "Dynamic configs for topic user.a.v1 are:",
        "  cleanup.policy=compact sensitive=false synonyms={}",
        "  retention.ms=1 sensitive=false synonyms={}",
        "  follower.x=1 sensitive=false synonyms={}",
    )
    topic = "topic user.a.v1 1 retention.ms=2"
    code, output = provision.run("user-service", topic)
    assert code == 0 and output.splitlines()[-1] == "changes: 2", output
    added, removed = provision.calls()
    assert added.endswith("--entity-name user.a.v1 --add-config retention.ms=2")
    assert removed.endswith("--entity-name user.a.v1 --delete-config cleanup.policy")


def test_a_right_that_is_not_declared_any_more_is_removed(
    provision: Provision,
) -> None:
    resource = "ResourcePattern(resourceType={}, name={}, patternType=LITERAL)"
    entry = "\t(principal=User:{}, host=*, operation={}, permissionType=ALLOW)"
    provision.answer(
        "acls",
        f"Current ACLs for resource `{resource.format('TOPIC', 'iam.events.v1')}`: ",
        entry.format("user-service", "DESCRIBE_CONFIGS"),
        entry.format("iam-control", "READ"),
        f"Current ACLs for resource `{resource.format('CLUSTER', 'kafka-cluster')}`: ",
        entry.format("user-service", "DESCRIBE"),
    )
    user = "user user-service 1048576 1048576"
    code, output = provision.run("user-service", user)
    assert code == 0, output
    removed = [line for line in provision.calls() if "--remove" in line]
    assert len(removed) == 2 and not any("iam-control" in line for line in removed)
    topic = next(line for line in removed if "--topic iam.events.v1" in line)
    assert "--operation DescribeConfigs" in topic
    assert "--allow-principal User:user-service" in topic
    assert any("--cluster" in line for line in removed)


def test_a_right_that_the_job_does_not_know_stops_it(provision: Provision) -> None:
    provision.answer(
        "acls",
        "for resource `ResourcePattern(resourceType=TOPIC, name=x, patternType=ANY)`",
        "(principal=User:user-service, host=*, operation=NEW, permissionType=ALLOW)",
    )
    code, output = provision.run("user-service", "user user-service 1024 1024")
    assert code == 1 and "cannot remove the ACL" in output


def test_the_password_that_was_checked_is_the_one_that_is_used(
    provision: Provision,
) -> None:
    """The file follows the Secret, so it may change while the Job runs."""
    tool = provision.root / "bin/kafka-topics.sh"
    evil = provision.root / "users/user-service"
    swap = f"printf 'x\"\\nsasl.jaas.config=evil' > {evil}\n"
    keep = 'cp "$WORK_DIR/provision/user" "$FAKE/seen" 2>/dev/null || true\n'
    text = FAKE_TOOL.replace("#!/bin/bash\n", f"#!/bin/bash\n{swap}{keep}")
    tool.write_text(text, encoding="utf-8")
    code, output = provision.run("user-service", "user user-service 1024 1024")
    assert code == 0, output
    assert "evil" in evil.read_text(encoding="utf-8")
    seen = (provision.root / "bin/seen").read_text(encoding="utf-8")
    assert "b" * 32 in seen and "evil" not in seen


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("topic user.a.v1 1 -", "needs retention.ms or retention.bytes"),
        ("topic user.a.v1 1 cleanup.policy=delete", "needs retention.ms"),
        ("topic user.a.v1 1 retention.ms=1,max.message.bytes=1048577", "not allowed"),
        ("topic user.a.v1 1 retention.ms=7776000001", "is not allowed"),
        ("topic user.a.v1 1 retention.bytes=2147483649", "is not allowed"),
        ("topic user.a.v1 1 retention.ms=1,retention.ms=2", "is set twice"),
        (
            "topic user.a.v1 1 retention.ms=1,segment.ms=3599999",
            "segment.ms=3599999 is",
        ),
        ("topic user.a.v1 1 retention.ms=1,segment.bytes=1048575", "is not allowed"),
        ("topic user.a.v1 1 retention.ms=1,max.compaction.lag.ms=3599999", "9999 is"),
        ("topic user.a.v1 1 retention.ms=1,min.compaction.lag.ms=7776000001", "01 is"),
        ("user user-service 104857601 1024", "bad byte rate"),
    ],
)
def test_one_service_cannot_take_everything(
    provision: Provision, line: str, reason: str
) -> None:
    code, output = provision.run("user-service", line)
    assert code == 1 and reason in output


def test_every_owner_uses_prefixes_that_no_other_owner_has() -> None:
    for key in ("topicPrefixes", "groupPrefixes", "transactionalPrefixes"):
        found = [
            (name, service)
            for service, owned in GRANTS["owners"].items()
            for name in owned.get(key, [])
        ]
        for name, service in found:
            assert "*" not in name
            for other, owner in found:
                assert owner == service or not other.startswith(name), (name, other)
    users = [name for owned in GRANTS["owners"].values() for name in owned["users"]]
    assert len(users) == len(set(users)) and "admin" not in users
    for item in GRANTS["grants"]:
        assert item["consumer"] in users
        assert set(item["operations"]) <= {"Read", "Describe"}


@pytest.mark.parametrize("name", ["kafka", "valkey"])
def test_the_add_ons_are_pinned_and_off_in_local(name: str) -> None:
    pin = load("platform/versions.yaml")["addons"][name]
    values = load(f"platform/addons/{name}/values.yaml")
    assert values["enabled"] is False
    image = values["image"]
    images = [image, values["tlsCopy"]["image"]]
    exporter = values.get("exporter", {})
    images[1:1] = [exporter[k] for k in ("image", "probeImage") if k in exporter]
    keys = {"name": "repository", "tag": "tag", "digest": "digest"}
    assert pin["images"] == [{k: i[v] for k, v in keys.items()} for i in images]
    chart = load(f"platform/addons/{name}/Chart.yaml")
    assert image["tag"].split("-")[0] == chart["appVersion"]
    for env, home in (("local", name), ("test", f"{name}-test"), ("prod", name)):
        merged = {**values, **load(f"platform/addons/{name}/values-{env}.yaml")}
        assert merged["enabled"] is (env != "local"), env
        assert merged["namespace"] == home, env
        assert merged["clientEnv"] == ("test" if env == "test" else "prod"), env
    spaces = load("platform/addons/namespaces/values.yaml")["namespaces"]
    for home in (name, f"{name}-test"):
        assert spaces[home] == {"enabled": False}
    # Each cluster has only its own one (docs/platform-tree.md, "Switch-on order").
    for env, wanted in (("test", {f"{name}-test"}), ("prod", {name})):
        live = load(f"platform/addons/namespaces/values-{env}.yaml")["namespaces"]
        assert {name, f"{name}-test"} & set(live) == wanted, env


def test_the_job_of_the_services_uses_the_image_of_the_brokers() -> None:
    image = load("platform/addons/kafka/values.yaml")["image"]
    job = load("charts/vilna-service/values.yaml")["kafka"]["image"]
    assert job == {"repository": image["repository"], "digest": image["digest"]}
    allowed = load("platform/addons/admission-policies/values.yaml")["images"]["kafka"]
    assert f"{image['repository']}@{image['digest']}" in allowed


@pytest.mark.parametrize("name", ["kafka", "valkey"])
def test_the_project_has_no_secret_and_only_the_rights_of_the_copy(name: str) -> None:
    spec = load(f"platform/projects/addon-{name}.yaml")["spec"]
    assert "clusterResourceWhitelist" not in spec
    kinds = {item["kind"] for item in spec["namespaceResourceWhitelist"]}
    assert not kinds & {"Secret", "Job"}
    pins = load(f"platform/rbac/{name}.yaml")
    assert pins["local"] == []
    for env, home in (("test", f"{name}-test"), ("prod", name)):
        role, binding = pins[env]
        assert role["metadata"]["namespace"] == home
        assert role["rules"] == [
            {
                "apiGroups": [""],
                "resources": ["secrets"],
                "resourceNames": [f"{name}-tls"],
                "verbs": ["create", "patch"],
            }
        ]
        account = {"kind": "ServiceAccount", "name": "tls-copy", "namespace": home}
        assert binding["subjects"] == [account]


def test_no_operator_of_kafka_and_no_way_in_from_outside() -> None:
    """S5.3: no Strimzi CRD, no external listener, no route to a data namespace."""
    for path in (ROOT / "platform").rglob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        assert "strimzi.io" not in text, path
    for name in ("kafka", "valkey"):
        for path in (ADDONS / name / "templates").glob("*.yaml"):
            text = path.read_text(encoding="utf-8")
            for word in ("NodePort", "LoadBalancer", "externalIPs", "hostPort"):
                assert word not in text, (path, word)
            assert "HTTPRoute" not in text and "hostNetwork" not in text, path


def test_the_e2e_covers_every_service_with_a_declaration() -> None:
    me = importlib.import_module("platform_messaging_e2e")
    assert sorted(me.SERVICES) == SERVICES
    users = {name: tuple(GRANTS["owners"][name]["users"]) for name in SERVICES}
    assert me.KAFKA_USERS == users
    values = load("platform/addons/valkey/values.yaml")["users"]
    names = {item["name"] for store in values.values() for item in store}
    assert set(me.VALKEY_USERS) == names


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
def test_the_tenancy_drill_syncs_the_job_of_the_library(tmp_path: Path) -> None:
    """The policy vilna-kafka-tenant admits no other Job, so an old copy fails there."""
    chart = tmp_path / "consumer"
    shutil.copytree(ROOT / "tests/charts/vilna-service-consumer", chart)
    library = chart / "charts" / "vilna-service"
    shutil.copytree(ROOT / "charts/vilna-service", library, dirs_exist_ok=True)
    values = ROOT / "tests/fixtures/platform/messaging/notification-service.yaml"
    argv = ["helm", "template", "x", str(chart), "--namespace", "kafka-test"]
    argv += ["--values", str(values)]
    text = subprocess.run(argv, check=True, capture_output=True, text=True).stdout
    text = text.replace("notification-service", "fixture-t24")
    jobs = [i for i in yaml.safe_load_all(text) if i and i["kind"] == "Job"]
    fixture = load("tests/fixtures/platform/tenancy/src/t24-kafka/job.yaml")
    # The hash comes from the values, so only its form is compared.
    names = [item["metadata"]["name"] for item in (fixture, jobs[0])]
    assert all(re.fullmatch("provision-fixture-t24-[0-9a-f]{10}", x) for x in names)
    assert fixture["spec"] == {**jobs[0]["spec"], "suspend": True}


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
def test_the_chart_renders_the_grants_that_the_tests_use() -> None:
    argv = ["helm", "template", "kafka", str(KAFKA), "--set", "enabled=true"]
    argv += ["--set", "exporter.enabled=true"]
    argv += ["--values", str(KAFKA / "values-prod.yaml")]
    text = subprocess.run(argv, capture_output=True, text=True, check=True).stdout
    maps = {
        doc["metadata"]["name"]: doc["data"]
        for doc in yaml.safe_load_all(text)
        if doc and doc["kind"] == "ConfigMap"
    }
    lines = maps["kafka-grants"]["grants"].strip().split("\n")
    assert sorted(lines) == sorted(grant_lines())


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
@pytest.mark.parametrize("name", ["admin", "kafka-exporter"])
def test_no_service_owns_a_user_of_the_platform(tmp_path: Path, name: str) -> None:
    chart = tmp_path / "kafka"
    shutil.copytree(KAFKA, chart)
    grants = yaml.safe_load((KAFKA / "files/grants.yaml").read_text(encoding="utf-8"))
    grants["owners"]["user-service"]["users"].append(name)
    (chart / "files/grants.yaml").write_text(yaml.safe_dump(grants), encoding="utf-8")
    argv = ["helm", "template", "kafka", str(chart), "--set", "enabled=true"]
    argv += ["--values", str(chart / "values-prod.yaml")]
    result = subprocess.run(argv, capture_output=True, text=True, check=False)
    assert result.returncode and f"{name} belongs to the platform" in result.stderr


# ------------------------------------------------------- user of the Kafka metrics

DENIED = "org.apache.kafka.common.errors.SaslAuthenticationException: failed"


class ExporterUser:
    """The script exporter-user.sh with a stand-in for the tools of Kafka."""

    def __init__(self, root: Path) -> None:
        self.root = root
        for name in ("user", "admin", "tls", "bin", "tmp"):
            (root / name).mkdir()
        (root / "admin/password").write_text("a" * 32, encoding="utf-8")
        (root / "user/password").write_text("b" * 32, encoding="utf-8")
        tool = FAKE_TOOL.replace(
            "case",
            'if [[ -f "$FAKE/login" && "$*" == *-user/kafka-exporter* ]]; then\n'
            '  cat "$FAKE/login" >&2; exit 1\nfi\ncase',
            1,
        )
        for name in ("topics", "acls", "configs"):
            path = root / "bin" / f"kafka-{name}.sh"
            path.write_text(tool, encoding="utf-8")
            path.chmod(0o755)

    def run(self) -> tuple[int, str]:
        env = {
            "PATH": os.environ["PATH"],
            "BOOTSTRAP": "kafka.kafka.svc:9093",
            "EXPORTER_ROOT": str(self.root),
            "KAFKA_BIN": str(self.root / "bin"),
            "WORK_DIR": str(self.root / "tmp"),
            "FAKE": str(self.root / "bin"),
        }
        result = subprocess.run(
            ["bash", str(KAFKA / "files/exporter-user.sh")],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return result.returncode, result.stdout + result.stderr

    def write(self, name: str, text: str) -> None:
        (self.root / name).write_text(text, encoding="utf-8")

    def calls(self) -> list[str]:
        log = self.root / "bin/log"
        lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return [re.sub(r"--bootstrap.*?exporter-user/", "", line) for line in lines]


@pytest.fixture
def exporter_user(tmp_path: Path) -> ExporterUser:
    return ExporterUser(tmp_path)


RIGHTS = [
    "kafka-acls.sh admin --add --allow-principal User:kafka-exporter "
    f"--operation Describe --{kind} *"
    for kind in ("topic", "group")
]


def test_the_user_of_the_metrics_is_made_in_a_running_kafka(
    exporter_user: ExporterUser,
) -> None:
    exporter_user.write("bin/login", DENIED)
    code, output = exporter_user.run()
    assert code == 0 and output.endswith("changes: 3\n")
    alter, *rights = exporter_user.calls()
    assert alter.startswith("kafka-configs.sh admin --alter --entity-type users")
    assert "--entity-name kafka-exporter --add-config-file" in alter
    assert rights == RIGHTS
    assert "b" * 32 not in output + alter


def test_the_user_of_the_metrics_is_left_alone_when_it_works(
    exporter_user: ExporterUser,
) -> None:
    # The format that Kafka 4.3.2 prints.
    entry = "(principal=User:kafka-exporter, host=*, operation=DESCRIBE,"
    entry += " permissionType=ALLOW)"
    exporter_user.write("bin/kafka-acls.sh.txt", f"\t{entry}\n")
    assert exporter_user.run() == (0, "changes: 0\n")
    assert exporter_user.calls() == []


@pytest.mark.parametrize("password", ["", "short", "b" * 30 + '"; x', "b" * 129])
def test_an_empty_or_bad_password_changes_no_user(
    exporter_user: ExporterUser, password: str
) -> None:
    exporter_user.write("user/password", password)
    exporter_user.write("bin/login", DENIED)
    code, output = exporter_user.run()
    assert code == 1 and "nothing was changed" in output
    assert exporter_user.calls() == []


def test_a_broken_connection_is_not_a_wrong_password(
    exporter_user: ExporterUser,
) -> None:
    exporter_user.write("bin/login", "org.apache.kafka.TimeoutException: no node")
    code, output = exporter_user.run()
    assert code == 1 and "cannot check the login" in output
    assert exporter_user.calls() == []


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_metrics_never_restart_a_broker(env: str) -> None:
    def render(*more: str) -> str:
        argv = ["helm", "template", "kafka", str(KAFKA), *more]
        argv += ["--values", str(KAFKA / f"values-{env}.yaml")]
        argv += ["--show-only", "templates/statefulset.yaml"]
        return subprocess.run(argv, capture_output=True, text=True, check=True).stdout

    on = ("--set", "exporter.enabled=true", "--set", "sealed.exporter=AgBmaXh0dXJl")
    assert render(*on) == render("--set", "exporter.enabled=false")


# ------------------------------------------------------------- start of the cache

# `answers` has one line per round: what the Sentinels say, the role and the number of
# keys of the peer; `-` is no answer. The last line stays. Every sleep is a new round.
FAKE_VALKEY = """#!/bin/sh
round=$(($(cat "$FAKE/time") / 2 + 1))
line="$(sed -n "${round}p" "$FAKE/answers")"
[ -n "$line" ] || line="$(tail -n 1 "$FAKE/answers")"
set -- $line "$*"
case "$4" in
  *get-master-addr-by-name*) answer="$1" ;;
  *" role") answer="$2" ;;
  *" dbsize") answer="$3" ;;
esac
[ "$answer" = - ] || echo "$answer"
"""
ZERO = "valkey-0.example"
ONE = "valkey-1.example"


def start_cache(root: Path, pod: str, *answers: str) -> tuple[int, str, int]:
    """Run the real cache.sh; return its exit code, its primary and its seconds."""
    tools = {
        "valkey-cli": FAKE_VALKEY,
        "valkey-server": "#!/bin/sh\n",
        "timeout": '#!/bin/sh\nshift\nexec "$@"\n',
        "sleep": '#!/bin/sh\necho $(($(cat "$FAKE/time") + $1)) > "$FAKE/time"\n',
        "date": '#!/bin/sh\ncat "$FAKE/time"\n',
    }
    for name, text in tools.items():
        (root / name).write_text(text, encoding="utf-8")
        (root / name).chmod(0o755)
    (root / "time").write_text("0", encoding="utf-8")
    (root / "answers").write_text("\n".join(answers) + "\n", encoding="utf-8")
    for name in ("config", "acl", "run"):
        (root / name).mkdir()
    (root / "acl/platform").write_text("a" * 32, encoding="utf-8")
    (root / "config/cache.users").write_text("", encoding="utf-8")
    files = ROOT / "platform/addons/valkey/files"
    for name in ("cache.sh", "common.sh", "store.conf"):
        text = (files / name).read_text(encoding="utf-8")
        text = text.replace("/etc/valkey", str(root)).replace(
            "/run/valkey", f"{root}/run"
        )
        (root / "config" / name).write_text(text, encoding="utf-8")
    env = {"PATH": f"{root}:/usr/bin:/bin", "FAKE": str(root), "POD_NAME": pod}
    env |= {"DOMAIN": "example", "REPLICAS": "2"}
    argv = ["sh", str(root / "config/cache.sh")]
    done = subprocess.run(  # nosec B603
        argv, env=env, capture_output=True, text=True, check=False, timeout=60
    )
    conf = root / "run/valkey.conf"
    text = conf.read_text(encoding="utf-8") if conf.is_file() else ""
    found = [x.split()[1] for x in text.splitlines() if x.startswith("replicaof")]
    spent = int((root / "time").read_text(encoding="utf-8"))
    return done.returncode, "".join(found), spent


@pytest.mark.parametrize(
    ("pod", "answers", "primary", "seconds"),
    [
        ("valkey-1", [f"{ZERO} - -"], ZERO, 0),
        # The drill on GitHub: no answer first, then a peer with data, then a failover.
        ("valkey-0", ["- - -", f"{ZERO} slave 5", f"{ONE} master 5"], ONE, 4),
        ("valkey-0", ["- slave 5", "- slave 5", "- master 5"], ONE, 4),
        ("valkey-1", [f"{ONE} slave 5", f"{ZERO} master 5"], ZERO, 2),
        # A new cache: the peer follows already and has nothing to lose.
        ("valkey-0", ["- - -", f"{ZERO} slave 0"], "", 2),
        # The peer is gone.
        ("valkey-0", [f"{ZERO} - -"], "", 30),
        # The peer has data and is silent for a moment only.
        ("valkey-0", [f"{ZERO} slave 5"] * 10 + [f"{ZERO} - -"], "", 48),
    ],
)
def test_a_pod_of_the_cache_never_empties_a_peer_with_data(
    tmp_path: Path, pod: str, answers: list[str], primary: str, seconds: int
) -> None:
    assert start_cache(tmp_path, pod, *answers) == (0, primary, seconds)


@pytest.mark.parametrize(
    "answers", ["- - -", "- slave 0", f"{ZERO} slave 5", f"{ZERO} slave -"]
)
def test_a_pod_of_the_cache_stops_when_it_would_have_to_guess(
    tmp_path: Path, answers: str
) -> None:
    code, primary, seconds = start_cache(tmp_path, "valkey-0", answers)
    assert (code, primary, seconds) == (1, "", 90)


# ------------------------------------------------------- user of the metrics of Valkey

FAKE_SERVER = """#!/bin/sh
echo "$*" >> "$FAKE/log"
case "$*" in
  *"-h away.example"*) echo "Could not connect" >&2; exit 1 ;;
  *"-h late.example"*"acl list")
    [ "$(grep -c "late.example.*acl list" "$FAKE/log")" -ge 3 ] || exit 1
    cat "$FAKE/users" ;;
  *"acl list") cat "$FAKE/users" ;;
  *"-h refuses.example"*) echo "ERR no" ;;
  *) echo OK ;;
esac
"""
PASSWORD = "e" * 24


@pytest.fixture
def metrics_user(tmp_path: Path) -> Callable[..., tuple[int, str, list[str]]]:
    """Run the real exporter-user.sh; return its exit code, output and changes."""
    tools = {"valkey-cli": FAKE_SERVER, "timeout": '#!/bin/sh\nshift\nexec "$@"\n'}
    tools["sleep"] = "#!/bin/sh\n"
    for name, text in tools.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    service = "user user-service on #0 ~us:* resetchannels -@all +get\n"
    (tmp_path / "users").write_text(service, encoding="utf-8")

    def run(*pods: str, own: str = PASSWORD) -> tuple[int, str, list[str]]:
        for name, text in {"platform": "p" * 24, "exporter": own}.items():
            (tmp_path / name).mkdir(exist_ok=True)
            (tmp_path / name / "password").write_text(text, encoding="utf-8")
        env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "FAKE": str(tmp_path)}
        env |= {"SECRETS": str(tmp_path), "DOMAIN": "example"}
        argv = ["sh", str(VALKEY / "files/exporter-user.sh"), *pods]
        done = subprocess.run(  # nosec B603
            argv, env=env, capture_output=True, text=True, check=False, timeout=60
        )
        log = tmp_path / "log"
        lines = log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
        text = done.stdout + done.stderr
        assert PASSWORD not in text + "".join(lines) and "p" * 24 not in "".join(lines)
        return done.returncode, text, [x for x in lines if not x.endswith("acl list")]

    return run


def test_the_metrics_get_one_user_with_two_rights(
    metrics_user: Callable[..., tuple[int, str, list[str]]], tmp_path: Path
) -> None:
    code, text, changes = metrics_user("valkey-0", "valkey-history-0")
    # printf %s "$PASSWORD" | sha256sum
    digest = "06d0fefb1dec95440c204430f4071dec05f9bf467031409aa3262b7c2031216c"
    rule = f"acl setuser exporter reset on #{digest} +info +cluster|info"
    assert (code, text) == (0, "valkey-0: changed\nvalkey-history-0: changed\n")
    # Only this user, so no login of a service can change.
    assert [line.partition(" acl ")[2] for line in changes] == [rule[4:]] * 2
    # What Valkey 9.2.2 listed after that command.
    listed = f"user exporter on #{digest} resetchannels -@all +info +cluster|info\n"
    with (tmp_path / "users").open("a", encoding="utf-8") as users:
        users.write(listed)
    (tmp_path / "log").unlink()
    assert metrics_user("valkey-0") == (0, "valkey-0: no change\n", [])


@pytest.mark.parametrize("own", ["", "e" * 23, "e" * 129, "e" * 24 + ";", "p" * 24])
def test_a_bad_password_of_the_metrics_changes_nothing(
    metrics_user: Callable[..., tuple[int, str, list[str]]], tmp_path: Path, own: str
) -> None:
    code, text, _changes = metrics_user("valkey-0", own=own)
    assert code == 1 and "nothing was changed" in text
    assert not (tmp_path / "log").exists()


def test_one_silent_pod_does_not_stop_the_others(
    metrics_user: Callable[..., tuple[int, str, list[str]]],
) -> None:
    # The network rules of the new pod of the Job come late.
    assert metrics_user("late")[:2] == (0, "late: changed\n")
    code, text, _changes = metrics_user("away", "refuses", "valkey-1")
    assert code == 1 and "valkey-1: changed" in text
    assert "away does not answer" in text and "refuses refused the user" in text


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_metrics_change_nothing_that_runs_in_a_store(env: str) -> None:
    def render(*more: str) -> dict[tuple[str, str], Any]:
        argv = ["helm", "template", "valkey", str(VALKEY), *more]
        argv += ["--values", str(VALKEY / f"values-{env}.yaml")]
        text = subprocess.run(argv, capture_output=True, text=True, check=True).stdout
        items = [item for item in yaml.safe_load_all(text) if item]
        return {(item["kind"], item["metadata"]["name"]): item for item in items}

    off = render()
    on = render("--set", "exporter.enabled=true", "--set", "sealed.exporter=AgBmaXh0")
    assert {key: on[key] for key in off} == off
    assert ("CronJob", "exporter-user") in on and (
        "CronJob",
        "exporter-user",
    ) not in off


# ------------------------------------------------- login of the gateway in the cache

# Keeps the user of each pod as the last command wrote it.
FAKE_ACL = """#!/bin/sh
echo "$*" >> "$FAKE/log"
pod="${3%%.*}"
case "$*" in
  *"-h away.example"*) exit 1 ;;
  *"acl getuser"*) cat "$FAKE/user-$pod" 2>/dev/null || true ;;
  *"-h refuses.example"*) echo "ERR modifier '#$HASH'" >&2; exit 1 ;;
  *"acl setuser"*) echo "$*" > "$FAKE/user-$pod"; echo OK ;;
esac
"""
HASH = "0a" * 32
MARK = "1b" * 32
CACHE_RULES = "resetchannels ~rl:* -@all +@read"
SENTINEL_RULES = "resetkeys resetchannels &+switch-master -@all +hello"


@pytest.fixture
def gateway_login(tmp_path: Path) -> Callable[..., tuple[int, str, list[str]]]:
    """Run the real gateway-login.sh; return its exit code, output and changes."""
    tools = {"valkey-cli": FAKE_ACL, "timeout": '#!/bin/sh\nshift\nexec "$@"\n'}
    # Sealed Secrets opens the newest value while the script waits.
    tools["sleep"] = '#!/bin/sh\n[ ! -f "$FAKE/next" ] || mv "$FAKE/next" "$MARKED"\n'
    for name, text in tools.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    for name in ("acl", "rules"):
        (tmp_path / name).mkdir()
    marked = tmp_path / "acl/_sealed"
    marked.write_text(MARK, encoding="utf-8")
    (tmp_path / "acl/platform").write_text("p" * 24, encoding="utf-8")
    (tmp_path / "acl/api-gateway-service").write_text(HASH, encoding="utf-8")
    for name, rules in {"cache": CACHE_RULES, "sentinel": SENTINEL_RULES}.items():
        text = f"user-service +get\napi-gateway-service {rules}\n"
        (tmp_path / f"rules/{name}.users").write_text(text, encoding="utf-8")

    def run(*pods: str, sealed: str = MARK) -> tuple[int, str, list[str]]:
        env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "FAKE": str(tmp_path)}
        env |= {"SECRETS": str(tmp_path), "RULES": str(tmp_path / "rules")}
        env |= {"DOMAIN": "example", "LOGIN": "api-gateway-service"}
        env |= {"SEALED": sealed, "MARKED": str(marked), "HASH": HASH}
        argv = ["sh", str(VALKEY / "files/gateway-login.sh"), *pods]
        done = subprocess.run(  # nosec B603
            argv, env=env, capture_output=True, text=True, check=False, timeout=60
        )
        log = tmp_path / "log"
        lines = log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
        text = done.stdout + done.stderr
        assert HASH not in text and "p" * 24 not in text + "".join(lines)
        return done.returncode, text, [x for x in lines if "acl setuser" in x]

    return run


def test_the_gateway_gets_its_login_with_the_rules_of_the_start(
    gateway_login: Callable[..., tuple[int, str, list[str]]],
) -> None:
    pods = ("valkey-0", "valkey-sentinel-2")
    code, text, changes = gateway_login(*pods)
    assert (code, text) == (0, "valkey-0: changed\nvalkey-sentinel-2: changed\n")
    user = f"acl setuser api-gateway-service reset on #{HASH}"
    assert [line.partition("--no-auth-warning ")[2] for line in changes] == [
        f"{user} {CACHE_RULES}",
        f"{user} {SENTINEL_RULES}",
    ]
    assert "-p 6379" in changes[0] and "-p 26379" in changes[1]
    same = "valkey-0: no change\nvalkey-sentinel-2: no change\n"
    assert gateway_login(*pods)[:2] == (0, same)


def test_the_gateway_waits_until_its_sealed_login_is_open(
    gateway_login: Callable[..., tuple[int, str, list[str]]], tmp_path: Path
) -> None:
    code, text, changes = gateway_login("valkey-0", sealed="2c" * 32)
    assert (code, changes) == (1, []) and "is not open yet" in text
    (tmp_path / "next").write_text("2c" * 32, encoding="utf-8")
    assert gateway_login("valkey-0", sealed="2c" * 32)[0] == 0
    # A Secret that a person made has no mark.
    (tmp_path / "acl/_sealed").unlink()
    assert gateway_login("valkey-0", sealed="")[0] == 0


@pytest.mark.parametrize(
    ("file", "text"),
    [
        ("acl/platform", "p" * 23),
        ("acl/platform", "p" * 24 + ";"),
        ("acl/api-gateway-service", ""),
        ("acl/api-gateway-service", HASH.upper()),
        ("acl/api-gateway-service", HASH + "0"),
        ("rules/sentinel.users", "user-service +get\n"),
        ("rules/cache.users", "api-gateway-service\n"),
    ],
)
def test_a_bad_login_of_the_gateway_changes_nothing(
    gateway_login: Callable[..., tuple[int, str, list[str]]],
    tmp_path: Path,
    file: str,
    text: str,
) -> None:
    (tmp_path / file).write_text(text, encoding="utf-8")
    code, output, _changes = gateway_login("valkey-0")
    assert code == 1 and "nothing was changed" in output
    assert not (tmp_path / "log").exists()


def test_one_server_without_the_login_fails_the_job_only(
    gateway_login: Callable[..., tuple[int, str, list[str]]],
) -> None:
    code, text, _changes = gateway_login("away", "refuses", "valkey-1")
    assert code == 1 and "valkey-1: changed" in text
    assert "away does not answer" in text and "refuses refused the login" in text


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")
@pytest.mark.parametrize("env", ["test", "prod"])
def test_the_login_of_the_gateway_restarts_no_store(env: str) -> None:
    def render(on: str) -> dict[tuple[str, str], Any]:
        argv = ["helm", "template", "valkey", str(VALKEY)]
        argv += ["--values", str(VALKEY / f"values-{env}.yaml")]
        argv += ["--set", f"gatewayLogin.enabled={on}"]
        text = subprocess.run(argv, capture_output=True, text=True, check=True).stdout
        items = [item for item in yaml.safe_load_all(text) if item]
        return {(item["kind"], item["metadata"]["name"]): item for item in items}

    off, on = render("false"), render("true")
    changed = {key for key in on if on[key] != off.get(key)}
    assert set(off) <= set(on)
    assert changed & set(off) == {("SealedSecret", "valkey-acl")}
    assert ("CronJob", "gateway-login-sync") in changed
