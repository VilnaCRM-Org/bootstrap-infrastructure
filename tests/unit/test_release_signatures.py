"""Unit tests for the signature checks of a release (S6.3)."""

from __future__ import annotations

import base64
import json
import re
import subprocess  # nosec B404
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _release_signatures as sig  # noqa: E402

SOURCE = "a" * 40
IMAGE = "ghcr.io/vilnacrm-org/website"
DIGEST = "sha256:" + "b" * 64
CHART = "ghcr.io/vilnacrm-org/charts/website@sha256:" + "c" * 64
MAIN = ["d" * 40, "e" * 40]


def statement(
    predicate: str, /, *, name: str = IMAGE, digest: str = "b" * 64, **extra: Any
) -> str:
    body = {
        "predicateType": predicate,
        "subject": [{"name": name, "digest": {"sha256": digest}}],
        **extra,
    }
    payload = base64.b64encode(json.dumps(body).encode()).decode()
    return json.dumps({"payload": payload})


class FakeRunner:
    """Answers git and cosign; ``fail`` names one argument that makes a call fail."""

    def __init__(self, fail: str = "", lines: dict[str, list[str]] | None = None):
        self.calls: list[list[str]] = []
        self.fail = fail
        self.lines = lines or {}
        self.commits = "\n".join(MAIN)

    def __call__(self, argv: Sequence[str]) -> str:
        call = list(argv)
        self.calls.append(call)
        if self.fail and self.fail in " ".join(call):
            raise sig.SignatureError(f"{call[0]} {call[1]} failed")
        if call[0] == "git":
            return self.commits + "\n"
        if call[1] == "verify-attestation":
            kind = call[call.index("--type") + 1]
            predicate = sig.ATTESTATION_TYPES[kind]
            lines = self.lines.get(kind, [statement(predicate)] * 2)
            return "\n".join(lines) + "\n\n"
        return ""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    key = tmp_path / sig.PUBLIC_KEY
    key.parent.mkdir(parents=True)
    key.write_text("key", encoding="utf-8")
    return tmp_path


def verify(
    root: Path, runner: FakeRunner, repo: str = "website"
) -> frozenset[str | None]:
    return sig.Verifier(root, runner).verify(repo, SOURCE, IMAGE, DIGEST, CHART)


def test_both_artifacts_and_all_attestations_are_checked_with_both_methods(
    root: Path,
) -> None:
    runner = FakeRunner()
    verify(root, runner)
    cosign = [call for call in runner.calls if call[0] == "cosign"]
    by_key = [call for call in cosign if "--key" in call]
    keyless = [call for call in cosign if "--key" not in call]
    for calls in (by_key, keyless):
        assert [call[1] for call in calls] == ["verify"] * 2 + [
            "verify-attestation"
        ] * 2
        assert [call[-1] for call in calls] == [
            f"{IMAGE}@{DIGEST}",
            CHART,
            f"{IMAGE}@{DIGEST}",
            f"{IMAGE}@{DIGEST}",
        ]
    for call in keyless:
        flags = dict(zip(call[2:-1:2], call[3:-1:2], strict=True))
        flags.pop("--type", None)
        identity = flags.pop("--certificate-identity-regexp")
        assert flags == {
            "--certificate-oidc-issuer": sig.ISSUER,
            "--certificate-github-workflow-repository": "VilnaCRM-Org/website",
            "--certificate-github-workflow-ref": "refs/heads/main",
            "--certificate-github-workflow-trigger": "push",
            "--certificate-github-workflow-sha": SOURCE,
        }
        base = (
            "https://github.com/VilnaCRM-Org/bootstrap-infrastructure"
            "/.github/workflows/service-publish.yml@"
        )
        for commit in (*MAIN, sig.SIGNER_FLOOR):
            assert re.search(identity, base + commit)
        for ref in ("f" * 40, "refs/heads/main", MAIN[0] + "x", ""):
            assert not re.search(identity, base + ref)
        other = base.replace("service-publish", "evil") + MAIN[0]
        assert not re.search(identity, other)
        assert not re.search(identity, "https://evil/" + base + MAIN[0])


def test_the_signer_commits_are_the_first_parents_of_main_since_the_floor(
    root: Path,
) -> None:
    runner = FakeRunner()
    commits = sig.Verifier(root, runner).signer_commits()
    assert commits == [sig.SIGNER_FLOOR, *MAIN]
    assert runner.calls[0] == [
        "git",
        "-C",
        str(root),
        "rev-list",
        "--first-parent",
        f"{sig.SIGNER_FLOOR}..HEAD",
    ]
    runner.commits = "not-a-commit"
    with pytest.raises(sig.SignatureError, match="unexpected commit list"):
        sig.Verifier(root, runner).signer_commits()


def test_the_public_key_is_the_one_of_the_publish_docs() -> None:
    docs = (ROOT / "docs/service-publish.md").read_text(encoding="utf-8")
    assert sig.PUBLIC_KEY in docs


def test_nothing_is_released_without_the_public_key(tmp_path: Path) -> None:
    runner = FakeRunner()
    with pytest.raises(sig.SignatureError, match="is missing"):
        verify(tmp_path, runner)
    assert runner.calls == []


@pytest.mark.parametrize(
    "fail",
    [
        "rev-list",
        "verify --key",
        "verify --certificate",
        "verify-attestation --key",
        "verify-attestation --certificate",
        CHART,
    ],
)
def test_every_single_failure_refuses_the_release(root: Path, fail: str) -> None:
    with pytest.raises(sig.SignatureError, match=r"^(git -C|cosign verify\S*) failed$"):
        verify(root, FakeRunner(fail=fail))


SPDX = sig.ATTESTATION_TYPES["spdxjson"]


@pytest.mark.parametrize(
    "lines",
    [
        [],
        [statement(SPDX)],
        [statement(SPDX)] * 3,
        [statement(SPDX), statement("https://example.test/other")],
        [statement(SPDX), statement(SPDX, digest="f" * 64)],
        [statement(SPDX), statement(SPDX, name="ghcr.io/vilnacrm-org/crm")],
        [statement(SPDX), statement(SPDX, subject=[])],
        [statement(SPDX), "not json"],
        [statement(SPDX), "[]"],
        [statement(SPDX), '{"other": 1}'],
        [statement(SPDX), '{"payload": "bm90IGpzb24="}'],
    ],
)
def test_attestations_must_be_two_statements_about_this_image(
    root: Path, lines: list[str]
) -> None:
    with pytest.raises(sig.SignatureError, match="do not match the image"):
        verify(root, FakeRunner(lines={"spdxjson": lines}))


SLSA = sig.ATTESTATION_TYPES["slsaprovenance1"]
RELEASED, OTHER = "sha256:" + "1" * 64, "sha256:" + "2" * 64


def build(digest: str | None) -> dict[str, Any]:
    args = {"build-arg:COMMIT_SHA": SOURCE}
    if digest is not None:
        args["build-arg:PREDECESSOR_DIGEST"] = digest
    parameters = {"request": {"args": args}}
    return {"buildDefinition": {"externalParameters": parameters}}


def built_on(digest: str | None) -> str:
    """Return provenance as BuildKit writes it for one platform."""
    return statement(SLSA, predicate=build(digest))


@pytest.mark.parametrize(
    ("lines", "found"),
    [
        ([built_on(RELEASED)] * 2, {RELEASED}),
        ([built_on(None)] * 2, {None}),
        ([statement(SLSA)] * 2, {None}),
        ([statement(SLSA, predicate=[])] * 2, {None}),
        # The platforms differ: every value is reported, so none is taken for all.
        ([built_on(RELEASED), built_on(None)], {RELEASED, None}),
        ([built_on(RELEASED), built_on(OTHER)], {RELEASED, OTHER}),
    ],
)
def test_the_predecessor_comes_from_the_provenance_of_every_platform(
    root: Path, lines: list[str], found: set[str | None]
) -> None:
    assert verify(root, FakeRunner(lines={sig.PROVENANCE: lines})) == found


def test_a_predecessor_in_another_attestation_does_not_count(root: Path) -> None:
    lines = [statement(SPDX, predicate=build(RELEASED))] * 2
    assert verify(root, FakeRunner(lines={"spdxjson": lines})) == {None}


def test_the_predecessors_of_both_methods_count(root: Path) -> None:
    class Split(FakeRunner):
        def __call__(self, argv: Sequence[str]) -> str:
            digest = RELEASED if "--key" in argv else OTHER
            self.lines = {sig.PROVENANCE: [built_on(digest)] * 2}
            return super().__call__(argv)

    assert verify(root, Split()) == {RELEASED, OTHER}


def test_run_returns_stdout_and_hides_the_output_of_a_failure() -> None:
    assert sig.run([sys.executable, "-c", "print('ok')"]) == "ok\n"
    code = "import sys; print('SENTINEL', file=sys.stderr); sys.exit(1)"
    with pytest.raises(sig.SignatureError, match="-c failed") as caught:
        sig.run([sys.executable, "-c", code])
    assert "SENTINEL" not in str(caught.value)
    with pytest.raises(sig.SignatureError, match="could not be run"):
        sig.run(["/does/not/exist", "x"])


def test_run_turns_a_timeout_into_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(*_args: Any, **_kwargs: Any) -> None:
        raise subprocess.TimeoutExpired("cosign", 1)

    monkeypatch.setattr(sig.subprocess, "run", slow)
    with pytest.raises(sig.SignatureError, match="could not be run"):
        sig.run(["cosign", "verify"])
