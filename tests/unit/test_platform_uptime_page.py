"""Tests of the add-on ``uptime-page`` (issue 475): what it asks and may show."""

from __future__ import annotations

import re
from typing import Any

import yaml
from test_platform_tree_support import ROOT, pt

ADDON = ROOT / "platform/addons/uptime-page"
LIVE, TEST = "Live services", "Test environment"
AGENT = "VilnaCRM-Uptime/1.0 (+https://uptime.vilnacrm.com)"


def load(path: str) -> Any:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def gatus() -> Any:
    """The configuration without a receiver: the template lines alone are dropped."""
    text = (ADDON / "files/gatus.yaml").read_text(encoding="utf-8")
    assert "$" not in text, "Gatus expands it as an environment variable"
    text = re.sub(r" +# \{\{ with .*?\{\{ end \}\}\n", "", text, flags=re.DOTALL)
    return yaml.safe_load(text)


CONFIG = gatus()
CHECKS = [item for item in CONFIG["endpoints"] if item.get("enabled", True)]
PAGES = [item for item in CHECKS if item["url"].startswith("https://")]


def test_both_groups_ask_the_public_hosts_of_their_zone() -> None:
    asked = {(item["group"], item["url"]) for item in CHECKS}
    wanted = set()
    for group, zone in ((LIVE, "vilnacrm.com"), (TEST, "vilnacrmtest.com")):
        wanted |= {
            (group, f"https://{zone}/"),
            (group, f"https://www.{zone}/"),
            (group, f"https://app.{zone}/"),
            (group, f"tls://{zone}:443"),
        }
    assert asked == wanted
    assert len(CHECKS) == len(wanted)


def test_a_refused_monitor_is_a_failed_check_with_a_reason() -> None:
    for item in PAGES:
        status, refused, marker, speed = item["conditions"]
        assert status == "[STATUS] == 200"
        assert refused == "[STATUS] != any(403, 429)"
        assert marker.startswith("[BODY] == pat(*")
        assert speed == "[RESPONSE_TIME] < 5000"
        # A redirect to another page is no answer of this one.
        assert item["client"] == {"timeout": "10s", "ignore-redirect": True}
        assert item["headers"] == {"User-Agent": AGENT}
        assert item["interval"] == "60s"
        assert item.get("method", "GET") == "GET"


def test_the_app_is_labelled_while_its_host_shows_the_holding_page() -> None:
    page = (ROOT / "platform/addons/holding-page/files/index.html").read_text("utf-8")
    hosts = {
        host
        for env in ("test", "prod")
        for host in load(f"platform/addons/holding-page/values-{env}.yaml")["hostnames"]
    }
    for item in PAGES:
        marker = item["conditions"][2].removeprefix("[BODY] == pat(*")[:-2]
        host = item["url"].removeprefix("https://").rstrip("/")
        assert (marker in page) is (host in hosts)
        assert (item["name"] == "App (opening soon)") is (host in hosts)
        assert (marker == "app-runtime-config") is (item["name"] == "App")


def test_nothing_internal_can_reach_the_page() -> None:
    for item in CONFIG["endpoints"]:
        assert item["ui"] == {
            "hide-hostname": True,
            "hide-url": True,
            "hide-port": True,
            "hide-errors": True,
            "dont-resolve-failed-conditions": True,
        }
        assert re.search(r"//([a-z]+\.)?vilnacrm(test)?\.com[:/]", item["url"])
        assert "[IP]" not in "".join(item["conditions"])
    # The port of the page would serve the metrics; nobody may push a result.
    assert CONFIG["metrics"] is False
    assert not {"external-endpoints", "remote", "alerting", "suites"} & set(CONFIG)


def test_services_that_do_not_exist_are_off() -> None:
    off = [item for item in CONFIG["endpoints"] if item not in CHECKS]
    assert [item["name"] for item in off] == ["API", "Accounts and sign-in", "App"]
    assert all(item["enabled"] is False for item in off)


def test_the_history_is_bounded_and_the_monitor_knows_that_it_is_offline() -> None:
    assert CONFIG["storage"] == {
        "type": "sqlite",
        "path": "/data/uptime.db",
        "caching": True,
        "maximum-number-of-results": 100,
        "maximum-number-of-events": 50,
    }
    # An outage of Cloudflare must count, so its own resolver cannot be the target.
    checker = CONFIG["connectivity"]["checker"]
    assert checker == {"target": "9.9.9.9:53", "interval": "60s"}
    policy = (ADDON / "templates/networkpolicy.yaml").read_text(encoding="utf-8")
    assert "cidr: 9.9.9.9/32" in policy


def test_the_proxy_reaches_gatus_and_keeps_the_page_out_of_search_engines() -> None:
    proxy = (ADDON / "files/nginx.conf").read_text(encoding="utf-8")
    assert f"proxy_pass http://127.0.0.1:{CONFIG['web']['port']};" in proxy
    assert 'add_header X-Robots-Tag "noindex, nofollow" always;' in proxy
    # A second add_header block inside a location would drop all of these.
    assert not re.search(r"location[^}]*add_header", proxy)
    assert "if ($request_method !~ ^(GET|HEAD)$) {\n      return 405;" in proxy
    assert "access_log off;" in proxy
    # The limits have one key for everybody, so that many addresses cannot pass them.
    assert re.findall(r"limit_(?:req|conn)_zone (\S+)", proxy) == ["$server_port"] * 2
    assert "limit_req zone=requests burst=" in proxy
    assert "limit_conn connections " in proxy
    assert "proxy_max_temp_file_size 0;" in proxy
    # The parent domain is that of the website, so no cookie passes in either direction.
    assert 'proxy_set_header Cookie "";' in proxy
    assert "proxy_hide_header Set-Cookie;" in proxy


def test_both_images_equal_the_pins() -> None:
    values = load("platform/addons/uptime-page/values.yaml")
    pins = load("platform/versions.yaml")["addons"]["uptime-page"]["images"]
    used = [
        {"name": item["repository"], "tag": item["tag"], "digest": item["digest"]}
        for item in (values["proxyImage"], values["image"])
    ]
    assert used == pins
    # `make test-platform-tenancy` tests the proxy in the same image.
    proxy = values["proxyImage"]
    image = f"{proxy['repository']}:{proxy['tag']}@{proxy['digest']}"
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert f"UPTIME_PROXY_IMAGE = {image}\n" in makefile


def test_it_has_no_right_in_the_cluster() -> None:
    assert "uptime-page" not in pt.ADDON_CLUSTER_KINDS
    assert "uptime-page" not in pt.ADDON_EXTRA_NAMESPACES
    project = load("platform/projects/addon-uptime-page.yaml")["spec"]
    kinds = {item["kind"] for item in project["namespaceResourceWhitelist"]}
    assert not kinds & {"Role", "RoleBinding", "Secret", "ServiceAccount"}
    assert "clusterResourceWhitelist" not in project
    policies = ROOT / "platform/addons/admission-policies"
    for file in policies.glob("values*.yaml"):
        assert "uptime-page" not in file.read_text(encoding="utf-8")


def test_prod_refuses_every_switch() -> None:
    """``test_platform_status_page.py`` checks the values of all these switches."""
    assert {
        ("cloudflared", ("uptimePage", "enabled")),
        ("namespaces", ("namespaces", "uptime-page", "enabled")),
        ("uptime-page", ("enabled",)),
    } <= set(pt.TEST_ONLY_SWITCHES)


def test_the_closed_network_stays_exactly_where_the_namespace_exists() -> None:
    """Without the namespace Argo CD could not create it; without it no prune."""
    for env in ("local", "test", "prod"):
        page = load(f"platform/addons/uptime-page/values-{env}.yaml")
        spaces = load(f"platform/addons/namespaces/values-{env}.yaml")
        exists = pt._dig(spaces, "namespaces", "uptime-page", "enabled")
        assert bool(page.get("keep")) is bool(exists) is (env == "test")


def test_no_check_can_reach_a_node() -> None:
    values = load("platform/addons/uptime-page/values.yaml")
    tenancy = load("platform/tenancy/values.yaml")
    assert values["nodeCidrs"] == tenancy["cluster"]["nodeCidrs"]


def test_the_host_is_not_in_the_public_hosts_of_a_cluster() -> None:
    """Its address is ``uptimePage``: a record in prod, a route in test."""
    for name in ("main", "rehearsal"):
        stack = load(f"pulumi/clusters/Pulumi.{name}.yaml")["config"]
        zero_trust = stack["contabo-clusters:zeroTrust"]
        assert "uptime" not in zero_trust["publicHosts"]["hosts"]
        assert set(zero_trust["uptimePage"]) == {"enabled", "tunnelId"}
