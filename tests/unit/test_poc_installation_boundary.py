"""Runtime source cannot silently enter the installed operator seed protocol."""

import json

from seed import poc_runtime as runtime
from seed import policy_registry
from test_poc_runtime import decision
from test_seed_policy_registry import key_for


def test_governor_explicitly_blocks_runtime_installation():
    seed = policy_registry.build_registry(
        "test",
        account_id=policy_registry.ACCOUNTS["test"],
        seed_key=key_for("test"),
    )
    governor = next(
        row
        for row in seed.principals
        if row.arn.endswith("/GitHubGovernanceApply-test")
    )
    # Check unconditional denials only; do not pretend to simulate the complete
    # IAM condition dialect or infer an Allow from a missing explicit Deny.
    denials = {
        "Statement": [
            statement
            for row in seed.policies
            if row.arn in governor.guard_arns
            for statement in json.loads(row.document_json)["Statement"]
            if statement["Effect"] == "Deny" and "Condition" not in statement
        ]
    }
    document = json.dumps(denials)
    policies, principals = runtime.enrollment_records()
    for principal in principals:
        for action in (
            "iam:GetRole",
            "iam:CreateRole",
            "iam:PutRolePermissionsBoundary",
            "iam:PutRolePolicy",
            "iam:AttachRolePolicy",
            "iam:UpdateAssumeRolePolicy",
            "iam:PassRole",
        ):
            assert decision(document, action, principal.arn) == "explicit-deny"
    for policy in policies:
        for action in ("iam:GetPolicy", "iam:CreatePolicyVersion"):
            assert decision(document, action, policy.arn) == "explicit-deny"
