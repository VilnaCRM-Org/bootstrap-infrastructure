"""Unit tests for ``.github/CODEOWNERS``.

The file gives every path that can change the servers, the clusters, a release or a
gate to the sole approver ``@Kravalg``. It has no catch-all ``*`` line, so other paths
stay without an owner. ``OWNED`` is the second copy of the list: a removed line fails
here.
"""

from __future__ import annotations

from fnmatch import fnmatch
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OWNED = (
    "/pulumi/",
    "/docs/contabo-provider.md",
    "/docs/state-backend.md",
    "/platform/",
    "/charts/vilna-platform/",
    "/scripts/",
    "/.github/actions/",
    "/.github/workflows/",
    "/.github/CODEOWNERS",
    "/Makefile",
    "/Dockerfile",
    "/docker-compose*.yml",
    "/pyproject.toml",
    "/uv.lock",
    "/tests/fixtures/contabo_guard/",
    "/tests/unit/test_cluster_view.py",
    "/tests/unit/test_contabo_clusters_zero_trust_program.py",
    "/tests/unit/test_contabo_guard_battery.py",
    "/tests/unit/test_contabo_preapply_guard.py",
    "/tests/unit/test_contabo_stack.py",
)

CODEOWNERS_PATH = REPO_ROOT / ".github" / "CODEOWNERS"
SOLE_APPROVER = "@Kravalg"


def _parse_codeowners() -> list[tuple[str, tuple[str, ...]]]:
    """Return ``(glob, owners)`` rules in file order (blank/comment lines skipped)."""
    rules: list[tuple[str, tuple[str, ...]]] = []
    for raw in CODEOWNERS_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        glob, *owners = line.split()
        rules.append((glob, tuple(owners)))
    return rules


def _kravalg_globs() -> list[str]:
    """Return the globs whose only owner is ``@Kravalg`` (case-insensitive)."""
    return [
        glob
        for glob, owners in _parse_codeowners()
        if [owner.lower() for owner in owners] == [SOLE_APPROVER.lower()]
    ]


def _glob_to_patterns(glob: str) -> tuple[str, ...]:
    """Translate one CODEOWNERS glob into repo-relative fnmatch patterns."""
    anchored = glob.lstrip("/")
    if anchored.endswith("/"):
        prefix = anchored.rstrip("/")
        return (prefix, f"{prefix}/*")
    return (anchored,)


def _resolve_owner(path: str) -> str | None:
    """Return the owner CODEOWNERS assigns ``path`` (last matching rule wins)."""
    normalized = path.strip().lstrip("/")
    matched: str | None = None
    for glob, owners in _parse_codeowners():
        if any(fnmatch(normalized, pat) for pat in _glob_to_patterns(glob)):
            matched = owners[0] if owners else None
    return matched


def test_codeowners_file_exists() -> None:
    assert CODEOWNERS_PATH.is_file(), f"missing {CODEOWNERS_PATH}"


def test_kravalg_globs_equal_the_owned_list() -> None:
    globs = _kravalg_globs()
    assert len(globs) == len(set(globs)), "duplicate @Kravalg glob lines"
    assert set(globs) == set(OWNED)


def test_every_owned_glob_matches_a_file_and_resolves_to_kravalg() -> None:
    """A line for a deleted path protects nothing."""
    for glob in OWNED:
        assert list(REPO_ROOT.glob(glob.strip("/"))), glob
        sample = f"{glob}sample_file.py" if glob.endswith("/") else glob
        assert _resolve_owner(sample) == SOLE_APPROVER, glob


def test_unrelated_paths_have_no_owner() -> None:
    """Negative: other paths stay unowned (no catch-all '*' line)."""
    for unrelated in (
        "docs/x.md",
        "README.md",
        "tests/x.py",
        "tests/unit/test_codeowners.py",
    ):
        assert _resolve_owner(unrelated) is None, (
            f"unrelated path {unrelated!r} is unexpectedly owned "
            f"by {_resolve_owner(unrelated)!r} (over-scoping / catch-all leak)"
        )


def test_no_catch_all_wildcard_rule() -> None:
    """A bare ``*`` (or ``/``) catch-all would over-scope every path (D5)."""
    for glob, _owners in _parse_codeowners():
        assert glob not in {"*", "/", "/*", "**"}, f"catch-all rule {glob!r} present"


def test_codeowners_file_itself_owned_by_kravalg() -> None:
    """Edge: .github/CODEOWNERS itself is owned by @Kravalg."""
    assert _resolve_owner(".github/CODEOWNERS") == SOLE_APPROVER


def test_every_owned_line_owner_is_kravalg() -> None:
    """No other owner appears anywhere in the file (sole-approver invariant)."""
    for glob, owners in _parse_codeowners():
        assert [owner.lower() for owner in owners] == [SOLE_APPROVER.lower()], (
            f"line {glob!r} has owners {owners!r}, expected only {SOLE_APPROVER}"
        )


def test_live_infrastructure_is_owned_by_kravalg() -> None:
    """SEC-1: the platform tree and both Pulumi projects need the sole approver."""
    for path in (
        "platform/versions.yaml",
        "platform/projects/addon-argocd.yaml",
        "pulumi/clusters/__main__.py",
        "pulumi/state-backend/__main__.py",
    ):
        assert _resolve_owner(path) == SOLE_APPROVER
