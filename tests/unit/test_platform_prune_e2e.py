"""The drill of scripts/platform_prune_e2e.py with a pretended Argo CD (S36.27)."""

from __future__ import annotations

import importlib
import json
import signal
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
pe = importlib.import_module("platform_prune_e2e")
pt = pe.pt
KEEP = "Prune=false,Delete=false"
GROUP = "postgresql.cnpg.io"


def item(kind: str, name: str, options: str = KEEP, **fields: Any) -> dict[str, Any]:
    notes = {pe.pg.SYNC_OPTIONS: options, pe.WAVE: "3", "other": "note"}
    meta = {"name": name, "annotations": notes}
    return {"apiVersion": "v1", "kind": kind, "metadata": meta, **fields}


def definition(group: str, kind: str) -> dict[str, Any]:
    names = {"kind": kind, "plural": f"{kind}s".lower()}
    spec = {"group": group, "names": names}
    return item(pe.pg.CRD, f"{kind}s.{group}".lower(), "", spec=spec)


CLAIMS = {"volumeClaimTemplates": [{"metadata": {"name": "data"}}]}
RENDERS = {
    "databases": [
        definition(GROUP, "Cluster"),
        definition(GROUP, "Pooler"),
        {**item("Cluster", "pg"), "apiVersion": f"{GROUP}/v1"},
        {**item("Cluster", "pg-old"), "apiVersion": f"{GROUP}/v1"},
        item("ConfigMap", "settings"),
    ],
    "kafka": [
        {**item("StatefulSet", "kafka", spec=CLAIMS), "apiVersion": "apps/v1"},
        item("Namespace", "topics"),
        item("PersistentVolumeClaim", "unkept", "Prune=false"),
    ],
}


class World:
    """git, kubectl and an Argo CD that does wrong what ``broken`` names."""

    def __init__(self, broken: str = "") -> None:
        self.broken = broken
        self.git: list[dict[str, Any]] = []
        self.objects: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.uids = 0
        self.commits = 0
        self.app: dict[str, Any] | None = None
        self.sent: list[str] = []

    def commit(self, srv: Path, _runner: Any, _message: str) -> str:
        file = srv / pe.FOLDER / "objects.json"
        self.git = json.loads(file.read_text())["items"]
        self.commits += 1
        return f"{self.commits:040d}"

    def sync(self) -> None:
        wanted = {pe.key(doc): doc for doc in self.git}
        for name in wanted.keys() - self.objects.keys():
            if self.broken != f"absent {name[0]}":
                self.uids += 1
                self.objects[name] = {**wanted[name], "uid": f"u{self.uids}"}
        for name in self.objects.keys() - wanted.keys():
            if self.broken == "prunes" or not self._holds(name, "Prune=false"):
                del self.objects[name]
        message = "one object is refused"
        state = {"phase": "Succeeded", "message": message}
        if self.broken == "failed":
            state["phase"] = "Failed"
        state["syncResult"] = {"revision": f"{self.commits:040d}"}
        self.app = {"status": {"operationState": state}}

    def _holds(self, name: tuple[str, str, str], option: str) -> bool:
        if self.broken == "drops" and name == pe.UNPRUNED:
            return False
        notes = self.objects[name]["metadata"].get("annotations", {})
        return option in notes.get(pe.pg.SYNC_OPTIONS, "")

    def delete(self) -> None:
        for name in list(self.objects):
            if self.broken == "leaves":
                continue
            if self.broken == "forgets" and name not in map(pe.key, self.git):
                continue
            if self.broken == "takes" or not self._holds(name, "Delete=false"):
                del self.objects[name]

    def run(self, *args: str, input_text: str | None = None) -> str:
        self.sent.append(" ".join(args))
        if "annotate" in args:
            self.sync()
        elif "delete" in args:
            self.delete()
        elif "jsonpath={.metadata.uid} {.metadata.deletionTimestamp}" in args:
            return self._uid(args)
        elif input_text and '"Application"' in input_text:
            self.sync()
        elif "-o" in args:
            return "deployment.apps/argocd-server\n"
        return ""

    def _uid(self, args: tuple[str, ...]) -> str:
        space = args[args.index("--namespace") + 1] if "--namespace" in args else ""
        kind, name = args[args.index("get") + 1 : args.index("get") + 3]
        for wanted, doc in self.objects.items():
            if (pe.kind_argument(wanted[0]), *wanted[1:]) == (kind, space, name):
                return f"{doc['uid']} "
        return ""

    def retry(self, *args: str, deadline: float) -> str:
        assert deadline > 0
        return self.run(*args)


class Clock:
    now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Replace everything outside the drill; return a function that runs it."""
    calls: list[str] = []

    def teardown(*_: Any) -> list[str]:
        # A second signal must not end the cleanup half way.
        for sig in pt._TEARDOWN_SIGNALS:
            assert signal.getsignal(sig) == signal.SIG_IGN
        calls.append("teardown")
        return list(problems_now)

    problems_now: list[str] = []

    def start(world: World, renders: Any = None, problems: Any = ()) -> Any:
        problems_now[:] = problems
        clock = Clock()
        kube = SimpleNamespace(
            run=world.run,
            retry=world.retry,
            runner=None,
            monotonic=clock.monotonic,
            timeout=20,
        )
        tools = {"helm": "helm", "kubectl": "kubectl", "k3d": "k3d"}
        fakes = {
            "_install_tools": lambda *_: tools,
            "_node_image": lambda *_: "node",
            "_create_cluster": lambda *_: calls.append("create"),
            "_gateway": lambda *_: "172.18.0.1",
            "_call": lambda *_, **__: None,
            "_start_daemon": lambda *_: calls.append("daemon"),
            "_cluster_info": lambda *_: None,
            "render_argocd": lambda *_: "argocd",
            "commit_served": world.commit,
            "_applications": lambda _kube: {pe.APP: world.app} if world.app else {},
            "Kube": lambda *_: kube,
            "_dump_diagnostics": lambda *_: calls.append("dump"),
            "_teardown": teardown,
        }
        for name, fake in fakes.items():
            monkeypatch.setattr(pt, name, fake)
        monkeypatch.setattr(pe, "render", lambda *_: renders or RENDERS)
        deps = pt.Deps(
            sleep=clock.sleep,
            monotonic=clock.monotonic,
            free_port=lambda _host: 9418,
            workdir=lambda _name: tmp_path,
        )
        code = pe.main(["--root", str(ROOT), "--timeout", "20"], deps)
        return SimpleNamespace(code=code, calls=calls)

    return start


def test_what_holds_data_stays(setup: Any, capsys: pytest.CaptureFixture[str]) -> None:
    world = World()
    before = [signal.getsignal(sig) for sig in pt._TEARDOWN_SIGNALS]
    done = setup(world)
    assert (done.code, done.calls) == (0, ["create", "daemon", "teardown"])
    assert [signal.getsignal(sig) for sig in pt._TEARDOWN_SIGNALS] == before
    out = capsys.readouterr().out
    assert "4 kept objects and 3 controls are live" in out
    assert "prune: kept StatefulSet kafka/kafka" in out
    assert "prune: kept Namespace topics" in out
    assert {name for _kind, _space, name in world.objects} == {
        "pg",
        "pg-old",
        "kafka",
        "topics",
    }
    # Nothing but the pretended operator gives the clusters of PostgreSQL a status.
    patched = [line for line in world.sent if "--subresource=status" in line]
    assert len(patched) == 2


@pytest.mark.parametrize(
    ("broken", "words"),
    [
        ("absent StatefulSet", "did not create"),
        ("absent Cluster", "the creation of ('Cluster', 'databases', 'pg')"),
        ("failed", "sync of"),
        ("prunes", "Argo CD pruned Cluster/databases/pg"),
        ("takes", "the deleted Application took Cluster/databases/pg"),
        ("drops", "pruned an object with Prune=false"),
        ("leaves", "left an object without Delete=false"),
        ("forgets", "left an object without Delete=false"),
    ],
)
def test_a_wrong_argo_cd_fails_the_drill(
    setup: Any, capsys: pytest.CaptureFixture[str], broken: str, words: str
) -> None:
    done = setup(World(broken))
    assert done.code == 1
    assert done.calls[-2:] == ["dump", "teardown"]
    captured = capsys.readouterr()
    assert words in captured.err
    assert ("one object is refused" in captured.out) == (broken == "failed")


def test_too_few_objects_prove_nothing(
    setup: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    done = setup(World(), {"kafka": RENDERS["kafka"]})
    assert done.code == 1
    assert "too few kept objects" in capsys.readouterr().err
    assert "create" not in done.calls


def test_a_cluster_that_stays_is_an_error(
    setup: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert setup(World(), problems=["the network stays"]).code == 1
    assert "teardown failed: the network stays" in capsys.readouterr().err


def test_an_object_that_is_being_deleted_is_not_live() -> None:
    kube = SimpleNamespace(run=lambda *_: "uid 2026-12-27T00:00:00Z")
    drill: Any = SimpleNamespace(kube=kube)
    assert pe.live(drill, pe.MARKER) == ""


def test_only_kept_objects_that_hold_data_are_taken() -> None:
    kept, definitions = pe.kept_objects(RENDERS)
    assert [pe.key(doc) for doc in kept] == [
        ("Cluster", "databases", "pg"),
        ("Cluster", "databases", "pg-old"),
        ("StatefulSet", "kafka", "kafka"),
        ("Namespace", "", "topics"),
    ]
    assert [doc["spec"]["names"]["kind"] for doc in definitions] == ["Cluster"]
    notes = kept[0]["metadata"]["annotations"]
    assert notes == {pe.pg.SYNC_OPTIONS: KEEP, "other": "note"}
    assert pe.WAVE in RENDERS["databases"][2]["metadata"]["annotations"]
    assert [doc["metadata"]["name"] for doc in pe.namespaces(kept)] == [
        "databases",
        "kafka",
        pe.APP,
    ]


def test_the_controls_have_no_options() -> None:
    items = list(pe.controls())
    assert [pe.key(doc) for doc in items] == [*pe.CONTROLS, pe.UNPRUNED, pe.MARKER]
    assert pe.pg.is_stateful(items[0])
    assert not any(pe.pg.is_kept(doc) for doc in items)
    assert [
        name
        for doc in items
        if "annotations" in doc["metadata"]
        for name in [doc["metadata"]["name"]]
    ] == ["unpruned"]


def test_the_database_cluster_is_rendered_too(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def rendered(_repo: Any, name: str, env: str, *rest: Any) -> str:
        seen[name] = (env, rest[-1])
        return yaml.safe_dump(item("Namespace", name))

    monkeypatch.setattr(pt, "render_enabled_addon", rendered)
    found = pe.render(ROOT, "helm", pt._run)
    assert found["kafka"][0]["metadata"]["name"] == "kafka"
    assert seen["kafka"] == ("prod", [])
    assert len(seen["databases"][1]) == 2
    assert all(file.is_file() for file in seen["databases"][1])


def test_the_workflow_runs_for_its_paths_without_credentials() -> None:
    file = ROOT / ".github/workflows/prune-e2e.yml"
    text = file.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    for pattern in workflow[True]["pull_request"]["paths"]:
        assert (ROOT / pattern.removesuffix("/**")).exists(), pattern
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["prune_e2e"]
    assert job["needs"] == "dispatch-guard"
    assert "github.triggering_actor == github.actor" in job["if"]
    other = yaml.safe_load(file.with_name("messaging-e2e.yml").read_text())
    same = other["jobs"]["messaging_e2e"]["steps"][:2]
    assert job["steps"][:2] == same, "both check out and install uv in the same way"
    drill, show = job["steps"][2:]
    assert drill["run"].endswith("scripts/platform_prune_e2e.py")
    assert show["if"] == "failure()"
    assert f"{pt.ARTIFACT_DIR}/prune-*/{{pods,events}}.txt" in show["run"]
    assert {"pods.txt", "events.txt"} <= {name for name, _ in pt.DIAGNOSTICS}
    for word in ("secrets.", "vars.", "AWS_", "id-token", "github.token"):
        assert word not in text, word
