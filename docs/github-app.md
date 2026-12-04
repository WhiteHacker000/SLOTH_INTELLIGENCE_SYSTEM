# GitHub App

SilS runs as one GitHub App, **silsbot**, owned by the SilSapp organization. Maintainers install it on public repositories. It then:

- imports and syncs each repository it is installed on, with no size limit, using the App's own token;
- syncs again when issues, pull requests, reviews or comments change, with bursts of events sharing one sync;
- comments on pull requests with related past decisions, and edits the same comment on later pushes. Each decision says whether maintainers confirmed it, and rejected ones are never cited.

Private repositories are skipped. Uninstalling unlinks the repositories but keeps their imported decisions searchable.

## Setting up the App

In the App's settings (Organization settings → Developer settings → GitHub Apps → Edit):

1. **General:** set the callback URL to `PUBLIC_URL/api/v1/auth/callback`. Under Webhook, tick Active, set the URL to `PUBLIC_URL/api/v1/webhooks/github` (or a smee.io channel when testing locally), and set a secret made with `openssl rand -hex 32`.
2. **Private key:** generate one at the bottom of General and keep the `.pem` file outside the repository, readable only by the server's user.
3. **Permissions & events:** repository permissions Contents, Issues and Metadata read-only, Pull requests read and write. Subscribe to Issues, Issue comment, Pull request, Pull request review and Pull request review comment. Installation events are always sent.
4. **Advanced:** make the App public so other accounts can install it.

Then add to `.env`:

```
GITHUB_APP_ID=123456
GITHUB_APP_PRIVATE_KEY_PATH=/home/app/.sils/sils-app.pem
GITHUB_WEBHOOK_SECRET=...
```

Without the ID and key the server does not act as the App. Without the secret the webhook endpoint returns `503`.

## Testing locally

GitHub cannot reach `localhost`, so forward webhooks through a [smee.io](https://smee.io) channel:

```bash
npx smee-client --url https://smee.io/<channel> --target http://localhost:8000/api/v1/webhooks/github
```

With the backend running, open the App's Advanced tab and redeliver the `ping` event; it should return `{"status": "pong"}`. Install the App on a small public repository you own to try imports, then open an issue or pull request to see the update sync.

## Deliveries

Each delivery's signature is checked against the secret, and its ID is recorded so a redelivery is skipped. If GitHub cannot be reached while handling one, the endpoint returns `503` and does not record it, so redelivering it from the Advanced tab runs it again.
Webhook request bodies are limited to 25 MiB; larger payloads receive `413`.

The worker does this by itself every hour: it asks GitHub for the App's latest 100 deliveries and redelivers, once each, those from the last two hours that failed with a timeout or a 5xx. Deliveries refused with a 4xx, such as a bad signature, are not retried because they would fail again. The same hourly run deletes expired sign-in sessions, and delivery IDs and finished jobs older than 30 days.

## Reviewing decisions

Gemma can misread a thread, so people who can push to a repository can check what it extracted. Sign in to the web app, select the repository and use the buttons under each decision:

- **Confirm** marks it as right.
- **Reject** marks it as wrong. Rejected decisions are left out of the list (the Rejected filter shows them) and silsbot never cites them.
- **Edit** corrects the title, decision or reasons. Saving also confirms it.

Reviewed decisions are kept if a thread is extracted again.

## Repository settings

Maintainers can add `.github/sils.yml` to their repository:

```yaml
# Comment on pull requests with related decisions (default: true).
comments: true
# Cite only decisions a maintainer confirmed (default: false, which also cites
# unreviewed ones, marked "Not reviewed yet").
only_confirmed: false
# Changed files to leave out when matching. Shell-style patterns, where * also
# matches across folders.
ignore_paths:
  - "docs/*"
  - "*.lock"
```

It is read on every pull request event, so changes apply to the next one. A missing or invalid file means the defaults.
