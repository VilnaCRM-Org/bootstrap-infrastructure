"""The rendered diff of a service pull request (S36.28)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import release_record as rr  # noqa: E402
import service_manifest_diff as sd  # noqa: E402


def record(digit: str) -> str:
    return rr.FULL.format(
        schema=1,
        service="web",
        source_sha=digit * 40,
        image_digest=f"sha256:{digit * 64}",
        chart_version="0.1.0",
        chart_digest=f"sha256:{digit * 64}",
    )


class Helm:
    """Renders the values files and the image digest it gets."""

    def __init__(self, error: str = "", side: str = "head") -> None:
        self.calls: list[list[str]] = []
        self.error, self.side = error, side

    def __call__(self, argv: list[str], env: dict[str, str]) -> Any:
        self.calls.append(argv)
        assert "GH_TOKEN" not in env
        if self.error and argv[1] == "template" and f"/{self.side}/" in argv[3]:
            return subprocess.CompletedProcess(argv, 1, "", self.error)
        if argv[1] == "pull":
            chart = Path(argv[-1]) / "web"
            chart.mkdir(parents=True)
            for name in ("values.yaml", "values-test.yaml", "values-prod.yaml"):
                (chart / name).write_text("published: true\n")
        files = [argv[i + 1] for i, arg in enumerate(argv) if arg == "--values"]
        text = "".join(Path(file).read_text() for file in files) + argv[-1] + "\n"
        return subprocess.CompletedProcess(argv, 0, text, "")


@pytest.fixture
def trees(tmp_path: Path) -> Path:
    for side in ("base", "head"):
        chart = tmp_path / side / "deploy/chart"
        chart.mkdir(parents=True)
        (chart / "Chart.yaml").write_text("name: web\n")
        (chart / "release.yaml").write_text(record("1"))
        for name in ("values.yaml", "values-test.yaml", "values-prod.yaml"):
            (chart / name).write_text("replicas: 1\n")
    return tmp_path


def run(trees: Path, helm: Any) -> tuple[int, str]:
    out = trees / "out/diff.md"
    argv = ["--service", "web", "--base", str(trees / "base")]
    argv += ["--head", str(trees / "head"), "--helm", "helm", "--out", str(out)]
    code = sd.main(argv, runner=helm)
    return code, out.read_text() if out.exists() else ""


def test_a_values_change_shows_in_its_environment_only(trees: Path) -> None:
    (trees / "head/deploy/chart/values-test.yaml").write_text("replicas: 2\n")
    helm = Helm()
    code, text = run(trees, helm)
    assert code == 0
    assert "-replicas: 1\n+replicas: 2" in text and "prod: no rendered change." in text
    assert "Compared: deploy/chart." in text
    namespaces = {c[c.index("--namespace") + 1] for c in helm.calls if "template" in c}
    assert namespaces == {"web", "web-test"}


def test_a_release_compares_the_published_charts_by_digest(trees: Path) -> None:
    (trees / "head/deploy/chart/release.yaml").write_text(record("2"))
    helm = Helm()
    code, text = run(trees, helm)
    assert code == 0 and "published charts of the two releases" in text
    assert f"+vilna-service.image.digest=sha256:{'2' * 64}" in text
    pulled = [call[2] for call in helm.calls if call[1] == "pull"]
    assert pulled == [
        f"oci://ghcr.io/vilnacrm-org/charts/web@sha256:{digit * 64}" for digit in "21"
    ]


def test_the_first_release_has_an_empty_base(trees: Path) -> None:
    (trees / "base/deploy/chart/release.yaml").write_text(rr.placeholder("web"))
    (trees / "head/deploy/chart/release.yaml").write_text(record("2"))
    code, text = run(trees, Helm())
    assert code == 0 and "+published: true" in text


def test_a_new_chart_without_a_release_has_an_empty_base(trees: Path) -> None:
    for path in (trees / "base/deploy/chart").iterdir():
        path.unlink()
    (trees / "head/deploy/chart/release.yaml").unlink()
    code, text = run(trees, Helm())
    assert code == 0 and f"digest=sha256:{'0' * 64}" in text


@pytest.mark.parametrize(
    ("error", "file"),
    [
        ("error at (web/templates/all.yaml:3:4): bad", "templates/all.yaml"),
        ("failed to parse /tmp/x/deploy/chart/values-prod.yaml: a", "values-prod.yaml"),
        ("something else", ""),
    ],
)
def test_a_render_failure_fails_and_names_the_file(
    trees: Path, capsys: pytest.CaptureFixture[str], error: str, file: str
) -> None:
    code, text = run(trees, Helm(error))
    assert (code, text) == (1, "")
    want = f"::error file=deploy/chart/{file}".rstrip("/")
    assert capsys.readouterr().out.startswith(f"{want}::helm template: ")


def test_a_broken_base_is_a_note_only(trees: Path) -> None:
    code, text = run(trees, Helm("old fault ```", side="base"))
    assert code == 0 and "The base does not render:\n\n````\nhelm template" in text


def test_a_malformed_release_file_fails(
    trees: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (trees / "head/deploy/chart/release.yaml").write_text("image: mine\n")
    assert run(trees, Helm())[0] == 1
    assert "file=deploy/chart/release.yaml::" in capsys.readouterr().out


def test_a_helm_that_does_not_start_fails(
    trees: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid")

    def broken(_argv: Any, env: dict[str, str]) -> Any:
        assert env["HTTPS_PROXY"] == "http://proxy.invalid"
        raise OSError("no such file")

    assert run(trees, broken)[0] == 1


def test_the_default_runner_captures_the_output() -> None:
    result = sd._run([sys.executable, "-c", "print(1)"], {})
    assert (result.returncode, result.stdout) == (0, "1\n")


def test_the_service_name_is_checked(trees: Path) -> None:
    argv = ["--base", "b", "--head", "h", "--helm", "x", "--out", "o"]
    with pytest.raises(SystemExit):
        sd.main(["--service", "../evil", *argv])
