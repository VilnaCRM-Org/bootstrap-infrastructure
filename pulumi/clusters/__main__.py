"""Contabo hosting stack (issue 749, S38.1).

Declares the servers the platform keeps, from the committed non-secret stack
config (``Pulumi.main.yaml``, ``Pulumi.rehearsal.yaml``):

* one ``contabo.Instance`` per entry of ``nodes``. Every instance is protected,
  retained on delete and ignores ``userData``, ``imageId``, ``rootPassword`` and
  ``sshKeys``, because changing any of them reinstalls the server. A node with
  a numeric ``importId`` adopts that existing server instead of ordering one.
  A ``REPLACE_WITH_...`` placeholder import id is skipped with a warning so a
  preview still runs; the guard ``unset-import`` refuses ``up`` until it is set.
* one firewall whose inbound rule has a non-empty source CIDR list (the
  provider is reported to panic on an empty one). It is not attached to any
  instance; attaching it is a separate reviewed change.

The ``pulumi_contabo`` SDK is generated in CI by ``pulumi package add
terraform-provider contabo/contabo <pin>`` from the exact pin in
``Pulumi.yaml`` and is not committed. Tests never import this module.
"""

from __future__ import annotations

from typing import Any

import pulumi_contabo as contabo

import pulumi

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
REINSTALL_PROPERTIES = ["userData", "imageId", "rootPassword", "sshKeys"]
# SSH and the k3s API server; other cluster ports follow with the k3s work.
CLUSTER_TCP_PORTS = ["22", "6443"]

config = pulumi.Config()


def _import_id(node: dict[str, Any]) -> str | None:
    """Return the node's import id; None when absent or still a placeholder."""
    value = node.get("importId")
    if value is None:
        return None
    text = str(value)
    if text.startswith(PLACEHOLDER_PREFIX):
        pulumi.log.warn(
            f"node {node['name']} importId is still {text}; this preview shows a "
            "create, and the unset-import guard refuses up until it is set"
        )
        return None
    return text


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
            ignore_changes=list(REINSTALL_PROPERTIES),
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


def main() -> None:
    """Declare every node and the firewall of the selected stack."""
    product_id = config.require("productId")
    region = config.require("region")
    nodes = config.require_object("nodes")
    instances = [_instance(node, product_id, region) for node in nodes]
    _firewall([str(item) for item in config.require_object("firewallSourceIpv4")])
    pulumi.export("instanceIds", [instance.id for instance in instances])


main()
