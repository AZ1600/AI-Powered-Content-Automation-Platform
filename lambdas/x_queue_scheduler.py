"""Publishes due queued posts on a schedule."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from common import ACCOUNT_IDS, is_paused, response
from x_publisher import MAX_RETRY_COUNT, _list_account_posts, _parse_iso8601, publish_queued_post

# An older post is out of date, so it waits for a person instead of going out late.
MAX_POST_AGE = timedelta(hours=24)


def _is_scheduler_approved(item: dict) -> bool:
    return item.get("auto_approved") is True and item.get("publish_mode") == "scheduled"


def _is_waiting(item: dict) -> bool:
    if item.get("status") == "queued":
        return True
    return (
        item.get("status") == "failed"
        and item.get("retryable") is True
        and int(item.get("retry_count", 0)) < MAX_RETRY_COUNT
    )


def _is_due(item: dict) -> bool:
    if not _is_waiting(item):
        return False
    if not _is_scheduler_approved(item):
        return False
    scheduled_for = _parse_iso8601(str(item.get("scheduled_for", "")))
    if not scheduled_for:
        return False
    return timedelta(0) <= datetime.now(timezone.utc) - scheduled_for <= MAX_POST_AGE


def lambda_handler(event, _context):
    try:
        account_id = str(event.get("account_id", "")).strip()
        account_ids = [account_id] if account_id in ACCOUNT_IDS else list(ACCOUNT_IDS)
        processed = []
        skipped = []
        for scheduled_account_id in account_ids:
            if is_paused(scheduled_account_id):
                continue
            posts = sorted(_list_account_posts(scheduled_account_id), key=lambda post: str(post.get("scheduled_for", "")))
            slot_used = False
            for item in posts:
                if not _is_waiting(item):
                    continue
                if not _is_scheduler_approved(item):
                    skipped.append(
                        {
                            "account_id": scheduled_account_id,
                            "post_id": item.get("post_id", ""),
                            "status": "manual_or_unapproved",
                        }
                    )
                    continue
                if slot_used or not _is_due(item):
                    continue
                result = publish_queued_post(scheduled_account_id, str(item.get("post_id", "")), approved=True)
                # One post per run, so that late posts do not all go out together.
                slot_used = result.get("status") in {"published", "daily_limit_reached"}
                processed.append(
                    {
                        "account_id": scheduled_account_id,
                        "post_id": item.get("post_id", ""),
                        "status": result.get("status", "unknown"),
                    }
                )

        return response(
            200,
            {
                "provider": "x",
                "status": "scheduler_ran",
                "processed": processed,
                "skipped_manual_or_unapproved": skipped,
            },
        )
    except Exception as exc:
        return response(502, {"provider": "x", "status": "scheduler_failed", "error": str(exc)})
