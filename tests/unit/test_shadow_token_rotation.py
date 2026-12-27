"""Tests of the rotation of the shadow tokens (S37.5): no network, no real token."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import sys
import urllib.error
from datetime import date, datetime, timedelta
from email.message import Message
from http.client import BadStatusLine
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography import x509

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import _cluster_secrets_keys as keys  # noqa: E402
import platform_tree as pt  # noqa: E402
import shadow_token_rotation as rotation  # noqa: E402
from _release_http import GitHub  # noqa: E402

TODAY = date(2027, 1, 20)
TOKEN = "verify-shadow"
WORKFLOW = REPO / ".github" / "workflows" / "shadow-token-rotation.yml"


class FixedDay(datetime):
    """A clock that stands still, so a run over midnight UTC changes no result."""

    @classmethod
    def now(cls, tz: Any = None) -> FixedDay:
        return cls(TODAY.year, TODAY.month, TODAY.day, 12, tzinfo=tz)


@pytest.fixture(autouse=True)
def fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rotation, "datetime", FixedDay)


@pytest.fixture(scope="module")
def sealing() -> tuple[Any, x509.Certificate]:
    return keys.new_sealing()


@pytest.fixture
def tree(tmp_path: Path, sealing: Any) -> Path:
    """A repository where the shadow canary is on in test for the website."""
    platform = tmp_path / "platform"
    shutil.copytree(REPO / "platform", platform, ignore=shutil.ignore_patterns("*.tgz"))
    edge = platform / "addons/edge/values-test.yaml"
    edge.write_text(
        edge.read_text()
        + "\nshadow:\n  enabled: true\n  tokens:\n"
        + '    verify-shadow: {current: "AgOld"}\n'
        + '    qa-agents-shadow: {current: "AgQa", previous: "AgQaOld"}\n'
    )
    values = platform / "addons/observability/values-test.yaml"
    document = yaml.safe_load(values.read_text())
    document.setdefault("rules", {})["shadowTokens"] = {
        TOKEN: str(TODAY - timedelta(days=9)),
        "qa-agents-shadow": str(TODAY - timedelta(days=1)),
    }
    values.write_text(yaml.safe_dump(document))
    versions = platform / "versions.yaml"
    text = versions.read_text()
    for addon in ("edge", "observability"):
        old = yaml.safe_load(text)["addons"][addon]["chart"]["digest"]
        text = text.replace(old, pt.tree_digest(platform / "addons" / addon))
    versions.write_text(text)
    tenant = platform / "tenancy/tenants/website.yaml"
    tenant.write_text(tenant.read_text() + "\nshadow: {test: true, prod: false}\n")
    clusters = tmp_path / "pulumi/clusters"
    clusters.mkdir(parents=True)
    shutil.copy(REPO / "pulumi/clusters/cluster-secrets.json", clusters)
    config = {rotation_key(): keys.fingerprint(sealing[1])}
    for name in ("Pulumi.rehearsal.yaml", "Pulumi.main.yaml"):
        (clusters / name).write_text(yaml.safe_dump({"config": config}))
    return tmp_path


def rotation_key() -> str:
    import _cluster_secrets_contract as contract

    return contract.FINGERPRINT_KEY


def refusal(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", status, "x", Message(), None)


class Hub:
    """GitHub and the site behind one opener."""

    def __init__(self, tree: Path) -> None:
        self.main = {
            str(path.relative_to(tree)): path.read_text()
            for path in tree.rglob("values*.yaml")
        }
        self.main["platform/versions.yaml"] = (
            tree / "platform/versions.yaml"
        ).read_text()
        self.states: list[Any] = [{"merged": True, "state": "closed"}]
        self.site: list[int | None] = [200]
        # The answer for the random value that comes before each real one.
        self.random: list[int] = [403]
        self.real = False
        self.calls: list[tuple[str, str, Any]] = []
        self.asked: list[tuple[str, dict[str, str]]] = []

    def sent(self, end: str) -> Any:
        return next(body for _, path, body in self.calls if path.endswith(end))

    def __call__(self, message: Any, timeout: float) -> Any:
        assert timeout > 0
        url = message.full_url
        if not url.startswith("https://api.github.com/"):
            self.asked.append((url, dict(message.headers)))
            answers: list[Any] = self.site if self.real else self.random
            status = answers.pop(0) if len(answers) > 1 else answers[0]
            self.real = not self.real and status == 403
            if status is None:
                raise OSError("no route")
            if status == 0:
                raise BadStatusLine("x")
            if status != 200:
                raise refusal(status)
            return io.BytesIO(b"")
        path = url.partition("/bootstrap-infrastructure/")[2]
        body = json.loads(message.data) if message.data else None
        self.calls.append((message.get_method(), path, body))
        return io.BytesIO(json.dumps(self.answer(path)).encode())

    def answer(self, path: str) -> Any:
        if path.startswith("contents/"):
            import base64

            name = path.removeprefix("contents/").partition("?")[0]
            if name not in self.main:
                raise refusal(404)
            text = base64.b64encode(self.main[name].encode()).decode()
            return {"type": "file", "encoding": "base64", "content": text, "sha": "b"}
        if path.startswith("pulls/"):
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            if isinstance(state, int):
                raise refusal(state)
            return state
        if path.startswith("git/commits/"):
            return {"tree": {"sha": "base-tree"}}
        return {"sha": "new", "number": 7}


class Clock:
    """Time that only moves in ``sleep``."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def hub(tree: Path, monkeypatch: pytest.MonkeyPatch) -> Hub:
    clock = Clock()
    fields = rotation.Proposal.__dataclass_fields__
    init = rotation.Proposal.__init__

    def fast(self: Any, *args: Any) -> None:
        init(self, *args, clock=clock, sleep=clock.sleep)

    assert {"clock", "sleep"} <= set(fields)
    monkeypatch.setattr(rotation.Proposal, "__init__", fast)
    return Hub(tree)


@pytest.fixture
def given(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """What the holders got."""
    calls: list[Any] = []

    def run(argv: Any, **options: Any) -> Any:
        calls.append((argv, options["input"], options["env"]["GH_TOKEN"]))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(rotation.subprocess, "run", run)
    return calls


def start(tree: Path, hub: Hub, sealing: Any, mode: str, **more: str) -> int:
    env = {
        "GH_TOKEN": "here",
        "HOLDER_TOKEN": "holder",
        "GITHUB_SHA": "a" * 40,
        "SEALING_CERT_PEM": keys.cert_pem(sealing[1]),
    }
    argv = ["--root", str(tree), mode]
    if mode != "check":
        token = more.pop("token", TOKEN)
        argv += ["--environment", more.pop("environment", "test"), "--token", token]
    return rotation.main(argv, env | more, hub)


def tokens(tree: Path) -> dict[str, Any]:
    text = (tree / "platform/addons/edge/values-test.yaml").read_text()
    return yaml.safe_load(text)["shadow"]["tokens"]


def unsealed(sealing: Any, ciphertext: str) -> str:
    """Open the ciphertext as the controller does."""
    import base64
    import struct

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    data = base64.b64decode(ciphertext)
    (size,) = struct.unpack(">H", data[:2])
    oaep = padding.OAEP(
        padding.MGF1(hashes.SHA256()), hashes.SHA256(), b"edge/shadow-guard"
    )
    key = sealing[0].decrypt(data[2 : 2 + size], oaep)
    return AESGCM(key).decrypt(bytes(12), data[2 + size :], None).decode()


def test_rotate_gives_the_value_only_after_the_guard_accepts_it(
    tree: Path, hub: Hub, given: list[Any], sealing: Any, capsys: Any
) -> None:
    hub.states = [502, {"merged": False, "state": "open"}, {"merged": True}]
    # A site that lets a random value pass has no guard in front of it.
    hub.random = [429, 403]
    hub.site = [403, 0, None, 503, 404]
    assert start(tree, hub, sealing, "rotate") == 0
    ((argv, value, credential),) = given
    assert argv == [
        *("gh", "secret", "set", "VERIFY_SHADOW_TOKEN", "--env", "deployed-verify"),
        *("--repo", "VilnaCRM-Org/website"),
    ]
    assert re.fullmatch(r"[0-9a-f]{64}", value) and credential == "holder"
    # The guard got it five times, each time after a random one, in the header of this
    # class and on the test site.
    assert {url for url, _ in hub.asked} == {"https://vilnacrmtest.com/"}
    sent = [headers["X-vilna-shadow"] for _, headers in hub.asked]
    assert sent[2::2] == [value] * 5
    assert value not in sent[:1] + sent[1::2] and len(set(sent)) == 7
    assert tokens(tree)[TOKEN]["previous"] == "AgOld"
    assert unsealed(sealing, tokens(tree)[TOKEN]["current"]) == value
    dates = rotation.Tokens(tree, "test").dates()
    assert dates[TOKEN] == TODAY and dates["qa-agents-shadow"] < TODAY
    for addon in ("edge", "observability"):
        pins = yaml.safe_load((tree / "platform/versions.yaml").read_text())
        digest = pins["addons"][addon]["chart"]["digest"]
        assert digest == pt.tree_digest(tree / "platform/addons" / addon)
    # The value is in the mask command, and nowhere else that leaves the process.
    out = capsys.readouterr().out
    assert out.startswith(f"::add-mask::{value}\n") and out.count(value) == 1
    assert value not in json.dumps(hub.calls)


def test_the_pull_request_has_only_the_three_files(
    tree: Path, hub: Hub, given: list[Any], sealing: Any
) -> None:
    assert start(tree, hub, sealing, "rotate") == 0
    files = {item["path"]: item for item in hub.sent("git/trees")["tree"]}
    assert set(files) == {
        "platform/versions.yaml",
        "platform/addons/edge/values-test.yaml",
        "platform/addons/observability/values-test.yaml",
    }
    commit = hub.sent("git/commits")
    assert commit["parents"] == ["a" * 40]
    pull = hub.sent("pulls")
    assert pull["base"] == "main" and pull["title"] == commit["message"]
    assert len(pull["title"]) <= 100
    ref = hub.sent("git/refs")["ref"]
    assert ref == f"refs/heads/{pull['head']}"


def test_a_token_of_the_agents_goes_to_qa_hooks(
    tree: Path, hub: Hub, given: list[Any], sealing: Any
) -> None:
    assert start(tree, hub, sealing, "repeat", token="qa-agents-shadow") == 0
    ((argv, _, _),) = given
    assert argv[3:] == [
        *("QA_SHADOW_TOKEN", "--env", "qa-agents"),
        *("--repo", "VilnaCRM-Org/qa-hooks"),
    ]
    # `repeat` keeps the value that the holder still has.
    assert tokens(tree)["qa-agents-shadow"]["previous"] == "AgQaOld"


@pytest.mark.parametrize(
    ("states", "site", "message"),
    [
        ([{"merged": False, "state": "closed"}], [200], "#7 is not merged"),
        ([{"merged": False, "state": "open"}], [200], "#7 is not merged"),
        ([{"merged": True}], [403], "does not accept"),
    ],
)
def test_a_rotation_that_stops_leaves_the_holder_alone(
    tree: Path,
    hub: Hub,
    given: list[Any],
    sealing: Any,
    capsys: Any,
    states: Any,
    site: Any,
    message: str,
) -> None:
    hub.states, hub.site = states, site
    assert start(tree, hub, sealing, "rotate") == 1
    error = capsys.readouterr().err
    assert message in error and "still valid" in error
    assert given == []


def test_retire_waits_a_day_and_empties_the_old_value(
    tree: Path, hub: Hub, given: list[Any], sealing: Any, capsys: Any
) -> None:
    assert start(tree, hub, sealing, "retire", token="qa-agents-shadow") == 1
    assert "is needed until" in capsys.readouterr().err
    assert start(tree, hub, sealing, "retire") == 0
    assert "nothing to do" in capsys.readouterr().out and not hub.calls
    path = tree / "platform/addons/observability/values-test.yaml"
    old, day = str(TODAY - timedelta(days=1)), str(TODAY - timedelta(days=2))
    path.write_text(path.read_text().replace(old, day))
    hub.main["platform/addons/observability/values-test.yaml"] = path.read_text()
    assert start(tree, hub, sealing, "retire", token="qa-agents-shadow") == 0
    assert tokens(tree)["qa-agents-shadow"] == {"current": "AgQa", "previous": ""}
    assert "pull/7" in capsys.readouterr().out and given == []
    changed = {item["path"] for item in hub.sent("git/trees")["tree"]}
    assert "platform/addons/observability/values-test.yaml" not in changed


@pytest.mark.parametrize(
    ("more", "message"),
    [
        ({"token": "qa-agents-shadow"}, "retire the old value"),
        ({"token": "qa-agents-synthetic"}, "is not in use in test"),
        ({"environment": "prod"}, "no service has the shadow canary in prod"),
        ({"SEALING_CERT_PEM": "x"}, "is not a certificate"),
        ({"GH_TOKEN": ""}, "GH_TOKEN and GITHUB_SHA"),
        ({"HOLDER_TOKEN": ""}, "HOLDER_TOKEN"),
    ],
)
def test_a_request_that_cannot_work_changes_nothing(
    tree: Path,
    hub: Hub,
    given: list[Any],
    sealing: Any,
    capsys: Any,
    more: Any,
    message: str,
) -> None:
    before = tokens(tree)
    assert start(tree, hub, sealing, "rotate", **more) == 1
    assert message in capsys.readouterr().err
    assert tokens(tree) == before and not hub.calls and not given


def test_another_certificate_is_refused(tree: Path, hub: Hub, capsys: Any) -> None:
    assert start(tree, hub, keys.new_sealing(), "rotate") == 1
    assert "not the committed one" in capsys.readouterr().err


def test_a_changed_layout_of_the_values_is_refused(
    tree: Path, hub: Hub, sealing: Any, capsys: Any
) -> None:
    path = tree / "platform/addons/edge/values-test.yaml"
    text = path.read_text()
    path.write_text(
        text.replace(
            'verify-shadow: {current: "AgOld"}', "verify-shadow:\n      current: AgOld"
        )
    )
    assert start(tree, hub, sealing, "rotate") == 1
    assert "exactly one line" in capsys.readouterr().err


def test_a_digest_that_is_there_twice_is_refused(
    tree: Path, hub: Hub, sealing: Any, capsys: Any
) -> None:
    path = tree / "platform/versions.yaml"
    digest = yaml.safe_load(path.read_text())["addons"]["edge"]["chart"]["digest"]
    path.write_text(path.read_text() + f"# {digest}\n")
    assert start(tree, hub, sealing, "rotate") == 1
    assert "digest of edge is not unique" in capsys.readouterr().err


def test_check_fails_after_30_days(
    tree: Path, hub: Hub, sealing: Any, capsys: Any
) -> None:
    assert start(tree, hub, sealing, "check") == 0
    assert f"test {TOKEN}: 9 days" in capsys.readouterr().out
    path = tree / "platform/addons/observability/values-test.yaml"
    old = str(TODAY - timedelta(days=9))
    path.write_text(path.read_text().replace(old, str(TODAY - timedelta(days=31))))
    assert start(tree, hub, sealing, "check") == 1
    assert f"{TOKEN} in test is 31 days old" in capsys.readouterr().err
    path.write_text(path.read_text().replace(str(TODAY - timedelta(days=31)), "soon"))
    assert start(tree, hub, sealing, "check") == 1
    assert "soon" in capsys.readouterr().err


def test_the_committed_tree_has_no_token() -> None:
    assert rotation.main(["check"], {}, None) == 0


def test_a_file_that_main_does_not_have_is_sent(tree: Path, hub: Hub) -> None:
    del hub.main["platform/versions.yaml"]
    changed = rotation._changed(tree, GitHub("t", hub), "a" * 40)
    assert set(changed) == {"platform/versions.yaml"}


def test_prod_has_places_of_its_own() -> None:
    places = {
        rotation.holder(token, environment)
        for token in rotation.TOKENS
        for environment in rotation.ENVIRONMENTS
    }
    assert len(places) == 6 and ("qa-agents", "QA_SHADOW_TOKEN_PROD") in places
    # The reusable workflow reads these two.
    text = (REPO / ".github/workflows/deployed-verify.yml").read_text("utf-8")
    for environment in rotation.ENVIRONMENTS:
        store, secret = rotation.holder("verify-shadow", environment)
        assert f"'{store}'" in text and f"secrets.{secret} " in text


def test_the_workflow_offers_what_the_script_knows_and_never_keeps_its_output() -> None:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    inputs = document[True]["workflow_dispatch"]["inputs"]
    assert set(inputs["token"]["options"]) == set(rotation.TOKENS)
    assert tuple(inputs["environment"]["options"]) == rotation.ENVIRONMENTS
    job = document["jobs"]["rotate"]
    assert job["environment"] == "shadow-token-rotation"
    assert job["permissions"] == {"contents": "read"}
    waits = rotation.MERGE_WAIT + rotation.GUARD_WAIT
    assert waits / 60 + 5 <= job["timeout-minutes"] < 60
    last = job["steps"][-1]["run"]
    assert "tee" not in last and ">" not in last and "GITHUB_STEP_SUMMARY" not in last
    minted = [
        step["with"] for step in job["steps"] if "app-token" in step.get("uses", "")
    ]
    rights = [{key for key in step if key.startswith("permission-")} for step in minted]
    assert rights == [
        {"permission-contents", "permission-pull-requests"},
        {"permission-environments"},
    ]


def test_dates_are_days() -> None:
    assert date.fromisoformat("2027-01-10") + rotation.OVERLAP == date(2027, 1, 12)


def test_repeat_never_ends_the_only_value_of_the_holder(
    tree: Path, hub: Hub, given: list[Any], sealing: Any, capsys: Any
) -> None:
    before = tokens(tree)[TOKEN]
    assert not before.get("previous")
    assert start(tree, hub, sealing, "repeat") == 1
    assert "nothing of verify-shadow to repeat" in capsys.readouterr().err
    assert tokens(tree)[TOKEN] == before and not hub.calls and not given
