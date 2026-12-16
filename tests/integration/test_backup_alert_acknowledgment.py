"""Run the staged v2 acknowledgment shell with a local AWS stub, never live SQS."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

triage = importlib.import_module("operations_alert_triage")
ROOT = Path(__file__).resolve().parents[2]
TOPIC = "arn:aws:sns:eu-central-1:123456789012:operations"
CONTEXT = triage.IssueContext("queue", "123456789012", "eu-central-1", "")


def backup_message(receipt: str, state: str, status_message: object):
    event = {
        "source": "aws.backup",
        "detail-type": "Backup Job State Change",
        "account": CONTEXT.account_id,
        "region": CONTEXT.region,
        "id": f"event-{receipt}",
        "time": "2026-09-06T00:00:00Z",
        "detail": {
            "backupJobId": "job",
            "state": state,
            "statusMessage": status_message,
        },
    }
    return {
        "MessageId": f"message-{receipt}",
        "ReceiptHandle": receipt,
        "Body": json.dumps(
            {
                "Type": "Notification",
                "TopicArn": TOPIC,
                "MessageId": f"sns-{receipt}",
                "Message": json.dumps(event),
            }
        ),
    }




