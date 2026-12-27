"""The registers of owners, secrets and controls (S36.35, S36.36, S36.39)."""

from __future__ import annotations

import datetime as dt
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import guardrail_registers as gr  # noqa: E402

Edit = Callable[[Any], Any]
TODAY = dt.date(2026, 1, 15)


def test_the_committed_secret_register_holds_names_and_dates_only() -> None:
    data = json.loads((ROOT / gr.SECRETS).read_text(encoding="utf-8"))
    for entry in data["rotations"]:
        assert set(entry) == gr.SECRET_KEYS
        for key in ("lastRotated", "rotateBy"):
            assert entry[key] is None or dt.date.fromisoformat(entry[key])


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    files: dict[str, Any] = {
        gr.OWNERS: {
            "owners": {"ops": {"github": ["someone"]}},
            "layers": {
                "k3s": {"owner": "ops", "workflows": ["drift.yml"]},
                "edge": {"owner": "ops", "notLive": "later"},
                "databases": {"owner": "ops", "notLive": "later"},
                "kafka": {"owner": "ops", "notLive": "later"},
            },
            "addons": {"demo": "ops"},
        },
        gr.SECRETS: {
            "startedOn": "2026-01-01",
            "classes": {"key": {"cadenceDays": 90}, "id": {"cadenceDays": None}},
            "rotations": [
                secret("API_KEY", rotateBy="2026-04-01"),
                secret("APP_ID", **{"class": "id"}),
            ],
        },
        gr.CONTROLS: {
            "controls": [
                control("SB-001", evidence=[{"file": "a.py", "contains": "gate"}]),
                control("SB-002", status="retired", adr="docs/adr.md#ADR-7"),
            ]
        },
        gr.CLUSTER_SECRETS: {"secrets": [{"name": "APP_ID"}]},
    }
    texts = {
        ".github/workflows/drift.yml": "a: ${{ secrets.API_KEY }} secrets.GITHUB_TOKEN",
        "platform/addons/demo/Chart.yaml": "name: demo",
        "platform/tenancy/tenants/web.yaml": "tenant:\n  name: web\n  team: ops\n",
        "a.py": "gate = 1",
        "docs/adr.md": "## ADR-7 No gate",
    }
    texts |= {name: json.dumps(data) for name, data in files.items()}
    for name, text in texts.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return tmp_path


def secret(name: str, **more: Any) -> dict[str, Any]:
    base = {"class": "key", "owner": "ops", "lastRotated": None, "rotateBy": None}
    return {"name": name, **base, **more}


def control(name: str, **more: Any) -> dict[str, Any]:
    return {"id": name, "title": f"Title {name}", "status": "active", **more}


def edit(repo: Path, name: str, change: Edit) -> None:
    data = json.loads((repo / name).read_text())
    change(data)
    (repo / name).write_text(json.dumps(data))


def test_the_example_is_clean(repo: Path) -> None:
    assert gr.main(["check", "--root", str(repo)]) == 0


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["layers"].pop("kafka"), "layer kafka has no owner"),
        (lambda d: d["layers"]["edge"].pop("owner"), "layer edge has no owner"),
        (lambda d: d["addons"].clear(), "add-on demo has no owner"),
        (lambda d: d["addons"].update(old="ops"), "add-on old does not exist"),
        (lambda d: d["addons"].update(demo="none"), "none is no owner"),
        (lambda d: d["owners"]["ops"].update(github=[]), "ops is no owner"),
        (lambda d: d["layers"]["k3s"].update(notLive="x"), "needs either"),
        (lambda d: d["layers"]["k3s"].update(workflows=["no.yml"]), "no.yml does not"),
    ],
)
def test_a_missing_owner_fails(
    repo: Path, capsys: pytest.CaptureFixture[str], change: Edit, message: str
) -> None:
    edit(repo, gr.OWNERS, change)
    assert gr.main(["check", "--root", str(repo)]) == 1
    assert message in capsys.readouterr().out


def test_a_team_without_an_owner_fails(repo: Path) -> None:
    (repo / "platform/tenancy/tenants/new.yaml").write_text("tenant:\n  team: 'new'\n")
    assert gr.problems(repo, TODAY) == [
        f"{gr.OWNERS}: new is no owner with a GitHub account"
    ]


def first(**more: Any) -> Edit:
    return lambda data: data["rotations"][0].update(more)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["rotations"].pop(0), "API_KEY is used and has no entry"),
        (lambda d: d["rotations"].append(secret("OLD")), "OLD is used nowhere"),
        (lambda d: d["rotations"].append(d["rotations"][0]), "listed twice"),
        (first(rotateBy=None), "API_KEY: no recorded expiry"),
        (first(rotateBy="soon"), "API_KEY: no recorded expiry"),
        (first(rotateBy="2026-04-02"), "later than 90 days after 2026-01-01"),
        (first(lastRotated="2025-12-31"), "later than 90 days after 2025-12-31"),
        (first(lastRotated="lately"), "not a date up to today"),
        (first(lastRotated="2026-01-16"), "not a date up to today"),
        (first(owner="nobody"), "unknown owner nobody"),
        (first(value="oops"), "API_KEY needs exactly"),
        (first(**{"class": "other"}), "unknown class other"),
        (lambda d: d["rotations"][1].update(rotateBy="2026-02-01"), "has no rotateBy"),
        (lambda d: d["classes"]["key"].update(cadenceDays=30), "class key: noticeDays"),
        (lambda d: d["classes"]["key"].update(noticeDays=6), "not from 7 to 89"),
    ],
)
def test_a_bad_secret_entry_fails(repo: Path, change: Edit, message: str) -> None:
    edit(repo, gr.SECRETS, change)
    assert message in "\n".join(gr.problems(repo, TODAY))


@pytest.mark.parametrize(
    ("today", "code", "text"),
    [
        ("2026-02-22", 0, ""),
        ("2026-02-23", 1, "API_KEY (ops) is due on 2026-04-01\n"),
        ("2026-04-02", 1, "API_KEY (ops) is overdue since 2026-04-01\n"),
    ],
)
def test_expiry_fails_at_least_30_days_before_the_date(
    repo: Path, capsys: pytest.CaptureFixture[str], today: str, code: int, text: str
) -> None:
    day = dt.date.fromisoformat(today)
    assert gr.main(["expiry", "--root", str(repo)], today=day) == code
    assert capsys.readouterr().out == text


def test_a_class_has_its_own_notice(repo: Path) -> None:
    """A token that lives 30 days would always be due with the usual notice."""
    edit(repo, gr.SECRETS, lambda d: d["classes"]["key"].update(noticeDays=7))
    assert gr.problems(repo, TODAY) == []
    assert gr.due_rotations(repo, dt.date(2026, 3, 24)) == []
    assert gr.due_rotations(repo, dt.date(2026, 3, 25)) == [
        "API_KEY (ops) is due on 2026-04-01"
    ]


def test_a_secret_that_only_a_cluster_has(repo: Path) -> None:
    edit(repo, gr.SECRETS, lambda d: d.update(clusterOnly=["ns/token"]))
    assert gr.problems(repo, TODAY) == [
        f"{gr.SECRETS}: ns/token is used and has no entry"
    ]
    entry = secret("ns/token", rotateBy="2026-04-01")
    edit(repo, gr.SECRETS, lambda d: d["rotations"].append(entry))
    assert gr.problems(repo, TODAY) == []


def controls(change: Edit) -> Edit:
    return lambda data: change(data["controls"])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda c: c.pop(0), "without a gap"),
        (lambda c: c[0].update(evidence=[]), "SB-001: has no evidence"),
        (lambda c: c[0]["evidence"][0].update(file="b.py"), "b.py does not exist"),
        (lambda c: c[0]["evidence"][0].update(contains="x9"), "no longer contains"),
        (lambda c: c[0]["evidence"][0].update(contains=" "), "contains is empty"),
        (lambda c: c[0].update(status="off"), "status is active or retired"),
        (lambda c: c[0].update(status="retired"), "SB-001: a retired control needs"),
        (lambda c: c[1].update(adr="docs/no.md#ADR-7"), "SB-002: a retired control"),
        (lambda c: c[1].update(adr="docs/adr.md#ADR-8"), "docs/adr.md has no ADR-8"),
    ],
)
def test_a_control_without_its_proof_fails(
    repo: Path, change: Edit, message: str
) -> None:
    edit(repo, gr.CONTROLS, controls(change))
    assert message in "\n".join(gr.problems(repo, TODAY))


def test_deleting_the_last_control_needs_an_adr(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    base = tmp_path_factory.mktemp("base")
    argv = ["compare", "--root", str(repo), "--base-root", str(base)]
    assert gr.main(argv) == 0  # The base has no register yet.
    (base / gr.CONTROLS).parent.mkdir(parents=True)
    (base / gr.CONTROLS).write_text((repo / gr.CONTROLS).read_text())
    assert gr.main(argv) == 0
    edit(repo, gr.CONTROLS, controls(lambda c: c.pop()))
    assert gr.problems(repo, TODAY) == []  # Only the comparison can see it.
    assert gr.main(argv) == 1
    with pytest.raises(SystemExit):
        gr.main(["compare"])
