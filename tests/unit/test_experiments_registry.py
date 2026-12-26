"""The registry of the experiments and its release asset (S37.18)."""

from __future__ import annotations

import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import _flag_file as ff  # noqa: E402
import _flag_kill_shape as ks  # noqa: E402
import _json_schema as js  # noqa: E402
import experiments_publish as ep  # noqa: E402
import experiments_registry as er  # noqa: E402
import release_pr as rp  # noqa: E402
from flag_fakes import HERO, MAIN, NOW, PATH, TEXT, FakeGitHub, error  # noqa: E402

PROD = "deploy/flags/prod.yaml"
SAMPLE = ROOT / "tests/fixtures/experiments/experiments.json"


class Both(FakeGitHub):
    """The website has the flag files, the crm has none."""

    def answer(self, verb: str, path: str, body: Any) -> Any:
        if self.calls[-1][1].startswith("crm/contents/"):
            raise error(404)
        return super().answer(verb, path, body)


def generate(
    api: FakeGitHub, tmp: Path, now: datetime = NOW, token: str = "t"
) -> tuple[int, Any]:
    output = tmp / "experiments.json"
    output.unlink(missing_ok=True)
    tenants = tmp / rp.TENANTS_DIR
    tenants.mkdir(parents=True, exist_ok=True)
    for name in ("crm", "website"):
        (tenants / f"{name}.yaml").touch()
    argv = ["--root", str(tmp), "--output", str(output)]
    code = er.main(argv, {"GH_TOKEN": token}, api, now)
    return code, json.loads(output.read_text()) if output.exists() else None


def test_the_registry_lists_an_active_experiment(tmp_path: Path) -> None:
    api = Both()
    code, document = generate(api, tmp_path)
    assert code == 0 and api.writes() == []
    assert document["schemaVersion"] == 1
    assert document["generatedAt"] == "2026-12-24T12:00:00Z"
    assert document["sources"] == {
        "VilnaCRM-Org/crm": MAIN,
        "VilnaCRM-Org/website": MAIN,
    }
    (entry,) = document["experiments"]
    variants = entry.pop("variants")
    assert entry == {
        "key": HERO,
        "environment": "test",
        "repository": "VilnaCRM-Org/website",
        "owner": "@VilnaCRM-Org/web",
        "state": "running",
        "control": "control",
        "startDate": "2026-12-20",
        "maximumDurationDays": 14,
        "endDate": "2027-01-03",
        "guardrails": ff.read(TEXT).flags[HERO]["experiment"]["guardrails"],
        "minimumSampleSize": 1000,
    }
    assert [item["name"] for item in variants] == ["control", "blue", "red"]
    assert variants[1] == {
        "name": "blue",
        "header": {
            "name": "x-vilna-variant",
            "value": "website.hero=blue",
            "tokenClass": "shadow",
        },
        "qaContext": {"qa-agents": "website.hero=blue"},
    }
    # No rule forces this one yet.
    assert variants[2]["qaContext"] == {}


def test_prod_has_no_forced_variant_and_a_later_start_is_planned(
    tmp_path: Path,
) -> None:
    api = Both()
    later = TEXT.replace("2026-12-20", "2026-12-25")
    api.trees[MAIN][PROD] = ("100644", later)
    entries = generate(api, tmp_path)[1]["experiments"]
    assert [item["environment"] for item in entries] == ["test", "prod"]
    assert entries[1]["state"] == "planned"
    assert all(item["qaContext"] == {} for item in entries[1]["variants"])


def test_an_ended_experiment_stays_until_its_kill(tmp_path: Path) -> None:
    ladder = ff.read(TEXT)
    assert list(ladder.flags) == [HERO, "website.search"]
    last, end = (datetime(2027, 1, day, tzinfo=timezone.utc) for day in (2, 3))
    assert len(generate(Both(), tmp_path, last)[1]["experiments"]) == 1
    for now, state in ((end - timedelta(seconds=1), "running"), (end, "ended")):
        (entry,) = generate(Both(), tmp_path, now)[1]["experiments"]
        assert entry["state"] == state
    killed = ks.kill_text(ladder, HERO, "test")
    assert generate(Both(killed), tmp_path, end)[1]["experiments"] == []
    assert generate(Both(killed), tmp_path)[1]["experiments"] == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: [", "no valid flag file"),
        (TEXT.replace("codeDefault: false", "x: 1"), "codeDefault: is missing"),
        (TEXT.replace("killCondition:", "kill:"), "experiment.killCondition"),
    ],
)
def test_a_malformed_file_writes_nothing(
    text: str, message: str, tmp_path: Path, capsys: Any
) -> None:
    assert generate(Both(text), tmp_path) == (1, None)
    found = capsys.readouterr().err
    assert f"{PATH} of VilnaCRM-Org/website: " in found and message in found


def test_the_analysis_job_reads_the_same_document(tmp_path: Path) -> None:
    """components/ab-analysis/tests/job.rs parses this file."""
    assert generate(Both(), tmp_path) == (0, json.loads(SAMPLE.read_text()))


def test_the_document_must_match_its_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setattr(er, "HEADER", "x-other")
    assert generate(Both(), tmp_path) == (1, None)
    assert "the registry is not valid: experiments[0]" in capsys.readouterr().err
    assert generate(Both(), tmp_path, token="") == (1, None)


# ------------------------------------------------------------------ publish


class Releases:
    """The release API; it keeps the assets by name."""

    def __init__(self, **assets: int) -> None:
        self.assets: dict[str, int] | None = dict(assets)
        self.calls: list[str] = []
        self.fail = ""
        self.created: Any = None

    def __call__(self, message: Any, timeout: float) -> io.BytesIO:
        verb, url = message.get_method(), message.full_url
        host, _, path = url.removeprefix("https://").partition("/")
        path = path.removeprefix("repos/VilnaCRM-Org/bootstrap-infrastructure/")
        self.calls.append(f"{verb} {path}")
        if self.fail and self.fail in f"{verb} {path}":
            raise error(500)
        if verb == "GET" and self.assets is None:
            raise error(404)
        if path == "releases":
            self.created, self.assets = json.loads(message.data), {}
        assert self.assets is not None
        if verb == "DELETE":
            number = int(path.rpartition("/")[2])
            self.assets = {k: v for k, v in self.assets.items() if v != number}
            return io.BytesIO(b"")
        if host == "uploads.github.com":
            assert message.data == DOCUMENT_BYTES
            self.assets[path.partition("name=")[2]] = 9
            return io.BytesIO(b'{"id": 9}')
        if verb == "PATCH":
            assert self.assets.pop(ep.NEXT) == 9
            self.assets[json.loads(message.data)["name"]] = 9
            return io.BytesIO(b'{"browser_download_url": "https://asset"}')
        items = [{"name": name, "id": number} for name, number in self.assets.items()]
        return io.BytesIO(json.dumps({"id": 1, "assets": items}).encode())


EMPTY = {
    "schemaVersion": 1,
    "generatedAt": "2026-12-24T12:00:00Z",
    "sources": {},
    "experiments": [],
}
DOCUMENT_BYTES = json.dumps(EMPTY).encode()


def publish(api: Releases, tmp: Path, content: bytes = DOCUMENT_BYTES) -> int:
    path = tmp / "new.json"
    path.write_bytes(content)
    return ep.main([str(path)], {"GH_TOKEN": "t"}, api)


def test_the_first_run_creates_the_rolling_release(tmp_path: Path, capsys: Any) -> None:
    api = Releases()
    api.assets = None
    assert publish(api, tmp_path) == 0
    assert capsys.readouterr().out == "https://asset\n"
    assert api.created["tag_name"] == "experiments-registry"
    assert api.created["prerelease"] is True
    assert api.created["make_latest"] == "false"
    assert api.assets == {ep.ASSET: 9}


def test_the_new_file_replaces_the_old_one_at_the_end(tmp_path: Path) -> None:
    api = Releases(**{ep.ASSET: 3, ep.NEXT: 4})
    assert publish(api, tmp_path) == 0
    assert [call.partition("?")[0] for call in api.calls] == [
        "GET releases/tags/experiments-registry",
        "DELETE releases/assets/4",
        "POST releases/1/assets",
        "DELETE releases/assets/3",
        "PATCH releases/assets/9",
    ]
    assert api.assets == {ep.ASSET: 9}


def test_a_failure_keeps_the_last_good_file(tmp_path: Path, capsys: Any) -> None:
    for fail in ("GET releases", "POST releases/1/assets"):
        api = Releases(**{ep.ASSET: 3})
        api.fail = fail
        assert publish(api, tmp_path) == 1
        assert api.assets == {ep.ASSET: 3}
    api = Releases(**{ep.ASSET: 3})
    assert publish(api, tmp_path, b"{}") == 1
    assert ep.main([str(tmp_path / "new.json")], {}, api) == 1
    assert api.calls == []
    assert "GH_TOKEN is not set" in capsys.readouterr().err


# ------------------------------------------------------------------ workflow

RAW = (ROOT / ".github/workflows/experiments-registry.yml").read_text(encoding="utf-8")
WORKFLOW: dict[Any, Any] = yaml.safe_load(RAW)
JOBS: dict[str, dict[str, Any]] = WORKFLOW["jobs"]


def test_the_workflow_is_off_and_guarded() -> None:
    assert set(WORKFLOW[True]) == {"schedule", "workflow_run", "workflow_dispatch"}
    kill = yaml.safe_load((ROOT / ".github/workflows/flag-kill.yml").read_text())
    assert WORKFLOW[True]["workflow_run"] == {
        "workflows": [kill["name"]],
        "types": ["completed"],
    }
    assert "github.event.workflow_run" not in RAW
    assert WORKFLOW["permissions"] == {}
    assert JOBS["dispatch-guard"]["with"] == {"allowlist": "Kravalg,dmytrocraft"}
    condition = (
        "vars.EXPERIMENTS_REGISTRY_ENABLED == 'true' "
        "&& github.ref == 'refs/heads/main' "
        "&& (github.event_name != 'workflow_dispatch' "
        "|| github.triggering_actor == github.actor)"
    )
    assert JOBS["generate"]["if"] == JOBS["publish"]["if"] == condition
    assert JOBS["publish"]["needs"] == ["dispatch-guard", "generate"]
    assert "secrets." not in RAW


def test_only_the_job_without_packages_may_write() -> None:
    assert JOBS["generate"]["permissions"] == {"contents": "read"}
    assert JOBS["publish"]["permissions"] == {"contents": "write"}
    assert JOBS["publish"]["concurrency"]["cancel-in-progress"] is False
    for step in JOBS["publish"]["steps"]:
        assert "uv " not in step.get("run", "") and "pip " not in step.get("run", "")


def test_the_services_of_the_registry_are_the_tenant_catalog() -> None:
    assert rp.catalog_services(ROOT) == [
        "api-gateway-service",
        "core-service",
        "crm",
        "notification-service",
        "user-service",
        "website",
    ]
    assert js.problems(EMPTY, js.load("experiments")) == []
