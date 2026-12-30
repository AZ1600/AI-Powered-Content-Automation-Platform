# One Piece X Content Automation Platform

A low-cost serverless control center for two One Piece X accounts:

- `account1`: manga-first reactions, theories, and clearly labelled spoilers.
- `account2`: anime-safe episode, trailer, movie, and adaptation discussion.

The platform stores plans, queues approved posts at Europe/London posting times, publishes through X OAuth, and exposes a browser dashboard for review and manual control.

## What It Does

- OAuth 2.0 PKCE connection flow for two X accounts.
- Private token storage in AWS Secrets Manager.
- Daily plan storage, review, and queueing.
- Ten timezone-aware AWS Scheduler posting windows per day.
- Live dashboard for account health, plans, queue, publishing activity, and manual drafts.
- Protected write endpoints using an automation API key.
- **World Radar**: sourced official news and clearly labelled fan-conversation signals stored with each plan.
- Secure image attachments: JPEG, PNG, and WebP up to 5 MB, stored privately in S3 and attached to X at publish time.

## Architecture

```text
Codex daily automation
  -> sourced plan JSON + World Radar
  -> bridge client
  -> API Gateway + Lambda
  -> DynamoDB plans / queue / activity
  -> AWS Scheduler
  -> X API publishing

Dashboard browser
  -> API Gateway
  -> private S3 image upload URL
  -> queued X post with media attachment
```

The stack uses API Gateway HTTP API, Lambda, DynamoDB on-demand, EventBridge Scheduler, Secrets Manager, and a private S3 media bucket. It does not require a server, database instance, NAT Gateway, or provisioned concurrency.

## Repository Layout

```text
├── automation/
│   ├── one_piece_x_platform_client.py
│   └── one-piece-x-growth.automation.toml.example
├── lambdas/
│   ├── dashboard.html
│   ├── x_dashboard.py
│   ├── x_media_presign.py
│   ├── x_publisher.py
│   └── ...
├── templates/template.yaml
├── tests/test_x_platform.py
└── samconfig.toml
```

## Deploy To A New AWS Account

Prerequisites:

- AWS CLI profile with deployment permissions.
- AWS SAM CLI.
- An approved X developer app with OAuth 2.0 enabled.

Initial deployment:

```bash
sam build -t templates/template.yaml
sam deploy --guided --profile YOUR_AWS_PROFILE --region eu-west-2
```

After the first deploy:

1. Copy the `XApiBaseUrl` CloudFormation output.
2. In the X developer portal, register `<XApiBaseUrl>/oauth/x/callback` as the callback URL.
3. Store the X OAuth client secret in `<stack-name>/social/x/client-secret` in Secrets Manager.
4. Deploy again with `OAuthCallbackBaseUrl` set to `XApiBaseUrl`.
5. Open the dashboard, enter the automation API key and select **Connect X** on each account. Sign in to the matching X account first.

Never commit AWS credentials, X tokens, client secrets, or the automation API key.

## Dashboard

Open:

```text
https://YOUR_API_ID.execute-api.YOUR_REGION.amazonaws.com/dashboard
```

Enter the automation API key to open it. The key is held in the tab's memory only, and every data request needs it.

- **Today** lays out the posting times and shows what was published, what is next, what failed and what is empty. It also shows today's spending against the limit.
- **Write** saves a draft and shows its cost before you publish.
- **Drafts** holds posts that wait for you, including any that missed their time by more than 24 hours.
- **Plans** lists saved plans with their sources, and approves them.
- **History** shows published, failed and removed posts, with a reason for each failure.

## Daily Growth Automation

The automation writes a dated Markdown plan and a JSON plan, then calls the bridge:

```bash
export ONE_PIECE_X_PLATFORM_BASE_URL="https://YOUR_API_ID.execute-api.eu-west-2.amazonaws.com"
export ONE_PIECE_X_PLATFORM_API_KEY="$(aws secretsmanager get-secret-value \
  --secret-id YOUR_STACK/automation/api-key \
  --profile YOUR_AWS_PROFILE \
  --region eu-west-2 \
  --query SecretString --output text)"

python3 automation/one_piece_x_platform_client.py --plan-file /absolute/path/to/daily-plan.json
```

### Local Daily Bridge

Codex can write the research plan, but a scheduled Codex environment may not have
network access to your local AWS profile. Install the included launchd runner on
your Mac so it queues the fresh plan at 06:45. Replace the placeholder values in
the copied file before loading it:

```bash
cp automation/com.onepiece.x-bridge.plist.example ~/Library/LaunchAgents/com.onepiece.x-bridge.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.onepiece.x-bridge.plist
```

The runner retrieves the API key from Secrets Manager at runtime and never writes
it to the plan file or log. If the research plan is late, it retries every three
minutes for up to 45 minutes, then shows a Mac notification instead of silently
missing the day's posts.

The plan JSON may include a top-level `world_radar` list. Each item requires:

```json
{
  "title": "Official announcement title",
  "category": "official_news",
  "why_now": "Why this matters for today's conversation",
  "source_url": "https://official-source.example",
  "account_relevance": "account2"
}
```

Use direct official sources where possible. Fan trends must be labelled as fan signals, not news. The automation should recommend a small number of thoughtful engagement opportunities but must not auto-reply or mass-engage.

## Images

In **Write**, choose an original or licensed JPEG, PNG, or WebP image up to 5 MB. The browser uploads it directly through a five-minute signed URL to the private S3 bucket. At publish time, Lambda uploads the image to X and attaches the returned media ID to the post.

For a scheduled post, open **Today** and select **Add picture** on its panel before the scheduled time. The post keeps its text and time.

Do not automatically download or repost anime episodes, film footage, trailers, or artwork without rights to use them.

## Key Endpoints

| Endpoint | Purpose |
| --- | --- |
| `GET /dashboard` | Grand Line Control dashboard |
| `GET /x/summary` | Account totals |
| `GET /x/plans?account_id=account1` | Saved plans and World Radar |
| `GET /x/queue?account_id=account1` | Queued posts |
| `GET /x/activity?account_id=account1` | Published, failed, and removed posts |
| `POST /x/plan` | Save a plan |
| `POST /x/plan/queue` | Queue a plan |
| `POST /x/post` | Queue or publish a manual post |
| `POST /x/media/presign` | Create a private image upload URL |
| `POST /x/queue/media` | Attach or replace an image on a queued post |
| `POST /x/queue/publish` | Publish an approved queued post |
| `POST /x/queue/remove` | Remove a queued post |
| `POST /oauth/x/start` | Get the X sign-in address for an account |

Every endpoint except `GET /dashboard`, the X sign-in callback and `POST /x/plan/generate` (which only returns fixed sample prompts) requires an `X-Automation-Key` request header.

### Explicit publishing approval

`POST /x/post` accepts optional `queue_only` and `approved` flags, and
`POST /x/queue/publish` accepts an optional `approved` flag. If supplied,
these must be **JSON booleans** (`true` or `false`), not strings or numbers.
Missing approval is treated as `false`; attempting to publish without explicit
`approved: true` is rejected. Invalid flag types return HTTP 400 without
calling the publishing operation. The scheduler only treats stored
`auto_approved` as approved when its value is the Boolean `true` and the
publish mode is `scheduled`.

This is input validation, not a replacement for the required automation API key
or for careful review of scheduled content. No live X publishing is performed
by the regression tests.

### Retries and stale posts

- The scheduler retries an approved post up to three times when X clearly refused it: no credits, a rate limit, an expired login or an unavailable service.
- After a timeout or an unclear error the post may exist on X, so it is marked failed for a person to check.
- Late posts go out one per posting time, oldest first. A post more than 24 hours late is not published automatically.
- Two runs cannot publish the same post at once.

### Posting times and paused accounts

| Account | Times (Europe/London) |
| --- | --- |
| `account1`, manga | 08:30, 11:30, 14:30, 17:30, 20:30 |
| `account2`, anime | 12:30, 18:30, 21:30 |

`PausedAccounts` stops scheduled publishing for an account and is set to `account1` by default. To start it again:

```bash
sam deploy --parameter-overrides PausedAccounts=none
```

To change the times, edit `ACCOUNT_SLOTS` in `lambdas/common.py` and the matching schedules in `templates/template.yaml`. A test checks that they agree.

## Cost Controls

- `DailySpendLimitUsd` caps what the platform spends on X posts each UTC day, across both accounts. The default is $0.50. Set it to 0 to pause all publishing.
- X charged $0.015 for a post and $0.20 for a post with a link in December 2026. The app uses these prices, so update them in `lambdas/x_publisher.py` if X changes them. Image uploads are not counted.
- DynamoDB uses on-demand billing and TTL: plans expire after 90 days; post history expires after 180 days.
- Uploaded media expires after 30 days.
- The scheduler runs only at the daily posting times.
- Lambda uses 256 MB memory and a 30-second timeout.
- Avoid provisioned concurrency, NAT Gateway, RDS, and always-on compute for this workload.

## Verify

```bash
sam validate --template-file templates/template.yaml
sam build -t templates/template.yaml
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q
```

The tests use a mocked AWS and a mocked X API. They never publish.
