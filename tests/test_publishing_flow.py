"""End-to-end tests against a mocked AWS. The X API is replaced, so nothing is published."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambdas"))

import x_account_summary  # noqa: E402
import x_activity_list  # noqa: E402
import x_oauth_callback  # noqa: E402
import x_oauth_start  # noqa: E402
import x_publisher  # noqa: E402
import x_plan_list  # noqa: E402
import x_queue_list  # noqa: E402
import x_queue_media  # noqa: E402
import x_queue_scheduler  # noqa: E402

KEY = "test-automation-key"
TABLES = {
    "X_STATE_TABLE_NAME": "state",
    "X_CONNECTIONS_TABLE_NAME": "connections",
    "X_POSTS_TABLE_NAME": "posts",
    "X_PLANS_TABLE_NAME": "plans",
}


@pytest.fixture
def platform(monkeypatch):
    settings = {
        **TABLES,
        "AWS_DEFAULT_REGION": "eu-west-2",
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AUTOMATION_API_KEY_SECRET_ARN": "automation-key",
        "X_CLIENT_SECRET_SECRET_NAME": "client-secret",
        "X_CLIENT_ID": "client",
        "X_AUTHORIZE_URL": "https://x.example/authorize",
        "X_TOKEN_URL": "https://x.example/token",
        "OAUTH_CALLBACK_BASE_URL": "https://api.example",
        "SECRETS_PREFIX": "stack/social/x",
        "X_MEDIA_BUCKET_NAME": "media",
        "DAILY_SPEND_LIMIT_USD": "0.5",
        "PAUSED_ACCOUNTS": "none",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)

    with mock_aws():
        database = boto3.client("dynamodb")
        for table in TABLES.values():
            database.create_table(
                TableName=table,
                BillingMode="PAY_PER_REQUEST",
                AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
                KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            )
        secrets = boto3.client("secretsmanager")
        secrets.create_secret(Name="automation-key", SecretString=KEY)
        secrets.create_secret(Name="client-secret", SecretString="secret")
        x_oauth_callback._save_connected_account("account1", {"access_token": "token"})
        yield


@pytest.fixture
def x_api(monkeypatch):
    """Records posts sent to X. Set `x_api.error` to make X fail."""

    class FakeX:
        def __init__(self):
            self.sent = []
            self.error = None

        def publish(self, _token, text, *_media):
            if self.error:
                raise self.error
            self.sent.append(text)
            return {"data": {"id": str(len(self.sent))}}

    fake = FakeX()
    monkeypatch.setattr(x_publisher, "_publish_post", fake.publish)
    return fake


def request(body, key=KEY):
    return {"headers": {"x-automation-key": key}, "body": json.dumps(body)}


def queue(text, *, hours_late=1.0):
    due = datetime.now(timezone.utc) - timedelta(hours=hours_late)
    return x_publisher._queue_post(
        "account1", text, scheduled_for=due.isoformat(), publish_mode="scheduled", auto_approved=True
    )["post_id"]


def run_scheduler():
    result = x_queue_scheduler.lambda_handler({"account_id": "account1"}, None)
    assert result["statusCode"] == 200, result
    return [entry["status"] for entry in json.loads(result["body"])["processed"]]


def stored(post_id):
    return x_publisher._get_post_item("account1", post_id)


def end_cooldown(post_id):
    earlier = datetime.now(timezone.utc) - timedelta(hours=1)
    x_publisher._update_post_item("account1", post_id, {"last_attempt_at": earlier.isoformat()})


def test_connecting_an_account_needs_the_automation_key(platform):
    for event in ({"queryStringParameters": {"account_id": "account1"}}, request({"account_id": "account1"}, "wrong")):
        assert x_oauth_start.lambda_handler(event, None)["statusCode"] == 401
    assert boto3.resource("dynamodb").Table("state").scan()["Count"] == 0


def test_connecting_rejects_an_unknown_account(platform):
    assert x_oauth_start.lambda_handler(request({"account_id": "account9"}), None)["statusCode"] == 400


def test_sign_in_link_works_once_and_can_upload_images(platform, monkeypatch):
    monkeypatch.setattr(x_oauth_callback, "_exchange_code", lambda *_: {"access_token": "new"})
    url = json.loads(x_oauth_start.lambda_handler(request({"account_id": "account2"}), None)["body"])["authorize_url"]
    assert "media.write" in url
    state = url.split("state=")[1].split("&")[0]
    callback = {"queryStringParameters": {"state": state, "code": "code"}}

    assert x_oauth_callback.lambda_handler(callback, None)["statusCode"] == 200
    assert x_oauth_callback.lambda_handler(callback, None)["statusCode"] == 400


def test_expired_sign_in_link_is_refused(platform):
    boto3.resource("dynamodb").Table("state").put_item(
        Item={"PK": "STATE#old", "SK": "X", "account_id": "account1", "code_verifier": "v", "expires_at": 1}
    )
    callback = {"queryStringParameters": {"state": "old", "code": "code"}}
    assert x_oauth_callback.lambda_handler(callback, None)["statusCode"] == 400


def test_due_post_is_published_once(platform, x_api):
    post_id = queue("Which arc deserves a rewatch?")

    assert run_scheduler() == ["published"]
    assert run_scheduler() == []
    assert x_api.sent == ["Which arc deserves a rewatch?"]
    assert stored(post_id)["status"] == "published"


def test_late_posts_go_out_one_at_a_time_oldest_first(platform, x_api):
    queue("Second", hours_late=2)
    queue("First", hours_late=5)

    run_scheduler()
    assert x_api.sent == ["First"]
    run_scheduler()
    assert x_api.sent == ["First", "Second"]


def test_refused_post_is_retried_after_the_cooldown(platform, x_api):
    post_id = queue("Retry me")
    x_api.error = x_publisher.PublishError("rate limited", 429)
    assert run_scheduler() == ["failed"]
    x_api.error = None

    assert run_scheduler() == ["retry_blocked"]
    end_cooldown(post_id)
    assert run_scheduler() == ["published"]


def test_retries_stop_after_three_attempts(platform, x_api):
    post_id = queue("Never works")
    x_api.error = x_publisher.PublishError("no credits", 402)
    for _ in range(3):
        assert run_scheduler() == ["failed"]
        end_cooldown(post_id)

    assert run_scheduler() == []


@pytest.mark.parametrize("error", [TimeoutError("timed out"), x_publisher.PublishError("forbidden", 403)])
def test_unclear_or_permanent_failures_are_not_retried(platform, x_api, error):
    post_id = queue("Might already be live")
    x_api.error = error
    assert run_scheduler() == ["failed"]
    end_cooldown(post_id)
    x_api.error = None

    assert run_scheduler() == []
    assert x_api.sent == []


def test_old_and_future_posts_are_not_published(platform, x_api):
    queue("Last month's news", hours_late=24 * 30)
    queue("Tomorrow", hours_late=-20)
    assert run_scheduler() == []


def test_daily_limit_keeps_posts_in_the_queue(platform, x_api, monkeypatch):
    monkeypatch.setenv("DAILY_SPEND_LIMIT_USD", "0.03")
    posts = [queue(f"Question {number}") for number in range(3)]

    assert [run_scheduler() for _ in posts] == [["published"], ["published"], ["daily_limit_reached"]]
    waiting = [stored(post) for post in posts if stored(post)["status"] == "queued"]
    assert len(waiting) == 1
    assert waiting[0]["retry_count"] == 0


@pytest.mark.parametrize("text", ["Read https://example.com/news", "More at example.com"])
def test_links_count_at_the_higher_price(platform, x_api, monkeypatch, text):
    monkeypatch.setenv("DAILY_SPEND_LIMIT_USD", "0.19")
    queue(text)
    assert run_scheduler() == ["daily_limit_reached"]


def test_zero_limit_pauses_manual_publishing(platform, x_api, monkeypatch):
    monkeypatch.setenv("DAILY_SPEND_LIMIT_USD", "0")
    event = request({"account_id": "account1", "text": "Hello", "approved": True})
    assert x_publisher.lambda_handler(event, None)["statusCode"] == 429
    assert x_api.sent == []


def test_paused_account_publishes_nothing_on_schedule(platform, x_api, monkeypatch):
    monkeypatch.setenv("PAUSED_ACCOUNTS", "account1")
    post_id = queue("Waiting")
    assert run_scheduler() == []
    assert x_publisher.publish_queued_post("account1", post_id, True)["status"] == "published"


def test_two_runs_cannot_publish_the_same_post(platform):
    item = stored(queue("Only once"))
    assert x_publisher._claim_post(item) is True
    assert x_publisher._claim_post(item) is False


def test_expired_login_is_refreshed_and_the_post_sent(platform, monkeypatch):
    queue("After refresh")
    boto3.client("secretsmanager").put_secret_value(
        SecretId="stack/social/x/accounts/account1",
        SecretString=json.dumps({"access_token": "old", "refresh_token": "refresh"}),
    )
    monkeypatch.setattr(x_publisher, "_refresh_access_token", lambda *_: {"access_token": "fresh"})

    def publish(token, *_):
        if token == "old":
            raise x_publisher.PublishError("expired", 401)
        return {"data": {"id": "1"}}

    monkeypatch.setattr(x_publisher, "_publish_post", publish)
    assert run_scheduler() == ["published"]


def attach(post_id):
    boto3.client("s3").create_bucket(
        Bucket="media", CreateBucketConfiguration={"LocationConstraint": "eu-west-2"}
    )
    boto3.client("s3").put_object(Bucket="media", Key="uploads/a.png", Body=b"png", ContentType="image/png")
    body = {"account_id": "account1", "post_id": post_id, "media_key": "uploads/a.png", "media_type": "image/png"}
    return x_queue_media.lambda_handler(request(body), None)["statusCode"]


def test_image_can_be_attached_to_a_queued_post(platform):
    post_id = queue("With picture", hours_late=-1)
    assert attach(post_id) == 200
    assert stored(post_id)["media_key"] == "uploads/a.png"


def test_attaching_an_image_never_requeues_a_published_post(platform, x_api):
    post_id = queue("Already out")
    run_scheduler()
    assert attach(post_id) == 409
    assert stored(post_id)["status"] == "published"


@pytest.mark.parametrize("module", [x_account_summary, x_activity_list, x_plan_list, x_queue_list])
def test_dashboard_data_needs_the_automation_key(platform, module):
    event = {"queryStringParameters": {"account_id": "account1"}}
    assert module.lambda_handler(event, None)["statusCode"] == 401
    assert module.lambda_handler({**event, "headers": {"x-automation-key": KEY}}, None)["statusCode"] == 200


def test_summary_reports_connection_and_spending(platform, x_api):
    queue("Costs a little")
    run_scheduler()
    summary = json.loads(x_account_summary.lambda_handler(request({}), None)["body"])

    assert summary["spend"] == {"spent_usd": 0.015, "limit_usd": 0.5}
    assert [bool(account["connected_at"]) for account in summary["accounts"]] == [True, False]
