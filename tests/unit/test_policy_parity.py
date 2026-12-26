"""The AWS rules of the old policy pack have no gap in the new stack (S36.26)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import contabo_preapply_guard as guard  # noqa: E402

# One type for each of the eight rules, and the IAM types of PM-197 and PM-215.
AWS_TYPES = (
    "aws:s3/bucket:Bucket",
    "aws:ebs/volume:Volume",
    "aws:rds/instance:Instance",
    "aws:rds/cluster:Cluster",
    "aws:cloudfront/distribution:Distribution",
    "aws:ec2/securityGroup:SecurityGroup",
    "aws:vpc/securityGroupIngressRule:SecurityGroupIngressRule",
    "aws:iam/role:Role",
    "aws:iam/policy:Policy",
    "aws:iam/rolePolicy:RolePolicy",
    "aws:iam/user:User",
    "aws:accessanalyzer/analyzer:Analyzer",
    "aws-native:iam:Role",
)


@pytest.mark.parametrize("token", AWS_TYPES)
@pytest.mark.parametrize("operation", ["create", "update", "import"])
def test_a_preview_with_an_aws_resource_is_refused(token: str, operation: str) -> None:
    urn = f"urn:pulumi:main::clusters::{token}::new"
    step = {"op": operation, "urn": urn, "newState": {"type": token, "inputs": {}}}
    result = guard.check_preview({"steps": [step]})
    assert not result.ok
    assert "not on the allowed Contabo/Pulumi resource-type list" in result.findings[0]


@pytest.mark.parametrize("row", ["PM-197", "PM-215"])
def test_the_accepted_exceptions_name_their_story(row: str) -> None:
    path = ROOT / "specs/issue-307-k8s-native-platform/parity-matrix.md"
    rows = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith(f"| {row} ") and "Greenfield" in line
    ]
    assert any("Access Analyzer" in line and "verified by S" in line for line in rows)
