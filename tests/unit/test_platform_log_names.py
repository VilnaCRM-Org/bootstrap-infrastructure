"""The list of names for safe log records comes from the source of the services."""

from __future__ import annotations

import csv
import subprocess  # nosec B404 - git with fixed arguments
from pathlib import Path

import pytest
from test_platform_tree_support import ROOT

# isort: split
# The import above puts `scripts` on the path.
import close_out
import platform_log_names as names

LOCK = """[[package]]
name = "sqlx-core"

[[package]]
name = "Odd.Name"
"""
MANIFEST = '[package]\nname = "user-domain"\n'
SOURCE = r"""
fn report<'a>(error: &'a Error, sign: char) {
    tracing::warn!(%error, key = f(1, "in a field"), "the store failed, wait");
    error!("closed (twice)" /* a note, */);
    tracing::error!(
        class = [')', '"'], // a note, "with a text"
        "a long text goes on \
         in the next line",
    );
    tracing::error!("a value {error} stands in it");
    tracing::error!("a value {} stands in it", error);
    tracing::error!(error = "only a field");
    tracing::error!("a quote \" in it");
    tracing::info!("no error");
    my::error!("another macro");
    tracing::warn!(text);
    tracing::warn!();
    // error!("in a comment");
    /* error!("in a block"); /* error!("in a nested one"); */ error!("behind it"); */
    let text = "error!(\"in a text\")";
    let raw = r#"a " error!("in a raw text")"#;
    let signs = ['"', '\'', '\u{22}'];
    error!("behind all of them");
    /* no end: error!("in an open comment");
}
"""
FAILURES = r"""
const NOT_READ: &str = "the topic could not be read";
const OTHER: &str = "a constant that no failure names";

fn log(failure: &DependencyFailure, topic: &str, given: &str) {
    log_failure!(WARN, failure, "the broker gave no answer");
    log_failure!(WARN, failure, NOT_READ; topic = %topic, note = "behind the text");
    shared_logging::log_failure!(ERROR, failure, message; topic);
    log_failure!(ERROR, failure, given);
    log_failure!(ERROR, failure);
    let message = "the topic is closed; the row was \
        not kept";
    tracing::warn!("{message}");
    let message = format!("a value {topic}");
    tracing::warn!("{message}");
    let value = "a value {topic} stands in it";
    tracing::warn!("{value}");
    DependencyFailure::caused_by("kafka.metadata", Dependency::MessageBroker, error);
    DependencyFailure::caused_by("Kafka.Read", "one", "a.b c");
}
"""
FILES = {
    "Cargo.lock": LOCK,
    "crates/user/domain/Cargo.toml": MANIFEST,
    "crates/user/domain/src/lib.rs": "",
    "crates/user/domain/src/mail.rs": SOURCE,
    "crates/user/domain/src/mail/address.rs": "",
    "crates/user/domain/src/mail/tests.rs": 'error!("a text of a test");',
    "crates/user/domain/src/tests/mail.rs": "",
    "crates/user/domain/build.rs": "",
    "crates/user/domain/src/Odd Name.rs": "",
    "docs/src/other.rs": "",
}


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A service with one commit."""
    folder = tmp_path / "user-service"
    for name, text in FILES.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    who = ["-c", "user.name=test", "-c", "user.email=test@example.test"]
    commit = [*who, "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "test"]
    for argv in (["init", "--quiet"], ["add", "."], commit):
        subprocess.run(["git", "-C", str(folder), *argv], check=True)  # nosec B603 B607
    return folder


def test_the_list_holds_files_modules_and_crates(
    checkout: Path, tmp_path: Path
) -> None:
    out = tmp_path / "names.csv"
    assert names.main(["--out", str(out), str(checkout)]) == 0
    with out.open(encoding="utf-8") as file:
        rows = [tuple(row) for row in csv.reader(file)]
    head = names.git(checkout, "rev-parse", "HEAD").strip()
    assert rows == [
        ("kind", "name"),
        ("source", f"user-service@{head}"),
        ("crate", "sqlx_core"),
        ("crate", "static_web_server"),
        ("file", "crates/user/domain/src/lib.rs"),
        ("file", "crates/user/domain/src/mail.rs"),
        ("file", "crates/user/domain/src/mail/address.rs"),
        ("message", "a long text goes on in the next line"),
        ("message", "behind all of them"),
        ("message", "closed (twice)"),
        ("message", "the store failed, wait"),
        ("module", "user_domain"),
        ("module", "user_domain::mail"),
        ("module", "user_domain::mail::address"),
    ]


def test_the_texts_of_failures_are_listed_also_behind_a_name() -> None:
    assert names.messages_of(FAILURES) == {
        "the broker gave no answer",
        "the topic could not be read",
        "the topic is closed; the row was not kept",
    }


def test_operations_come_only_from_calls_that_make_a_failure() -> None:
    assert names.operations_of(FAILURES) == {"kafka.metadata"}
    source = """
        const FORWARD: &str = "upstream.forward";
        const ACTION: &str = "audit.action";
        // caused_by("in.a.comment", one)
        let host = "db.internal.example";
        let operation = "subscription.acknowledge";
        info_span!("outbox.cleanup");
        log_call_failed(target, "kubernetes.watch", &error);
        DependencyFailure::of_kind(
            FORWARD, Dependency::Upstream, kind);
    """
    assert names.operations_of(source) == {
        "kubernetes.watch",
        "subscription.acknowledge",
        "upstream.forward",
    }


@pytest.mark.parametrize(
    "source",
    [
        '/* caused_by("not.a.failure", one) */',
        '/* a /* nested */ caused_by("not.a.failure", one) */',
        'call(); // caused_by("not.a.failure", one)',
        '/// caused_by("not.a.failure", one)',
        """let a = r#"caused_by("not.a.failure", one)"#;""",
        r'let a = "caused_by(\"not.a.failure\", one)";',
        '// let operation = "not.a.failure";',
        'const FOO: &str = "not.a.failure"; let a = "caused_by(FOO, one)";',
        '/* no end caused_by("not.a.failure", one)',
    ],
)
def test_a_call_in_a_comment_or_a_string_is_no_failure(source: str) -> None:
    assert names.operations_of(source) == set()


def test_a_failure_behind_a_comment_and_a_string_still_counts() -> None:
    source = """/* one /* two */ */ let a = r#"it's"#; // three
        failure("kafka.metadata", one);"""
    assert names.operations_of(source) == {"kafka.metadata"}


def test_only_the_gateway_has_operations(checkout: Path, tmp_path: Path) -> None:
    made = 'fn f() { failure("kafka.metadata", one); }'
    (checkout / "crates/user/domain/src/lib.rs").write_text(made, encoding="utf-8")
    who = ["-c", "user.name=test", "-c", "user.email=test@example.test"]
    commit = [*who, "-c", "commit.gpgsign=false", "commit", "--quiet", "-am", "test"]
    subprocess.run(["git", "-C", str(checkout), *commit], check=True)  # nosec B603 B607
    out = tmp_path / "names.csv"
    row = "\noperation,kafka.metadata\n"
    assert names.main(["--out", str(out), str(checkout)]) == 0
    assert row not in out.read_text(encoding="utf-8")
    gateway = checkout.rename(tmp_path / "api-gateway-service")
    assert names.main(["--out", str(out), str(gateway)]) == 0
    assert row in out.read_text(encoding="utf-8")


def test_a_call_without_an_end_does_no_harm() -> None:
    assert names.arguments('%error, "a text"') == ["%error", '"a text"']


def test_the_texts_of_other_services_are_left_out(
    checkout: Path, tmp_path: Path
) -> None:
    out = tmp_path / "names.csv"
    other = checkout.rename(tmp_path / "core-service")
    assert names.main(["--out", str(out), str(other)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "\nmodule," in text and "\nmessage," not in text


def test_the_texts_of_the_gateway_are_listed_too(
    checkout: Path, tmp_path: Path
) -> None:
    out = tmp_path / "names.csv"
    gateway = checkout.rename(tmp_path / "api-gateway-service")
    assert names.main(["--out", str(out), str(gateway)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "\nmessage,closed (twice)\n" in text
    assert "stands in it" not in text


def test_the_list_of_old_names_still_finds_the_old_platform() -> None:
    listed = close_out.read_list(ROOT / close_out.LIST)
    path = names.LIST.relative_to(ROOT).as_posix()
    ((entry),) = [entry for entry in listed if entry.pattern == path]
    old = ("crate,aws_sdk_s3", "crate,aws_config", "module,service::aws_client")
    old += ("file,crates/service/src/aws_iam.rs", "crate,rusoto_iam")
    assert not [name for name in old if entry.lines.search(name)]


def test_the_make_target_reads_the_services_of_the_list() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    target = makefile.split("\nplatform-log-names:")[1].split("\n\n")[0]
    text = names.LIST.read_text(encoding="utf-8")
    for service in ("user-service", "api-gateway-service"):
        assert f" .artifacts/log-names/{service}" in target
        assert f"\nsource,{service}@" in text


def test_the_platform_rows_are_made_anew_and_the_others_stay(
    checkout: Path, tmp_path: Path
) -> None:
    out = tmp_path / "names.csv"
    assert names.main(["--out", str(out), str(checkout)]) == 0
    services = names.read_rows(out)
    with out.open("a", encoding="utf-8") as file:
        file.write("sentence,a line that no script says\n")
    assert names.main(["--platform", "--out", str(out)]) == 0
    rows = names.read_rows(out)
    assert set(rows) == {*services, *names.platform_rows()}
    assert [kind for kind, _ in rows[:2]] == ["source", "component"]
    # Both in one run.
    again = ["--platform", "--out", str(tmp_path / "two.csv"), str(checkout)]
    assert names.main(again) == 0
    assert names.read_rows(tmp_path / "two.csv") == rows


def test_the_script_needs_something_to_do() -> None:
    with pytest.raises(SystemExit):
        names.main([])
