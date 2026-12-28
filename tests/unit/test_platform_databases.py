"""The add-on databases: connection sizing and the parts that must fit together."""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_platform_tree_support import ROOT, load, pt

pd = importlib.import_module("platform_databases")
pv = importlib.import_module("platform_versions")
ADDON = ROOT / "platform/addons/databases"


def tree(tmp_path: Path, overlay: dict[str, Any]) -> Path:
    """A repository whose environment prod has ``overlay`` on the real values."""
    target = tmp_path / pd.ADDON
    target.mkdir(parents=True)
    text = (ADDON / "values.yaml").read_text(encoding="utf-8")
    (target / "values.yaml").write_text(text, encoding="utf-8")
    merged = pd._merged(load(ROOT, f"{pd.ADDON}/values-prod.yaml"), overlay)
    (target / "values-prod.yaml").write_text(yaml.safe_dump(merged), encoding="utf-8")
    return tmp_path


def run(root: Path) -> int:
    return int(pd.main(["size", "--env", "prod", "--root", str(root)]))


def test_the_tree_check_allows_exactly_the_copies_of_passwords() -> None:
    base = load(ROOT, f"{pd.ADDON}/values.yaml")
    copies = set()
    for env in ("test", "prod"):
        merged = pd._merged(base, load(ROOT, f"{pd.ADDON}/values-{env}.yaml"))
        for entry in merged["databases"].values():
            if "copy" in entry:
                name = f"{entry['namespace']}/{entry['copy']['secret']}"
                copies.add(f"SealedSecret/{name}")
    assert copies == pt.ADDON_FOREIGN_OBJECTS["databases"]
    # Traefik can read every Secret of a namespace with routes (ADR-52).
    assert not any("/api-gateway" in item for item in copies)


R2_ENDPOINT = re.compile(r"https://[0-9a-f]{32}(\.eu)?\.r2\.cloudflarestorage\.com")


def sealed_values(node: Any, path: str = "") -> dict[str, str]:
    """Every value below an ``encrypted*`` key, by its path."""
    found: dict[str, str] = {}
    for key, value in node.items():
        here = f"{path}.{key}".lstrip(".")
        if isinstance(value, dict):
            found |= sealed_values(value, here)
        elif "encrypted" in here:
            found[here] = value
    return found


@pytest.mark.parametrize("env", ["test", "prod"])
def test_an_environment_goes_on_only_with_real_sealed_values(env: str) -> None:
    base = load(ROOT, f"{pd.ADDON}/values.yaml")
    merged = pd._merged(base, load(ROOT, f"{pd.ADDON}/values-{env}.yaml"))
    if not merged["cluster"]["enabled"]:
        assert merged["enabled"] is False
        return
    sealed = sealed_values({**merged, "restore": {}})
    # kubeseal prints one line of base64; the wrapped key alone is longer than this.
    real = re.compile(r"Ag[A-Za-z0-9+/]{300,}={0,2}")
    # Optional until the decision about a second login of core-service, and until the
    # second password of the gateway is sealed: before that nobody can log in with it.
    for name in ("databases.core.copy", "databases.gateway.runtime"):
        if sealed.get(f"{name}.encryptedPassword") == "":
            del sealed[f"{name}.encryptedPassword"]
    assert len(sealed) >= 11
    assert [path for path, value in sealed.items() if not real.fullmatch(value)] == []
    assert R2_ENDPOINT.fullmatch(merged["backup"]["endpoint"])


def test_every_environment_fits(capsys: Any) -> None:
    assert pd.main(["size"]) == 0
    out = capsys.readouterr().out
    assert "prod: core 45, iam_owner 10, iam_runtime 40, users 45; 140 of 150" in out
    assert [line.split(":")[0] for line in out.splitlines()] == list(pt.ENVIRONMENTS)


def test_too_many_connections_name_the_service_to_shrink(
    tmp_path: Path, capsys: Any
) -> None:
    root = tree(tmp_path, {"databases": {"gateway": {"direct": 90}}})
    assert run(root) == 1
    want = (
        "error: prod: 230 connections with the reserve, max_connections is 150;"
        " shrink iam_owner (90 connections)\n"
    )
    assert capsys.readouterr().err == want


def test_too_little_memory_fails(tmp_path: Path, capsys: Any) -> None:
    root = tree(tmp_path, {"cluster": {"parameters": {"max_connections": "300"}}})
    assert run(root) == 1
    err = capsys.readouterr().err
    assert "error: prod: 1412 MiB needed, the limit is 1024 MiB; shrink core" in err


def test_unreadable_values_are_a_usage_error(tmp_path: Path, capsys: Any) -> None:
    assert run(tmp_path) == 3
    root = tree(tmp_path, {"cluster": {"parameters": {"work_mem": "4096"}}})
    assert run(root) == 3
    assert "'4096' is not a memory size with a unit" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "size"), [("512kB", 0.5), ("64MB", 64), ("1Gi", 1024), ("2048Ki", 2)]
)
def test_sizes(text: str, size: float) -> None:
    assert pd.mebibytes(text) == size


def test_the_copied_crd_belongs_to_the_pinned_plugin() -> None:
    text = (ADDON / "files/objectstores-crd.yaml").read_text(encoding="utf-8")
    annotations = yaml.safe_load(text)["metadata"]["annotations"]
    plugin = load(ROOT, f"{pd.ADDON}/values.yaml")["plugin"]
    assert annotations["vilnacrm.io/plugin-version"] == plugin["image"]["tag"]
    assert plugin["sidecarImage"]["tag"] == plugin["image"]["tag"]


def pin_problems(pins: list[dict[str, str]]) -> set[str]:
    """Images of the values without a pin, and pins that no value can need."""
    values = load(ROOT, f"{pd.ADDON}/values.yaml")
    images = [
        values["cluster"]["image"],
        values["pooler"]["image"],
        values["plugin"]["image"],
        # Only a variable of the plugin names it, so PV020 does not see it.
        values["plugin"]["sidecarImage"],
        values["tlsCopy"]["image"],
    ]
    refs = {f"{i['repository']}:{i['tag']}@{i['digest']}" for i in images}
    operator = values["cloudnative-pg"]["image"]
    refs.add(f"{operator['repository']}:{operator['tag']}")
    pinned = {f"{i['name']}:{i['tag']}@{i['digest']}" for i in pins}
    other_major = {
        ref for ref in pinned - refs if ref.split(":", 1)[0] in pv.PER_MAJOR_IMAGES
    }
    return refs ^ (pinned - other_major)


def test_the_images_of_the_values_are_the_pinned_ones() -> None:
    pins = load(ROOT, "platform/versions.yaml")["addons"]["databases"]["images"]
    assert pin_problems(pins) == set()
    digest = "sha256:" + "a" * 64
    old = {"name": "ghcr.io/cloudnative-pg/postgresql", "tag": "18.7", "digest": digest}
    assert pin_problems([*pins, old]) == set()
    stray = {**old, "name": "ghcr.io/cloudnative-pg/pgbouncer"}
    assert len(pin_problems([*pins, stray])) == 1
    assert len(pin_problems(pins[1:])) == 1


def test_it_is_on_in_test_and_prod_only() -> None:
    for env in ("test", "prod"):
        item = load(ROOT, f"{pd.ADDON}/values-{env}.yaml")
        assert item["enabled"] is True and item["cluster"]["enabled"] is True
    for name in ("values.yaml", "values-local.yaml"):
        item = load(ROOT, f"{pd.ADDON}/{name}")
        assert item["enabled"] is False
        assert item.get("cluster", {}).get("enabled", False) is False


def test_the_alerts_read_the_job_and_port_of_the_metrics_service() -> None:
    cluster = (ADDON / "templates/cluster.yaml").read_text(encoding="utf-8")
    alerts = (
        ROOT / "platform/addons/observability/templates/databases.yaml"
    ).read_text(encoding="utf-8")
    assert "app.kubernetes.io/name: pg-metrics" in cluster
    assert "app.kubernetes.io/name: pg-metrics" in alerts
    assert 'job="pg-metrics"' in alerts
    local = load(ROOT, "platform/addons/observability/values-local.yaml")["targets"]
    assert {"namespace": "databases", "ports": [9187]} in local
    # Every metric that a rule reads passes the keep filter of the scrape.
    kept = re.search(r"regex: >-\n\s+(\S+)", alerts)
    assert kept
    used = set(re.findall(r"\b((?:cnpg|barman_cloud)_\w+)\{", alerts))
    assert used and all(re.fullmatch(kept[1], name) for name in used)


# -------------------------------------------------------- the version of PostgreSQL


@pytest.mark.parametrize(
    ("text", "version"),
    [
        ("image: postgres:16-alpine", 16),
        ("FROM postgres:18.7 AS base", 18),
        ("uses: docker://postgres:15", 15),
        ("image: localhost:5000/library/postgres:19.1", 19),
        ("image: postgres:19@sha256:aa", 19),
        ("image: pgvector/pgvector:pg16", 16),
        ("image: timescale/timescaledb:2.21.3-pg17", 17),
        ("image: postgres:${POSTGRES_VERSION:-16}-alpine", 16),
        ("image: postgres:${POSTGRES_VERSION}", None),
        ("image: 'postgres'", None),
        ("from postgres as base", None),
        ("image: postgres:latest", None),
        ("image: postgres@sha256:aa", None),
        ('repository: x.io/a/postgresql\n# Why.\ntag: "16.1"', 16),
        ("- name: x.io/a/postgresql\n  tag: 18.7-1", 18),
        ("image: ${POSTGRES_IMAGE:-postgres:16}", 16),
        ("image: ${POSTGRES_IMAGE:-postgres}", None),
        ("image: postgres:${{ matrix.postgres }}", None),
        ("image: postgres:${{ matrix.pg || '16' }}-alpine", None),
        ("image: ${{ env.HOST }}/postgres:16", 16),
        ("image: &pg postgres", None),
        ("image: postgres:latest # Was postgres:19.", None),
        ("container: postgres:${{ matrix.postgres }}", None),
        ("imageName: x.io/postgresql", None),
        ("image: postgres: 16", None),
        ("image: ${REGISTRY:-docker.io}/library/postgres:16-alpine", 16),
        ("image: $REGISTRY/postgres:16", 16),
        ("FROM postgres:$PG", None),
        ("FROM --platform=linux/amd64 postgres", None),
        ("image: postgres # Any.", None),
        ("uses: docker://postgres", None),
        ("run: docker run -d postgres:16", 16),
        ("image: bitnami/postgresql-repmgr:16", 16),
        ("- repository: x.io/postgresql\n  digest: sha256:aa\n- tag: 19", None),
        ("repository: x.io/postgresql\ntag: ''", None),
        ("repository: x.io/postgresql\nname: pg\npull:\n  tag: 19\n\ntag: 17", 17),
    ],
)
def test_it_finds_the_version_of_every_image(text: str, version: int | None) -> None:
    found = list(pd.images(f"a: b\n{text}\n"))
    assert [(line, major) for line, _image, major in found] == [(2, version)]


@pytest.mark.parametrize(
    "text",
    [
        "- pull: Always\n  tag: 16\n  name: x.io/postgresql\n- tag: 19",
        "- tag: 19\n- tag: 16\n  sub:\n    a: b\n  name: x.io/postgresql\nx: y",
        "a:\n  tag: 19\nb:\n  tag: 16\n  name: x.io/postgresql\nc:\n  tag: 19",
    ],
)
def test_the_tag_may_stand_before_the_name(text: str) -> None:
    assert [major for _line, _image, major in pd.images(text)] == [16]


@pytest.mark.parametrize(
    "text",
    [
        "RUN chown -R postgres:postgres /data",
        "RUN chown postgres:0 /data",
        "FROM debian:trixie AS postgres",
        "image: x.io/postgres/exporter:v1",
        "uses: x/postgres@v1",
        "user: postgres:postgres",
        "- postgres:10.0.0.1",
        "- name: postgres\n  ports: [5432]\n- tag: 16",
        "url: postgres://core:x@pg-rw:5432/core",
        "url: postgres://postgres:16@db/x",
        "login: postgres:16@db",
        "image: x.io/postgres-exporter:v0.15",
        "# image: postgres:16",
        "postgresql:\n  parameters: {}",
    ],
)
def test_other_text_is_no_image(text: str) -> None:
    assert list(pd.images(text)) == []


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("FROM postgres:19 AS postgres\nFROM postgres AS runtime", [(1, 19)]),
        ("FROM postgres:16 AS Postgres\nfrom --platform=x postgres", [(1, 16)]),
        # A stage counts only after the line that names it.
        ("FROM postgres AS postgres\nFROM postgres", [(1, None)]),
        ("FROM postgres\nFROM postgres:19 AS postgres", [(1, None), (2, 19)]),
        ("FROM debian AS postgres\nFROM postgres:16", [(2, 16)]),
    ],
)
def test_an_earlier_stage_is_no_image(
    text: str, found: list[tuple[int, int | None]]
) -> None:
    assert [(line, major) for line, _image, major in pd.images(text)] == found


def checkout(root: Path, files: dict[str, str]) -> Path:
    """A checkout with these files."""
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_this_repository_uses_postgresql_19(capsys: Any) -> None:
    assert pd.main(["versions"]) == 0
    count = int(capsys.readouterr().out.split()[0])
    assert count >= 3, "the values, their pin and the drill of the restore"


def test_an_old_or_unknown_version_of_a_service_fails(
    tmp_path: Path, capsys: Any
) -> None:
    old = "image: postgres:16\n"
    files = {
        "docker-compose.yml": old,
        ".github/workflows/ci.yaml": old,
        "docker/db.Dockerfile": "FROM postgres:18\n",
        "Dockerfile.db": "FROM postgres\n",
        "Tiltfile": "docker_build('postgres:17', '.')\n",
        "good.yml": "image: postgres:19.1\n",
        "readme.md": old,
        "node_modules/x/compose.yml": old,
        ".cache/compose.yml": old,
        ".devcontainer/compose.yml": "image: postgres:19\n",
        ".env.yaml": old,
    }
    assert pd.main(["versions", "--root", str(checkout(tmp_path, files))]) == 1
    found = capsys.readouterr()
    assert found.out == "7 images of PostgreSQL, 5 problems\n"
    assert found.err.splitlines() == [
        "error: Dockerfile.db:1: postgres does not say its major version of PostgreSQL",
        "error: Tiltfile:1: postgres:17 is older than PostgreSQL 19",
        "error: docker-compose.yml:1: postgres:16 is older than PostgreSQL 19",
        "error: .github/workflows/ci.yaml:1: postgres:16 is older than PostgreSQL 19",
        "error: docker/db.Dockerfile:1: postgres:18 is older than PostgreSQL 19",
    ]


def test_nothing_of_this_repository_may_name_18_but_the_render_tests(
    tmp_path: Path,
) -> None:
    image = "repository: x.io/postgresql\ntag: 18.7-1\n"
    names = [f"{pd.ADDON}/values-{env}.yaml" for env in ("test", "prod")]
    names += ["platform/versions.yaml", f"{pd.RENDER_TESTS}/databases_test.yaml"]
    count, problems = pd.version_problems(
        checkout(tmp_path, dict.fromkeys(names, image))
    )
    assert (count, len(problems)) == (3, 3)


@pytest.mark.parametrize("tag", ["1.30.4@sha256:aa", "main"])
def test_an_old_operator_fails(tmp_path: Path, capsys: Any, tag: str) -> None:
    root = tree(tmp_path, {"cloudnative-pg": {"image": {"tag": tag}}})
    for env in ("local", "test"):
        text = (ADDON / f"values-{env}.yaml").read_text(encoding="utf-8")
        (root / pd.ADDON / f"values-{env}.yaml").write_text(text, encoding="utf-8")
    assert pd.main(["versions", "--root", str(root)]) == 1
    err = capsys.readouterr().err
    assert err == f"error: prod: CloudNativePG {tag} is older than 1.31\n"


def test_a_checkout_that_is_not_there_is_a_usage_error(
    tmp_path: Path, capsys: Any
) -> None:
    assert pd.main(["versions", "--root", str(tmp_path / "x")]) == 3
    assert "is not a folder" in capsys.readouterr().err


def test_a_file_that_is_not_text_is_a_usage_error(tmp_path: Path, capsys: Any) -> None:
    (tmp_path / "x.yml").write_bytes(b"\xff\xfe")
    assert pd.main(["versions", "--root", str(tmp_path)]) == 3
    assert "codec can't decode" in capsys.readouterr().err
