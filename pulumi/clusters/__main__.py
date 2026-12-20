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
* one firewall whose inbound rule has a non-empty source CIDR list (the
  provider is reported to panic on an empty one). It is not attached to any
  instance; attaching it is a separate reviewed change.

* the R2 buckets of the stack (issue 386, S1.5; layout in ``_r2_layout.py``),
  each with a lifecycle that only aborts stale multipart uploads (a follow-up
  story adds the other buckets and their locks). Every R2 resource is protected and
  retained on delete. The Cloudflare provider is declared explicitly without
  ``api_token``: the Terraform provider reads ``CLOUDFLARE_API_TOKEN`` from the
  environment, so the token never enters Pulumi state.

The ``pulumi_contabo`` SDK is generated in CI by ``pulumi install`` from the
exact ``packages`` pin in ``Pulumi.yaml`` and is not committed. Unit tests run
this module against fake SDK modules (no provider, no network).
"""

from __future__ import annotations

from typing import Any

import pulumi_cloudflare as cloudflare
import pulumi_contabo as contabo
from _r2_layout import (
    JURISDICTION,
    LOCATION,
    BucketSpec,
    buckets_for_stack,
    lifecycle_rules,
)

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
REINSTALL_PROPERTIES = ["userData", "imageId", "rootPassword", "sshKeys"]
# The provider never reads region back, so an imported server would always
# show a region diff. A live server cannot move region; ignore it after create.
IGNORED_PROPERTIES = [*REINSTALL_PROPERTIES, "region"]
# SSH and the k3s API server; other cluster ports follow with the k3s work.
CLUSTER_TCP_PORTS = ["22", "6443"]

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


def _firewall(source_ipv4: list[str]) -> contabo.Firewall:
    """Declare the cluster firewall in the 0.1.44 block-list rule shape."""
    if not source_ipv4:
        raise ValueError("firewallSourceIpv4 must not be empty; no implicit allow-all")
    return contabo.Firewall(
        "cluster-fw",
        name=f"{pulumi.get_stack()}-cluster",
        status="active",
        rules=[
            {
                "inbound": [
                    {
                        "protocol": "tcp",
                        "dest_ports": list(CLUSTER_TCP_PORTS),
                        "src_cidr": [{"ipv4": list(source_ipv4)}],
                        "action": "accept",
                        "status": "active",
                    }
                ]
            }
        ],
        opts=pulumi.ResourceOptions(protect=True, retain_on_delete=True),
    )


def _r2_buckets(
    account_id: str, specs: tuple[BucketSpec, ...], provider: cloudflare.Provider
) -> list[str]:
    """Declare each bucket and its lifecycle; return the names."""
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
    return [spec.name for spec in specs]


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
    _firewall([str(item) for item in config.require_object("firewallSourceIpv4")])
    pulumi.export("instanceIds", [instance.id for instance in instances])
    # Resolve the layout first: an unknown stack declares no R2 resource.
    specs = buckets_for_stack(pulumi.get_stack())
    provider = cloudflare.Provider("cloudflare")
    pulumi.export(
        "r2Buckets",
        _r2_buckets(config.require("cloudflareAccountId"), specs, provider),
    )


main()
