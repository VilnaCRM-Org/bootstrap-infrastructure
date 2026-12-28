"""Unit tests of the close-out checks (epic E11)."""

from __future__ import annotations

import io
import json
import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import close_out  # noqa: E402

TEMPLATE = (ROOT / ".github/ISSUE_TEMPLATE/close_out.md").read_text("utf-8")
BODY = TEMPLATE.split("---\n", 2)[2]


def _issue(ticked: str = "", record: str = "2026-12-24, run 1") -> str:
    """The body of the real template with people, a repository and ticked steps."""
    body = BODY.replace(
        "- Repository:", "- Repository: `VilnaCRM-Org/crm-infrastructure`"
    )
    body = body.replace("- Done by:", "- Done by: @first")
    body = body.replace("- Second reviewer:", "- Second reviewer: @second")
    for number in ticked:
        body = re.sub(
            rf"- \[ \] (\*\*C{number}\*\*.*\n  - Record:)", rf"- [x] \1 {record}", body
        )
    return body


def _repository(
    root: Path, files: dict[str, str | bytes], listed: object = None
) -> Path:
    """A git repository with tracked files and an optional list of references."""
    if listed is not None:
        files = {**files, str(close_out.LIST): json.dumps(listed)}
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    return root


# The list of a test names AWS itself, so it lists itself, as the real one does.
OWN = {"kind": "guard", "paths": [str(close_out.LIST)], "reason": "why"}


def _entry(**changes: object) -> dict[str, object]:
    return {"kind": "in use", "paths": ["a/*"], "reason": "why", **changes}


@pytest.mark.parametrize("ticked", ["", "1", "123", "123456789"])
def test_an_issue_in_order_has_no_finding(ticked: str) -> None:
    assert list(close_out.issue_problems(_issue(ticked))) == []


def test_github_line_ends_and_a_large_x_are_read() -> None:
    body = _issue("12").replace("[x]", "[X]").replace("\n", "\r\n")
    assert list(close_out.issue_problems(body)) == []


def test_a_new_issue_from_the_template_only_lacks_its_repository() -> None:
    (finding,) = close_out.issue_problems(BODY)
    assert finding.startswith("Repository: '' is none of api-gateway")


def test_a_step_out_of_order_is_named() -> None:
    assert list(close_out.issue_problems(_issue("1245"))) == [
        "C4 is ticked before C3",
        "C5 is ticked before C3",
    ]


@pytest.mark.parametrize("record", [" ", "TODO", "<!-- 2026-12-24, fill in -->"])
def test_a_tick_needs_a_record(record: str) -> None:
    assert list(close_out.issue_problems(_issue("12", record))) == [
        "C1 is ticked without a record that has a date",
        "C2 is ticked without a record that has a date",
    ]


def test_an_issue_inside_a_comment_is_no_issue() -> None:
    findings = list(close_out.issue_problems(f"<!--\n{_issue('123456789')}\n--> done"))
    assert "the steps are not C1 to C9, each once and in order" in findings


def test_an_empty_record_does_not_take_the_next_line() -> None:
    body = _issue("1").replace("  - Record: 2026-12-24, run 1\n", "")
    assert list(close_out.issue_problems(body)) == [
        "C1 is ticked without a record that has a date"
    ]


@pytest.mark.parametrize(
    "change",
    [
        ("**C3**", "**C4**"),
        ("**C9**", "**C10**"),
        ("- [ ] **C5**", "- **C5**"),
    ],
)
def test_a_missing_or_renamed_step_is_refused(change: tuple[str, str]) -> None:
    findings = list(close_out.issue_problems(_issue().replace(*change)))
    assert findings == ["the steps are not C1 to C9, each once and in order"]


@pytest.mark.parametrize(
    ("old", "new", "finding"),
    [
        ("@second", "@First", "Second reviewer: the same person as Done by"),
        ("@second", "", "Second reviewer: no login like @name"),
        ("@first", "somebody", "Done by: no login like @name"),
    ],
)
def test_two_different_persons_are_needed(old: str, new: str, finding: str) -> None:
    assert list(close_out.issue_problems(_issue("1").replace(old, new))) == [finding]


def test_a_live_repository_is_no_legacy_one() -> None:
    body = _issue().replace("crm-infrastructure", "crm")
    (finding,) = close_out.issue_problems(body)
    assert finding.startswith("Repository: 'crm' is none of")


def test_the_issue_is_read_from_stdin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(_issue("2")))
    assert close_out.main(["issue", "-"]) == 1
    output = capsys.readouterr()
    assert output.err == "error: C2 is ticked before C1\n"
    assert output.out == "1 findings\n"


def _workflow(root: Path, text: str) -> Path:
    path = root / ".github" / "workflows" / "a.yml"
    path.parent.mkdir(parents=True)
    path.write_text(f"on: push\n{text}\n")
    return path


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("x: ${{ secrets.old_key }}", "old_key"),
        ("x: ${{ secrets . OLD_KEY || vars.OTHER }}", "OLD_KEY"),
        ("x: ${{ secrets['OLD_KEY'] }}", "OLD_KEY"),
        ("x: ${{ vars[a.b == 'c' && 'OLD_KEY' || 'NEW'] }}", "OLD_KEY"),
        ("x: ${{ vars[(a || (b && 'c')) == 'c' && 'NEW' || 'OLD_KEY'] }}", "OLD_KEY"),
        ("x: ${{ vars[a && 'NEW' || (b) == 'c' && 'OLD_KEY' || 'N'] }}", "OLD_KEY"),
        ("x: ${{ vars[a && 'NEW' || b == 'c' && 'N' || 'OLD_KEY'] }}", "OLD_KEY"),
        ("run: gh secret set OLD_KEY --body x", "OLD_KEY"),
        ("run: gh api repos/a/b/actions/variables/OLD_KEY", "OLD_KEY"),
    ],
)
def test_a_name_with_a_reader_is_blocked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], line: str, name: str
) -> None:
    path = _workflow(tmp_path, line)
    assert close_out.main(["names", "--root", str(tmp_path), "FIRST", "OLD_KEY"]) == 1
    assert capsys.readouterr().err == f"error: {path}:2: reads {name}\n"


@pytest.mark.parametrize(
    "line",
    [
        "secrets: inherit",
        "secrets: 'inherit'",
        '"secrets": "inherit"',
        "secrets: # all\n  inherit",
        "x: ${{ toJSON(secrets) }}",
        "x: ${{ join(secrets.*, ',') }}",
        "x: ${{ secrets[matrix.name] }}",
        "x: ${{ vars [matrix.name] }}",
        "x: ${{ secrets[matrix.name] || 'DEFAULT' }}",
        "x: ${{ secrets[matrix.name] != '' && 'YES' || 'NO' }}",
        "x: ${{ secrets[format('{0}_KEY', 'OLD')] }}",
        "x: ${{ secrets[a && b || c && 'NEW' || 'NEWER'] }}",
        "x: ${{ secrets[a && 'NEW' || b && c || 'NEWER'] }}",
        "x: ${{ vars[a && 'NEW' || inputs[b && 'NEW' || 'NEWER']] }}",
        "x: ${{ vars['(' == a || inputs.n || ')' == 'x' && 'NEW' || 'NEWER'] }}",
        "x: ${{ vars[" + "a && 'NEW' || " * 2000 + "b] }}",
        "x: ${{ secrets[fromJSON(a)[0]] }}",
    ],
)
def test_a_workflow_that_may_read_every_name_blocks(tmp_path: Path, line: str) -> None:
    path = _workflow(tmp_path, line)
    assert list(close_out.name_problems(tmp_path, ["OLD_KEY"])) == [
        f"{path}:2: may read every name, look at it"
    ]


@pytest.mark.parametrize(
    "line",
    [
        "OLD_KEY: file://local",
        "OLD_KEY: ${{ secrets.NEW_KEY }}",
        "x: ${{ secrets.OLD_KEY_2 }}",
        "x: ${{ needs.a.outputs.OLD_KEY }}",
        'run: test -n "${OLD_KEY}"',
    ],
)
def test_a_local_use_of_the_same_name_does_not_block(tmp_path: Path, line: str) -> None:
    _workflow(tmp_path, line)
    assert list(close_out.name_problems(tmp_path, ["OLD_KEY"])) == []


def test_the_command_of_the_runbook_finds_no_reader_here() -> None:
    runbook = (ROOT / "docs" / "close-out.md").read_text("utf-8")
    (command,) = re.findall(
        r"close_out\.py names --root \. ((?:[A-Z_\s]|\\\n)+)", runbook
    )
    names = command.replace("\\", "").split()
    assert "PULUMI_BACKEND_URL" in names
    assert list(close_out.name_problems(ROOT, names)) == []
    assert list(close_out.name_problems(ROOT, ["R2_ACCESS_KEY_ID"])) != []


def test_a_long_comment_does_not_hang_the_check(tmp_path: Path) -> None:
    _workflow(tmp_path, f"secrets:\n  {'#' * 4000}\n  NEW_KEY: x")
    assert list(close_out.name_problems(tmp_path, ["OLD_KEY"])) == []


def test_a_wrong_folder_is_no_clean_result(tmp_path: Path) -> None:
    (finding,) = close_out.name_problems(tmp_path, ["OLD"])
    assert "no .github" in finding


def test_a_listed_mention_passes_and_a_new_one_is_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = {
        "a/r2.yml": "AWS_ACCESS_KEY_ID: r2\n",
        "b.tf": "ok\nbackend: terraform\n",
        "c.txt": "drawstring, claims\n",
        "packed.tgz": b"aws\0aws",
    }
    listed = [_entry(lines="AWS_ACCESS_KEY_ID: r2$"), OWN]
    root = _repository(tmp_path, files, listed)
    (root / "link").symlink_to("b.tf")
    subprocess.run(["git", "-C", str(root), "add", "link"], check=True)
    assert close_out.main(["references", "--root", str(root)]) == 1
    output = capsys.readouterr()
    assert output.err == "error: b.tf:2: not on the list\n"
    assert (
        output.out
        == "1 files: guard\n1 files: in use\n1 files: not on the list\n1 findings\n"
    )


@pytest.mark.parametrize(
    "line",
    [
        "import boto3",
        "from pulumi_aws import s3",
        "MY_AWS_KEY=1",
        "iam_role: x",
        "kms_key_id: x",
        "client('secretsmanager')",
    ],
)
def test_each_way_to_name_aws_is_found(tmp_path: Path, line: str) -> None:
    findings, _ = close_out.reference_problems(_repository(tmp_path, {"x": line}))
    assert findings == ["x:1: not on the list"]


def test_a_listed_file_may_not_get_another_mention(tmp_path: Path) -> None:
    text = "AWS_ACCESS_KEY_ID: r2\nuses: aws-actions/configure-aws-credentials\n"
    listed = [_entry(lines="AWS_ACCESS_KEY_ID: r2$"), OWN]
    findings, _ = close_out.reference_problems(
        _repository(tmp_path, {"a/r2.yml": text}, listed)
    )
    assert findings == ["a/r2.yml:2: not what the list describes"]


def test_an_open_entry_and_an_unused_one_are_findings(tmp_path: Path) -> None:
    listed = [_entry(kind="open"), _entry(paths=["gone.md"])]
    findings, kinds = close_out.reference_problems(
        _repository(tmp_path, {"a/x.md": "AWS\n"}, listed)
    )
    assert findings == [
        "a/x.md: 1 lines, open",
        f"{close_out.LIST}: gone.md matches nothing",
    ]
    assert kinds == {"open": 1}


OWN_IDENTITY = (
    "iam-control and iam-gateway",
    "read-iam-valkey, iam_runtime and iam-owner",
    "iam.events.v1, iam.policy.state.v1 and iam-database-ca",
    "the users iam-*",
)


@pytest.mark.parametrize("own", OWN_IDENTITY)
def test_our_own_identity_service_is_no_mention_and_hides_none(own: str) -> None:
    """The API gateway calls its parts iam-..., which has nothing to do with AWS."""
    assert close_out.REFERENCE.search(own) is None
    for more in ("an IAM role", "iam-role", "iam_role", "iam:PassRole", "KMS", "AWS"):
        assert close_out.REFERENCE.search(f"{own} and {more}"), more


@pytest.mark.parametrize(
    "text", ["--enable-iam-database-authentication", "iam.PolicyDocument()"]
)
def test_a_name_of_aws_iam_is_a_mention(text: str) -> None:
    assert close_out.REFERENCE.search(text)


@pytest.mark.parametrize(
    "name", ["EC2_INSTANCE_ID", "EBS_VOLUME_ID", "SES_SMTP_HOST", "ACM_CERTIFICATE_ARN"]
)
def test_a_service_inside_a_setting_is_a_mention(name: str) -> None:
    assert close_out.REFERENCE.search(name)


@pytest.mark.parametrize("text", ["9ec29904bc", "4d50ebs1", "sessions", "acme"])
def test_a_checksum_or_a_word_is_no_mention_of_a_service(text: str) -> None:
    assert close_out.REFERENCE.search(text) is None


@pytest.mark.parametrize(("limit", "code"), [(2, 0), (1, 1), (None, 1)])
def test_a_pull_request_may_not_add_to_an_open_file(
    tmp_path: Path, limit: int | None, code: int
) -> None:
    entry = _entry(kind="open", **({} if limit is None else {"limit": limit}))
    root = _repository(tmp_path, {"a/x.md": "AWS\nKMS\n"}, [entry, OWN])
    argv = ["references", "--root", str(root)]
    assert close_out.main([*argv, "--limits"]) == code
    # The exit check of the epic accepts no open file at all.
    assert close_out.main(argv) == 1


def test_a_repository_without_a_list_shows_everything(tmp_path: Path) -> None:
    findings, _ = close_out.reference_problems(_repository(tmp_path, {"x": "IAM\n"}))
    assert findings == ["x:1: not on the list"]


@pytest.mark.parametrize("change", [{"kind": "other"}, {"reason": ""}])
def test_an_entry_needs_a_kind_and_a_reason(
    tmp_path: Path, change: dict[str, object]
) -> None:
    path = tmp_path / "list.json"
    path.write_text(json.dumps([_entry(**change)]))
    with pytest.raises(ValueError, match="wrong kind or no reason"):
        close_out.read_list(path)


def test_the_committed_list_is_valid_and_lets_no_aws_action_in() -> None:
    entries = close_out.read_list(ROOT / close_out.LIST)
    (workflows,) = (
        e for e in entries if e.pattern == ".github/workflows/contabo-*.yml"
    )
    allowed = "AWS_ACCESS_KEY_ID: ${{ secrets.R2_ACCESS_KEY_ID }}"
    assert workflows.lines.search(allowed)
    assert not workflows.lines.search("uses: aws-actions/configure-aws-credentials@v4")
    assert not workflows.lines.search("AWS_ACCESS_KEY_ID: ${{ secrets.AWS_KEY }}")
    assert "tests/*" not in {entry.pattern for entry in entries}


def test_the_runbook_has_every_step_and_every_legacy_repository() -> None:
    runbook = (ROOT / "docs" / "close-out.md").read_text("utf-8")
    assert re.findall(r"(?m)^\*\*(C\d+)[. ]", runbook) == list(close_out.STEPS)
    assert [name for name in close_out.LEGACY if f"`{name}`" not in runbook] == []


def test_no_workflow_names_an_environment_that_the_runbook_deletes() -> None:
    runbook = (ROOT / "docs" / "close-out.md").read_text("utf-8")
    (names,) = re.findall(r"old-environments <<'END'\n(.*?)\nEND\n", runbook, re.S)
    workflows = "".join(
        path.read_text("utf-8") for path in (ROOT / ".github/workflows").glob("*.yml")
    )
    used = re.findall(r"(?m)^ *(?:environment|name): *([\w-]+)", workflows)
    assert "release" in used
    assert len(set(names.split())) == 22
    assert set(names.split()) & set(used) == set()
    kept = re.findall(
        r"`([\w-]+)`", runbook.split("**Keep every other one,**")[1][:300]
    )
    assert set(kept) & set(names.split()) == set()


def test_the_script_runs_as_a_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = str(ROOT / "scripts" / "close_out.py")
    path = tmp_path / "issue.md"
    path.write_text(_issue("1"))
    monkeypatch.setattr(sys, "argv", [script, "issue", str(path)])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(script, run_name="__main__")
    assert stopped.value.code == 0
