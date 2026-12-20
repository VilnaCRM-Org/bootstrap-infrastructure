"""Contract and stack-file reads of the cluster secrets helper (names only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from _cluster_secrets_errors import UsageError
from _cluster_secrets_github import WG_PREFIX
from _cluster_secrets_keys import REPO_ROOT

CLUSTERS_DIR = REPO_ROOT / "pulumi" / "clusters"
CONTRACT_NAME = "cluster-secrets.json"
PLACEHOLDER = "REPLACE_WITH_"
SCOPES = ("environment", "organization")
SOURCES = ("generated", "owner", "r2-etcd-key", "state-backend")
FINGERPRINT_KEY = "contabo-clusters:sealingKeyFingerprint"
NODES_KEY = "contabo-clusters:nodes"


def load_contract(clusters_dir: Path = CLUSTERS_DIR) -> dict[str, Any]:
    """Load and shape-check the secret contract (names and scope only)."""
    data = json.loads((clusters_dir / CONTRACT_NAME).read_text(encoding="utf-8"))
    for row in data["secrets"]:
        if row["scope"] not in SCOPES or row["source"] not in SOURCES:
            raise UsageError(f"contract row {row['name']} has an invalid scope/source")
    return data


def env_names(contract: dict[str, Any], env: str) -> set[str]:
    """Names the environment of ``env`` must hold."""
    return {
        row["name"]
        for row in contract["secrets"]
        if row["scope"] == "environment" and env in row["environments"]
    }


def bootstrap_names(contract: dict[str, Any]) -> set[str]:
    """Every environment-scoped name; none may exist at repo or org level."""
    return {r["name"] for r in contract["secrets"] if r["scope"] == "environment"}


def stack_config(clusters_dir: Path, contract: dict[str, Any], env: str) -> dict:
    """Read the ``config`` mapping of the stack file of ``env``."""
    path = clusters_dir / contract["environments"][env]["stack_file"]
    return yaml.safe_load(path.read_text(encoding="utf-8"))["config"]


def node_names(config: dict[str, Any]) -> list[str]:
    """Node names of a stack config."""
    return [node["name"] for node in config.get(NODES_KEY, [])]


def wg_name(node: str) -> str:
    """Environment secret name of a node's WireGuard private key."""
    return WG_PREFIX + node.upper().replace("-", "_")


def stack_fingerprint(config: dict[str, Any]) -> str | None:
    """Committed sealing fingerprint, or None when absent or a placeholder."""
    value = config.get(FINGERPRINT_KEY)
    if not isinstance(value, str) or value.startswith(PLACEHOLDER):
        return None
    return value
