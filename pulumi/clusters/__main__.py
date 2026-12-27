"""Contabo hosting stack (issue 749, S38.1).

Declares the servers the platform keeps, from the committed non-secret stack
config (``Pulumi.main.yaml``, ``Pulumi.rehearsal.yaml``):

* one ``contabo.Instance`` per entry of ``nodes``. Every instance is protected,
  retained on delete and ignores ``userData``, ``imageId``, ``rootPassword`` and
  ``sshKeys``, because changing any of them reinstalls the server. A node with
  a numeric ``importId`` adopts that existing server instead of ordering one.
  A node whose ``importId`` is still a ``REPLACE_WITH_...`` placeholder is
  omitted with a warning so a preview still runs and shows no create for it;
  the guard ``unset-import`` refuses ``up`` until it is set.
* one firewall (issue 384, S1.3) whose only inbound rule accepts UDP 51820
  (WireGuard) from the public /32 addresses of the stack's own instances,
  read from the instance outputs by ``cluster_network``; a one-node stack has
  no rule. It is attached to the instances only when the committed boolean
  ``firewallAttach`` is true (default false); attaching is a reviewed change
  (issue 792). ``rehearsal`` attached first as the statefulness canary;
  ``main`` attaches after its nodes are verified (RI019).

* the R2 buckets of the stack (issues 386 and 796, S1.5; layout in
  ``_r2_layout.py``), each with a lifecycle that only aborts stale multipart
  uploads, and a lock where the layout has one. Every R2 resource is protected and
  retained on delete. The Cloudflare provider is declared explicitly without
  ``api_token``: the Terraform provider reads ``CLOUDFLARE_API_TOKEN`` from the
  environment, so the token never enters Pulumi state.

* Cloudflare Tunnel, Access and DNS resources (issue 751, S38.3; module
  ``_zero_trust.py``), declared only when the committed ``zeroTrust`` object has
  ``enabled: true``. The tunnel ids (not secret) are then exported as
  ``tunnelIds``, the Kubernetes API address per node as ``clusterEndpoints``
  and the declared public host names (issue 416) as ``publicHosts``.

* Cloudflare edge TLS settings and the Free managed WAF ruleset (issue 691,
  S36.9; module ``_edge_tls.py``), declared only when the committed ``edgeTls``
  object has ``enabled: true`` and ``zeroTrust.zoneId`` is set. They are then
  exported as ``edgeTls``.

* One Cloudflare cache response rule that keeps static 404s out of the cache
  (issue 694; module ``_edge_cache.py``), declared only when the committed
  ``edgeCache`` object has ``enabled: true`` and ``zeroTrust.zoneId`` is set.
  It is then exported as ``edgeCache``.

* Cloudflare rate limit, country and probe block (issues 689 and 690; module
  ``_edge_guard.py``, object ``edgeProtection``) and cache request rules (issue
  694; module ``_edge_cdn.py``, object ``edgeCdn``). Both stacks set the first with
  the country block only; no stack sets the second, so it is not declared.

* The five public DNS records of the mail relay (issue 774; module ``_mail.py``),
  declared only when the committed ``mail`` object has ``enabled: true`` and every
  value is set. Their names are then exported as ``mailRecords``.

The ``pulumi_contabo`` SDK is generated in CI by ``pulumi install`` from the
exact ``packages`` pin in ``Pulumi.yaml`` and is not committed. Unit tests run
this module against fake SDK modules (no provider, no network).
"""

from __future__ import annotations

from typing import Any

import _edge_cache
import _edge_cdn
import _edge_guard
import _edge_tls
import _mail
import _zero_trust
import cluster_network
import pulumi_cloudflare as cloudflare
import pulumi_contabo as contabo
from _r2_layout import (
    JURISDICTION,
    LOCATION,
    BucketSpec,
    buckets_for_stack,
    layout_key,
    lifecycle_rules,
    lock_rules,
)

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
REINSTALL_PROPERTIES = ["userData", "imageId", "rootPassword", "sshKeys"]
# The provider never reads region back, so an imported server would always
# show a region diff. A live server cannot move region; ignore it after create.
IGNORED_PROPERTIES = [*REINSTALL_PROPERTIES, "region"]

config = pulumi.Config()


def _is_placeholder_import(node: dict[str, Any]) -> bool:
    """Return True when the node's import id is still a ``REPLACE_WITH_`` value."""
    value = node.get("importId")
    return value is not None and str(value).startswith(PLACEHOLDER_PREFIX)


def _import_id(node: dict[str, Any]) -> str | None:
    """Return the node's real import id; None when the node has none."""
    value = node.get("importId")
    return None if value is None else str(value)


def _instance(node: dict[str, Any], product_id: str, region: str) -> contabo.Instance:
    """Declare one protected Cloud VPS 8 NVMe server."""
    return contabo.Instance(
        node["name"],
        display_name=node.get("displayName") or node["name"],
        product_id=product_id,
        region=region,
        opts=pulumi.ResourceOptions(
            protect=True,
            retain_on_delete=True,
            ignore_changes=list(IGNORED_PROPERTIES),
            import_=_import_id(node),
        ),
    )


def _firewall(instances: list[contabo.Instance]) -> pulumi.Output[Any]:
    """Declare the cluster firewall in the 0.1.44 block-list rule shape.

    The rules are an ``Output`` derived from the instance addresses, passed
    straight to the resource (never created inside ``apply``, which would hide
    the firewall from a preview). While an address is unknown the preview shows
    an unknown value, which the pre-apply guard refuses. ``instance_ids`` stays
    unset (detached) unless ``firewallAttach`` is true. Returns the peers.
    """
    peers = pulumi.Output.all(*[item.ip_configs for item in instances]).apply(
        cluster_network.peer_ipv4
    )
    attach = config.get_bool("firewallAttach") is True
    instance_ids = (
        pulumi.Output.all(*[item.id for item in instances]).apply(
            cluster_network.firewall_instance_ids
        )
        if attach
        else None
    )
    contabo.Firewall(
        "cluster-fw",
        name=f"{pulumi.get_stack()}-cluster",
        status="active",
        rules=peers.apply(cluster_network.firewall_rules),
        instance_ids=instance_ids,
        opts=pulumi.ResourceOptions(protect=True, retain_on_delete=True),
    )
    return peers


def _r2_buckets(
    account_id: str, specs: tuple[BucketSpec, ...], provider: cloudflare.Provider
) -> list[str]:
    """Declare each bucket, its lifecycle and its lock; return the names."""
    for spec in specs:
        options = pulumi.ResourceOptions(
            provider=provider, protect=True, retain_on_delete=True
        )
        bucket = cloudflare.R2Bucket(
            f"r2-{spec.name}",
            account_id=account_id,
            name=spec.name,
            jurisdiction=JURISDICTION,
            location=LOCATION,
            opts=options,
        )
        dependent = pulumi.ResourceOptions(
            provider=provider,
            protect=True,
            retain_on_delete=True,
            depends_on=[bucket],
        )
        cloudflare.R2BucketLifecycle(
            f"r2-lifecycle-{spec.name}",
            account_id=account_id,
            bucket_name=spec.name,
            jurisdiction=JURISDICTION,
            rules=lifecycle_rules(),
            opts=dependent,
        )
        if spec.lock is not None:
            cloudflare.R2BucketLock(
                f"r2-lock-{spec.name}",
                account_id=account_id,
                bucket_name=spec.name,
                jurisdiction=JURISDICTION,
                rules=lock_rules(spec.lock),
                opts=dependent,
            )
    return [spec.name for spec in specs]


def _edge_switches(
    provider: cloudflare.Provider, zero_trust: dict[str, Any] | None
) -> None:
    """Declare the protection and cache rulesets that the stack config turns on."""
    for key, module in (("edgeProtection", _edge_guard), ("edgeCdn", _edge_cdn)):
        exported = module.declare(
            provider, layout_key(pulumi.get_stack()), config.get_object(key), zero_trust
        )
        if exported is not None:
            pulumi.export(key, exported)


def _zone_records(provider: Any) -> None:
    """Declare what each zone needs behind its own switch, and export its names."""
    stack, zero_trust = layout_key(pulumi.get_stack()), config.get_object("zeroTrust")
    declared = {
        "edgeTls": _edge_tls.declare(
            provider, stack, config.get_object("edgeTls"), zero_trust
        ),
        "edgeCache": _edge_cache.declare(
            provider, stack, config.get_object("edgeCache"), zero_trust
        ),
        "mailRecords": _mail.declare(provider, config.get_object("mail"), zero_trust),
    }
    for name, value in declared.items():
        if value is not None:
            pulumi.export(name, value)


def main() -> None:
    """Declare every node and the firewall of the selected stack."""
    product_id = config.require("productId")
    region = config.require("region")
    nodes = config.require_object("nodes")
    instances = []
    for node in nodes:
        if _is_placeholder_import(node):
            pulumi.log.warn(
                f"node {node['name']} importId is still {node['importId']}; the "
                "node is omitted from this preview, and the unset-import guard "
                "refuses up until it is set"
            )
            continue
        instances.append(_instance(node, product_id, region))
    peers = _firewall(instances)
    pulumi.export("instanceIds", [instance.id for instance in instances])
    pulumi.export("peerIpv4", peers)
    # Resolve the layout first: an unknown stack declares no R2 resource.
    specs = buckets_for_stack(pulumi.get_stack())
    provider = cloudflare.Provider("cloudflare")
    account_id = config.require("cloudflareAccountId")
    pulumi.export("r2Buckets", _r2_buckets(account_id, specs, provider))
    # Name tunnels and Access objects by the stack file (main / rehearsal), the
    # name the reinstall helper uses, not by the CI stack alias (prod / test).
    node_names = [item["name"] for item in nodes if not _is_placeholder_import(item)]
    zero_trust = config.get_object("zeroTrust")
    declared = _zero_trust.declare(
        provider,
        account_id,
        layout_key(pulumi.get_stack()),
        node_names,
        zero_trust,
    )
    if declared is not None:
        tunnel_ids, public_hosts = declared
        pulumi.export("tunnelIds", tunnel_ids)
        pulumi.export("clusterEndpoints", _zero_trust.endpoints(node_names, zero_trust))
        if public_hosts:
            pulumi.export("publicHosts", public_hosts)
    _zone_records(provider)
    _edge_switches(provider, zero_trust)


main()
