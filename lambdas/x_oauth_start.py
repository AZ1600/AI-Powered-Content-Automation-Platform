"""Starts X OAuth for one managed account.

Requires the automation key. Without it, anyone who knows the public API address
could connect their own X account in place of a managed one.
"""

from __future__ import annotations

import json
import os

from common import (
    ACCOUNT_IDS,
    build_authorize_url,
    build_s256_pair,
    random_token,
    require_automation_key,
    response,
    ttl_epoch,
    utc_now,
)

try:
    import boto3
except ImportError:  # pragma: no cover
    boto3 = None


def lambda_handler(event, _context):
    try:
        require_automation_key(event)
        account_id = str(json.loads(event.get("body") or "{}").get("account_id", "")).strip()
        if account_id not in ACCOUNT_IDS:
            return response(400, {"provider": "x", "error": "Unsupported account_id"})

        state = random_token(18)
        code_verifier, code_challenge = build_s256_pair()
        table = boto3.resource("dynamodb").Table(os.environ["X_STATE_TABLE_NAME"])
        table.put_item(
            Item={
                "PK": f"STATE#{state}",
                "SK": "X",
                "account_id": account_id,
                "code_verifier": code_verifier,
                "created_at": utc_now(),
                "expires_at": ttl_epoch(1),
            }
        )
        return response(200, {"provider": "x", "authorize_url": build_authorize_url(state, code_challenge)})
    except PermissionError as exc:
        return response(401, {"provider": "x", "status": "unauthorized", "error": str(exc)})
    except json.JSONDecodeError:
        return response(400, {"provider": "x", "error": "Request body must be JSON"})
