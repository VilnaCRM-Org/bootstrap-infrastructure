"""The declaration of a service for Kafka against the rights file (S7.6, issue 449).

The real ``provision.sh`` and the real ``grants.yaml`` judge every case here.
"""

from __future__ import annotations

import base64
import copy
import importlib
import io
import json
import subprocess
import sys
import urllib.error
from collections.abc import Callable
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sk = importlib.import_module("service_kafka")
messaging = importlib.import_module("test_platform_messaging")

HEAD = "b" * 40
FIXTURES = ROOT / "tests/fixtures/platform/messaging"
SERVICES = sorted(path.stem for path in FIXTURES.glob("*.yaml"))
WORKFLOW = ROOT / ".github/workflows/service-ci.yml"


def fixture(service: str) -> Any:
    return yaml.safe_load((FIXTURES / f"{service}.yaml").read_text(encoding="utf-8"))


class Api:
    """Answers like GitHub with the values files of one commit."""

    def __init__(self, repo: str, **files: Any) -> None:
        self.prefix = f"https://api.github.com/repos/{repo}/contents/deploy/chart/"
        self.commit = f"https://api.github.com/repos/{repo}/git/commits/{HEAD}"
        self.lost = False
        self.files = {
            f"{name.replace('_', '-')}.yaml": (
                text if isinstance(text, str) else yaml.safe_dump(text)
            )
            for name, text in files.items()
        }

    def __call__(self, message: Any, timeout: float) -> io.BytesIO:
        assert message.get_method() == "GET" and timeout > 0
        if message.full_url == self.commit:
            if self.lost:
                raise urllib.error.HTTPError("u", 404, "x", Message(), None)
            return io.BytesIO(b"{}")
        assert message.full_url.startswith(self.prefix)
        name, _, commit = message.full_url.removeprefix(self.prefix).partition("?ref=")
        assert commit == HEAD
        if name not in self.files:
            raise urllib.error.HTTPError("u", 404, "x", Message(), None)
        content = base64.b64encode(self.files[name].encode()).decode()
        return io.BytesIO(json.dumps({"content": content, "sha": "blob"}).encode())


def run(service: str, capsys: Any, **files: Any) -> tuple[int, str]:
    repo = f"VilnaCRM-Org/{service}"
    argv = ["--repo", repo, "--head", HEAD]
    code = sk.main(argv, {"GH_TOKEN": "test"}, Api(repo, **files))
    captured = capsys.readouterr()
    assert bool(captured.err) == (code == 1)
    return code, captured.out + captured.err


@pytest.mark.parametrize("service", SERVICES)
def test_what_a_service_declares_today_is_allowed(service: str, capsys: Any) -> None:
    code, text = run(service, capsys, values=fixture(service))
    assert (code, text) == (0, "allowed: test, prod\n")


@pytest.mark.parametrize("service", SERVICES)
def test_the_lines_are_those_of_the_job(service: str) -> None:
    lines, _users = sk.declaration(fixture(service)["vilna-service"]["kafka"])
    assert lines == messaging.declaration(service)
    assert sk.grant_lines(messaging.GRANTS) == messaging.grant_lines()


def test_a_whole_number_may_have_a_decimal_point() -> None:
    kafka = fixture("user-service")["vilna-service"]["kafka"]
    lines = sk.declaration(kafka)
    kafka["topics"][0]["partitions"] = float(kafka["topics"][0]["partitions"])
    kafka["users"][0]["producerByteRate"] = float(kafka["users"][0]["producerByteRate"])
    assert sk.declaration(kafka) == lines
    for wrong in (3.5, float("inf"), float("nan"), True):
        kafka["topics"][0]["partitions"] = wrong
        with pytest.raises(sk.DeclarationError):
            sk.declaration(kafka)


@pytest.mark.parametrize(
    "files",
    [
        {},
        {"values": ""},
        {"values": {"vilna-service": None}},
        {"values": {"vilna-service": {"kafka": {"enabled": False, "topics": 1}}}},
    ],
)
def test_a_service_without_kafka_passes(files: Any, capsys: Any) -> None:
    code, text = run("website", capsys, **files)
    assert (code, text) == (0, "nothing is declared for Kafka\n")


def test_a_missing_commit_is_not_a_service_without_kafka(capsys: Any) -> None:
    api = Api("VilnaCRM-Org/website")
    api.lost = True
    argv = ["--repo", "VilnaCRM-Org/website", "--head", HEAD]
    assert sk.main(argv, {"GH_TOKEN": "test"}, api) == 1
    assert "nothing is declared" not in capsys.readouterr().out


def acl(**more: Any) -> dict[str, Any]:
    own = {"user": "user-service", "type": "topic", "name": "iam.events.v1"}
    return {**own, "pattern": "literal", "operations": ["Read"], **more}


Change = Callable[[dict[str, Any]], Any]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda k: k["acls"].append(acl()), "no grant names it"),
        (
            lambda k: k["acls"].append(acl(type="group", name="iam-relay")),
            "the group does not belong to user-service",
        ),
        (
            lambda k: k["topics"][0].update(name="iam.events.v1"),
            "does not belong to user-service",
        ),
        (
            lambda k: k["users"][0].update(name="iam-control"),
            "user iam-control does not belong to user-service",
        ),
        (lambda k: k["topics"][0].pop("config"), "needs retention.ms"),
        (lambda k: k["acls"][0].pop("operations"), "only these operations"),
        # What could add a line or leave the folder never reaches the script.
        (lambda k: k["topics"][0].update(name="user.a.v1 1 -\nuser x"), "not allowed"),
        (lambda k: k["topics"][0].update(partitions=True), "partitions: 'True'"),
        (lambda k: k["topics"][0].update(config=[]), "topic user.events.v1 needs"),
        (lambda k: k["topics"][0].update(config=["x"]), "config must be a map"),
        (lambda k: k["users"][0].update(name="User"), "is no name of a user"),
        (lambda k: k["users"][0].update(name="../x"), "not allowed"),
        (lambda k: k["acls"][0].update(operations="Read"), "must be a list"),
        (lambda k: k.update(topics={"a": 1}), "kafka.topics must be a list"),
        (lambda k: k.update(topics=["a"]), "kafka.topics must be a list"),
    ],
)
def test_the_rights_file_decides(change: Change, reason: str, capsys: Any) -> None:
    values = fixture("user-service")
    change(values["vilna-service"]["kafka"])
    code, text = run("user-service", capsys, values=values)
    assert code == 1 and reason in text, text
    assert all(line.startswith("::error::") for line in text.splitlines())


def test_a_granted_topic_of_another_service_is_allowed(capsys: Any) -> None:
    values = fixture("notification-service")
    acls = values["vilna-service"]["kafka"]["acls"]
    foreign = next(item for item in acls if item["name"] == "iam.events.v1")
    assert run("notification-service", capsys, values=values)[0] == 0
    foreign["operations"] = ["Read", "Write"]
    code, text = run("notification-service", capsys, values=values)
    assert code == 1 and "only these operations are allowed: Read Describe" in text


def test_each_environment_is_judged_with_its_own_values(capsys: Any) -> None:
    base = fixture("user-service")
    more = copy.deepcopy(base["vilna-service"]["kafka"]["acls"]) + [acl()]
    wrong = {"vilna-service": {"kafka": {"acls": more}}}
    code, text = run("user-service", capsys, values=base, values_prod=wrong)
    assert code == 1 and "::error::prod: refused:" in text and "test:" not in text
    off = {"vilna-service": {"kafka": {"enabled": False}}}
    assert run("user-service", capsys, values=base, values_prod=off) == (
        0,
        "allowed: test\n",
    )
    # Null removes a key, as in Helm.
    gone = {"vilna-service": {"kafka": None}}
    code, text = run(
        "user-service", capsys, values=base, values_prod=gone, values_test=gone
    )
    assert "nothing is declared" in text


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ("a: [", "no valid YAML"),
        ("[]", "must be a map"),
        ("vilna-service: x", "must be a map"),
        ("vilna-service: {kafka: [1]}", "kafka must be a map"),
        ("vilna-service: {name: crm, kafka: {enabled: true}}", "must be user-service"),
    ],
)
def test_values_that_cannot_be_read_fail(values: str, reason: str, capsys: Any) -> None:
    code, text = run("user-service", capsys, values=values)
    assert code == 1 and reason in text


@pytest.mark.parametrize(
    ("repo", "head", "token"),
    [
        ("someone/user-service", HEAD, "t"),
        ("VilnaCRM-Org/user-service", "main", "t"),
        ("VilnaCRM-Org/user-service", HEAD, ""),
    ],
)
def test_only_a_commit_of_our_repositories(repo: str, head: str, token: str) -> None:
    def never(*_: Any, **__: Any) -> None:
        raise AssertionError("asked GitHub")

    argv = ["--repo", repo, "--head", head]
    assert sk.main(argv, {"GH_TOKEN": token}, never) == 1


def test_the_script_gets_no_token_and_may_not_hang(capsys: Any) -> None:
    kafka = fixture("user-service")["vilna-service"]["kafka"]
    seen: dict[str, Any] = {}

    def broken(argv: list[str], **options: Any) -> Any:
        seen.update(options)
        return subprocess.CompletedProcess(argv, 127, "", "no such file")

    problems = sk.judge(ROOT, "user-service", kafka, broken)
    assert problems == ["provision.sh failed: no such file"]
    assert not any("TOKEN" in name for name in seen["env"])

    def slow(argv: list[str], **_: Any) -> Any:
        raise subprocess.TimeoutExpired(argv, 1)

    repo = "VilnaCRM-Org/user-service"
    api = Api(repo, values=fixture("user-service"))
    argv = ["--repo", repo, "--head", HEAD]
    assert sk.main(argv, {"GH_TOKEN": "t"}, api, slow) == 1
    assert "timed out" in capsys.readouterr().err


def test_the_job_runs_only_code_of_our_main() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    job = yaml.safe_load(text)["jobs"]["kafka-grants"]
    assert job["name"] == "Kafka grants"
    assert "if" not in job and "continue-on-error" not in str(job)
    assert job["permissions"] == {"contents": "read"}
    checkout, compare = job["steps"]
    assert checkout["with"] == {
        "repository": "VilnaCRM-Org/bootstrap-infrastructure",
        "ref": "refs/heads/main",
        "persist-credentials": False,
    }
    assert '"$EVENT" != pull_request_target' in compare["run"]
    assert "${{" not in compare["run"] and '--head "$HEAD"' in compare["run"]
    assert job["env"]["HEAD"] == "${{ github.event.pull_request.head.sha }}"
