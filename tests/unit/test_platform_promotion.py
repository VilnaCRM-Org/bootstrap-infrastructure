"""Tests of the promotion model of the platform, which is off (S4.6, S8.10, FR-28)."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import platform_promotion as pp  # noqa: E402
import platform_tree as tree  # noqa: E402

NOW = datetime(2027, 1, 10, 12, tzinfo=UTC)
COMMIT = "a" * 40
CONSUMERS = ["crm-test/crm", "website-test/website"]


def ago(**parts: Any) -> datetime:
    return NOW - timedelta(**parts)


def record(**changes: Any) -> dict[str, Any]:
    consumers = [
        {"rollout": name, "phase": "Healthy", "seen": ago(minutes=5)}
        for name in CONSUMERS
    ]
    good = {
        "commit": COMMIT,
        "since": ago(hours=25),
        "seen": ago(minutes=5),
        "consumers": consumers,
    }
    return {**good, **changes}


def queue(**requested: datetime) -> list[dict[str, Any]]:
    return [{"name": name, "requested": time} for name, time in requested.items()]


def reasons(changes: dict[str, Any], **others: datetime) -> list[str]:
    promotions = pp.parse_promotions(queue(platform=ago(minutes=10), **others))
    parsed = pp.parse_record(record(**changes))
    return pp.decide(parsed, COMMIT, CONSUMERS, promotions, NOW)


def test_a_day_in_test_with_healthy_services_is_enough() -> None:
    assert reasons({}) == []


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"commit": "b" * 40}, "the record is about"),
        ({"since": ago(hours=24)}, "it soaked for 23.9 of 24 hours"),
        ({"since": ago(hours=30), "seen": ago(hours=2)}, "more than an hour old"),
        ({"since": ago(hours=30), "seen": NOW + timedelta(hours=1)}, "not in order"),
    ],
)
def test_the_soak_must_be_of_this_commit_long_and_recent(
    changes: dict[str, Any], message: str
) -> None:
    (found,) = reasons(changes)
    assert message in found


def test_every_service_of_test_must_be_healthy_now() -> None:
    crm, website = record()["consumers"]
    broken = [{**crm, "phase": "Degraded"}, website]
    assert reasons({"consumers": broken}) == ["crm-test/crm is Degraded in test"]
    assert reasons({"consumers": [crm]}) == ["website-test/website is missing in test"]
    stale = [crm, {**website, "seen": ago(hours=3)}]
    assert "was not looked at" in reasons({"consumers": stale})[0]
    parsed = pp.parse_record(record())
    assert "no service runs" in pp.record_problems(parsed, COMMIT, [], NOW)[0]


def test_the_later_promotion_waits() -> None:
    assert reasons({}, website=ago(minutes=20)) == [
        "the promotion of website came first"
    ]
    assert reasons({}, website=ago(minutes=5)) == []
    assert reasons({}, website=ago(minutes=10)) != []
    running = pp.parse_promotions(
        queue(platform=ago(minutes=10), website=ago(minutes=5), crm=ago(minutes=20))
    )
    assert pp.before("website", running) == ["platform"]
    assert pp.before("crm", running) == []


def test_exactly_one_of_two_promotions_may_go() -> None:
    for minutes in (5, 10, 20):
        both = pp.parse_promotions(
            queue(platform=ago(minutes=10), website=ago(minutes=minutes))
        )
        assert bool(pp.before("platform", both)) != bool(pp.before("website", both))


def test_a_promotion_must_be_in_the_list_once() -> None:
    with pytest.raises(pp.PromotionError, match="must have one entry for platform"):
        pp.before("platform", [])
    twice = pp.parse_promotions([*queue(platform=NOW), *queue(platform=NOW)])
    with pytest.raises(pp.PromotionError, match="must have one entry"):
        pp.before("platform", twice)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"extra": 1}, "exactly the keys"),
        ({"commit": "abc"}, "full commit SHA"),
        ({"commit": 7}, "must be a text"),
        ({"since": "yesterday"}, "record.since must be a time"),
        ({"consumers": {}}, "must be a list"),
        ({"consumers": ["x"]}, "exactly the keys"),
        ({"consumers": record()["consumers"][:1] * 2}, "repeats crm-test/crm"),
    ],
)
def test_the_template_of_the_record_is_strict(
    changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(pp.PromotionError, match=message):
        pp.parse_record(record(**changes))


def test_a_time_without_a_zone_is_utc() -> None:
    parsed = pp.parse_record(record(since=datetime(2027, 1, 9)))
    assert parsed.since == datetime(2027, 1, 9, tzinfo=UTC)


def write(path: Path, data: Any) -> str:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return str(path)


def test_the_commands_answer_with_their_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, deploy in (("crm", {"test": True}), ("later", None)):
        path = tmp_path / pp.TENANTS / f"{name}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        write(path, {"tenant": {"name": name, "deploy": deploy}})
    good = write(tmp_path / "record", record())
    line = write(tmp_path / "queue", queue(platform=NOW))
    base = ["--root", str(tmp_path)]
    check = [*base, "check-record", "--record", good, "--commit"]
    decide = [*base, "decide", "--promotions", line, "--commit", COMMIT, "--record"]
    assert pp.main([*check, COMMIT], NOW) == 0
    assert pp.main([*decide, good], NOW) == 0
    assert capsys.readouterr().out == "ready\nready\n"
    assert pp.main([*check, "b" * 40], NOW) == 1
    assert "wait: the record is about" in capsys.readouterr().out
    # The real clock is much earlier or later than the record.
    assert pp.main([*check, COMMIT]) == 1
    missing = str(tmp_path / "missing")
    assert pp.main([*decide, missing], NOW) == 1
    assert "error:" in capsys.readouterr().err


def test_the_services_of_test_are_the_consumers() -> None:
    first, last = CONSUMERS
    found = pp.expected_consumers(ROOT)
    gateway, users = "api-gateway-test/api-gateway", "user-service-test/user-service"
    assert found == [gateway, first, users, last]


def _apply(document: Any, operations: list[dict[str, str]]) -> Any:
    for operation in operations:
        *parents, last = operation["path"].strip("/").split("/")
        node = document
        for part in parents:
            node = node[int(part)] if isinstance(node, list) else node[part]
        assert operation["op"] == "replace" and last in node
        node[last] = operation["value"]
    return document


def test_the_proposal_moves_every_revision_of_prod_and_nothing_else() -> None:
    proposal = pp.proposal(ROOT)
    root = proposal[pp.ROOT_APP]
    assert root["spec"]["source"]["targetRevision"] == tree.PROD_REVISION
    patches = proposal["platform/root/prod/kustomization.yaml"]
    assert [item["target"]["name"] for item in patches] == [
        "addons",
        "services-kafka",
        "services",
        "tenancy",
    ]
    for item in patches:
        path = ROOT / pp.APPSETS / f"{item['target']['name']}.yaml"
        before = path.read_text(encoding="utf-8")
        assert before.count(pp.TEST_REVISION) == len(yaml.safe_load(item["patch"]))
        after = _apply(yaml.safe_load(before), yaml.safe_load(item["patch"]))
        assert pp.TEST_REVISION not in yaml.safe_dump(after)


def test_nothing_of_the_model_is_switched_on(
    capsys: pytest.CaptureFixture[str],
) -> None:
    for env in ("test", "prod"):
        app = yaml.safe_load((ROOT / f"platform/root/{env}.yaml").read_text())
        assert app["spec"]["source"]["targetRevision"] == tree.REVISION
    workflows = (ROOT / ".github/workflows").glob("*.yml")
    assert not [path for path in workflows if "platform_promotion" in path.read_text()]
    assert pp.main(["--root", str(ROOT), "render"]) == 0
    assert pp.ROOT_APP in capsys.readouterr().out
