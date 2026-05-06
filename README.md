# Sentrywatch

Small Django service for analyzing new Sentry issue groups with LLM and optionally sending Telegram notifications.

## What it does

- receives Sentry `issue` webhooks
- deduplicates webhook deliveries
- fetches canonical issue and event data from Sentry API
- analyzes only configured production environments
- sanitizes event payload before sending data to LLM
- stores analysis runs and public report tokens in Postgres
- sends Telegram notification in `live` mode
- suppresses notifications in `shadow` mode
- supports admin-triggered reanalysis and notification resend

## High-level flow

1. Sentry sends `issue` webhook to `POST /webhook/sentry/`.
2. App verifies `SENTRY_WEBHOOK_SECRET`, hashes payload, deduplicates, stores receipt.
3. Celery worker fetches issue detail and representative event from Sentry API.
4. Worker ignores non-prod issues.
5. Worker creates local `SentryIssue` if issue group is new.
6. Worker strips unsafe event fields and sends reduced payload to LLM.
7. Analysis result saved as `AnalysisRun`.
8. If delivery mode is `live`, worker sends Telegram message.
9. Completed analyses get public HTML report at `/reports/<uuid>/`.

## Stack

- Python 3.12
- Django
- Celery
- Postgres
- Redis
- Sentry REST API
- DeepSeek-compatible chat completions API
- Telegram Bot API

## Data model

Core models:

- `SentryIssue`: local source of truth for seen issue groups
- `AnalysisRun`: one AI analysis attempt/result
- `WebhookReceipt`: webhook dedupe and audit trail
- `PollerCursor`: cursor state for poll-based fallback
- `TelegramDelivery`: outbound Telegram delivery log
- `PromptTemplate`: active LLM prompt template
- `NotificationTemplate`: active Telegram message template

## Routes

- `POST /webhook/sentry/`: Sentry webhook ingest
- `GET /reports/<uuid:token>/`: public HTML report for completed analysis
- `GET /admin/`: Django admin

## Environment variables

Copy `.env.example` to `.env` and fill values.

Required for normal operation:

- `SECRET_KEY`
- `DATABASE_URL`
- `REDIS_URL`
- `APP_BASE_URL`
- `SENTRY_BASE_URL`
- `SENTRY_API_TOKEN`
- `SENTRY_ORG_SLUG`
- `SENTRY_WEBHOOK_SECRET`
- `LLM_API_KEY`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

Common optional settings:

- `DEBUG=True`
- `ALLOWED_HOSTS=*`
- `CSRF_TRUSTED_ORIGINS=`
- `SENTRY_PROD_ENVS=PROD,production`
- `SENTRY_BACKFILL_DAYS=7`
- `SENTRY_POLLER_INTERVAL_MIN=5`
- `SENTRY_DELIVERY_MODE=shadow`
- `LLM_MODEL=deepseek-chat`
- `LLM_BASE_URL=https://api.deepseek.com`

## Local setup

Using `uv`:

```bash
uv venv
uv sync --all-extras
cp .env.example .env
```

Apply migrations:

```bash
uv run python manage.py migrate
```

Create admin user:

```bash
uv run python manage.py createsuperuser
```

Run web app:

```bash
uv run python manage.py runserver
```

Run worker:

```bash
uv run celery -A config worker -l info
```

## Docker

Container image uses `Dockerfile` and runs:

- release: `python manage.py migrate`
- web: `gunicorn --bind 0.0.0.0:$PORT config.wsgi`
- worker: `celery -A config worker -l info`

See `Procfile` and `DOKKU_SCALE` for process layout.

## Sentry configuration

Configure Sentry webhook to call:

```text
https://your-app.example.com/webhook/sentry/
```

Expected behavior:

- only `issue` resource handled
- only `action=created` processed
- signature must match `SENTRY_WEBHOOK_SECRET`
- duplicate payloads return `200` without re-enqueue

Required Sentry API permissions depend on your deployment, but token must be able to read issues and events for target org.

## Delivery modes

`shadow` mode:

- analyze issues
- store results
- do not send Telegram

`live` mode:

- analyze issues
- send one Telegram notification for first unseen non-seeded prod issue

## Backfill and polling

Seed existing issues without notifying:

```bash
uv run python manage.py backfill_sentry_issues
```

Polling fallback exists as Celery task `poll_sentry_issues`, but no scheduler is configured in repo. Run it from external cron, Celery Beat, or platform scheduler if webhook delivery is not enough.

## Prompt and notification templates

Default prompt and notification templates are seeded by migrations.

You can manage active templates in Django admin:

- `PromptTemplate`
- `NotificationTemplate`

Utility command:

```bash
uv run python manage.py update_prompt_template --dry-run
uv run python manage.py update_prompt_template
```

## Admin operations

Admin supports:

- inspect Sentry issues, webhook receipts, analysis runs, deliveries
- reanalyze issue
- reanalyze and send notification
- send notification for latest completed run
- preview Telegram output
- open public report link

## Privacy and sanitization

LLM input is reduced before send. Current sanitization keeps:

- error type and value
- environment
- platform
- release
- up to 10 stack frames with filename, function, line, `in_app`
- allowlisted tags only

Notable exclusions:

- user email
- arbitrary tags
- raw request bodies
- full event payload

## Testing

Run test suite:

```bash
uv run pytest
```

Or with Django test runner:

```bash
python manage.py test --parallel
```

## Useful commands

```bash
make runserver
make celery
make test
```

## Project structure

```text
config/                       Django project settings and Celery app
core/                         Main app
core/services.py              Business logic and sanitization
core/tasks.py                 Celery orchestration
core/sentry_client.py         Sentry API client
core/ai_client.py             LLM client and JSON repair flow
core/telegram_client.py       Telegram Bot API client
core/management/commands/     Backfill and prompt maintenance commands
templates/                    Admin and public report templates
```

## Notes

- Service treats local DB as source of truth for whether issue group is new.
- Backfilled issues are marked `seeded=True` and never notify retroactively.
- Public reports are token-based and only available for completed analyses.
- Polling path currently hardcodes `environment="PROD"`; webhook processing uses `SENTRY_PROD_ENVS` for filtering after event fetch.
