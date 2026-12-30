"""Attaches an uploaded image to a queued post without changing its schedule."""

from __future__ import annotations

import json
import os

from common import require_automation_key, response, utc_now

try:
    import boto3
    from boto3.dynamodb.conditions import Attr
except ImportError:  # pragma: no cover
    boto3 = None
    Attr = None


ALLOWED_MEDIA_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_MEDIA_BYTES = 5 * 1024 * 1024


def _posts_table():
    if boto3 is None:
        return None
    return boto3.resource("dynamodb").Table(os.environ["X_POSTS_TABLE_NAME"])


def _parse_event_body(event) -> dict:
    if event.get("isBase64Encoded"):
        raise RuntimeError("Base64-encoded payloads are not supported in this MVP")
    return json.loads(event.get("body") or "{}")


def _verify_media(media_key: str, media_type: str) -> None:
    if not media_key.startswith("uploads/") or media_type not in ALLOWED_MEDIA_TYPES:
        raise ValueError("Unsupported media attachment")
    if boto3 is None:
        raise RuntimeError("S3 client unavailable")

    metadata = boto3.client("s3").head_object(Bucket=os.environ["X_MEDIA_BUCKET_NAME"], Key=media_key)
    if int(metadata.get("ContentLength", 0)) > MAX_MEDIA_BYTES:
        raise ValueError("Image exceeds the 5 MB upload limit")
    if str(metadata.get("ContentType", "")).lower().split(";", 1)[0] != media_type:
        raise ValueError("Uploaded image type does not match the selected file")


def lambda_handler(event, _context):
    try:
        require_automation_key(event)
        body = _parse_event_body(event)
        account_id = str(body.get("account_id", "")).strip()
        post_id = str(body.get("post_id", "")).strip()
        media_key = str(body.get("media_key", "")).strip()
        media_type = str(body.get("media_type", "")).lower().strip()
        if not account_id or not post_id:
            return response(400, {"provider": "x", "error": "Missing account_id or post_id"})

        _verify_media(media_key, media_type)
        table = _posts_table()
        if table is None:
            raise RuntimeError("DynamoDB unavailable")
        # Update in one step. Writing the whole item back could mark a post that was
        # published a moment ago as queued, and it would be published again.
        try:
            item = table.update_item(
                Key={"PK": f"ACCOUNT#{account_id}", "SK": f"POST#{post_id}"},
                UpdateExpression="SET media_key = :key, media_type = :type, media_attached_at = :now",
                ConditionExpression=Attr("status").eq("queued"),
                ExpressionAttributeValues={":key": media_key, ":type": media_type, ":now": utc_now()},
                ReturnValues="ALL_NEW",
            )["Attributes"]
        except table.meta.client.exceptions.ConditionalCheckFailedException:
            return response(409, {"provider": "x", "error": "Images can only be attached to queued posts"})

        return response(
            200,
            {
                "provider": "x",
                "account_id": account_id,
                "post_id": post_id,
                "status": "media_attached",
                "scheduled_for": item.get("scheduled_for", ""),
            },
        )
    except PermissionError as exc:
        return response(401, {"provider": "x", "status": "unauthorized", "error": str(exc)})
    except ValueError as exc:
        return response(400, {"provider": "x", "status": "invalid_media", "error": str(exc)})
    except Exception as exc:
        return response(502, {"provider": "x", "status": "queue_media_failed", "error": str(exc)})
