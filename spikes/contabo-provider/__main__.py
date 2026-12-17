"""Scratch Pulumi program for the Contabo provider spike (issue 749).

The scenario comes from ``spike:scenario`` and is driven only by
``scripts/contabo_spike_run.py`` against a local file backend. Tests never
import this module. The ``pulumi_contabo`` SDK is generated in CI by
``pulumi package add terraform-provider contabo/contabo <version>`` with the
exact version read from ``Pulumi.yaml``, and stays out of git. Display names
and the firewall name carry the runner's per-run token. No AWS resources are
declared.
"""

from __future__ import annotations

import json

import pulumi_contabo as contabo

import pulumi

REINSTALL_PROPERTIES = ["userData", "imageId"]

config = pulumi.Config("spike")
scenario = config.require("scenario")


def _ignore_changes() -> list[str]:
    """Return ignoreChanges; only the unguarded reinstall attempt drops it."""
    if scenario == "reinstall" and config.get("ignoreChanges") == "false":
        return []
    return list(REINSTALL_PROPERTIES)


def _product_id() -> str:
    """Return VPS 8 NVMe, or the VPS 12 id only in the preview-only scenario."""
    if scenario == "product-preview":
        return config.require("upgradeProductId")
    return config.require("productId")


def _instance() -> contabo.Instance:
    """Declare one Cloud VPS in the EU for one month on the default image."""
    optional = {
        name: value
        for name, value in (
            ("image_id", config.get("imageId")),
            ("user_data", config.get("userData")),
        )
        if value
    }
    instance = contabo.Instance(
        "spike-vm",
        display_name=config.require("displayName"),
        product_id=_product_id(),
        region="EU",
        period=1,
        **optional,
        opts=pulumi.ResourceOptions(protect=False, ignore_changes=_ignore_changes()),
    )
    pulumi.export("instanceIds", [instance.id])
    return instance


def _firewall() -> contabo.Firewall:
    """Declare a firewall whose inbound rule has an empty source CIDR (P1).

    ``rules``, ``inbound`` and ``src_cidr`` are block lists in the 0.1.44
    schema, so each is passed as a list of blocks.
    """
    attach = json.loads(config.get("attachInstanceIds") or "[]")
    extra = {"instance_ids": attach} if attach else {}
    return contabo.Firewall(
        "spike-fw",
        name=config.require("firewallName"),
        status="active",
        rules=[
            {
                "inbound": [
                    {
                        "protocol": "tcp",
                        "dest_ports": ["22"],
                        "src_cidr": [{"ipv4": []}],
                        "action": "accept",
                        "status": "active",
                    }
                ]
            }
        ],
        **extra,
        opts=pulumi.ResourceOptions(protect=False),
    )


if scenario == "firewall":
    _firewall()
else:
    _instance()
