# Security Policy

## Reporting a vulnerability

Please do not report vulnerabilities in public issues or pull requests. Report them privately through the repository's **Security** tab ("Report a vulnerability"), with only what is needed to reproduce the issue. Never include real tokens, keys or passwords; rotate any credential that has been exposed.

## How SilS protects data

- **GitHub tokens.** Signed-in users' tokens, and tokens pasted for a sync, are encrypted at rest with `TOKEN_ENCRYPTION_KEY`. A pasted token is cleared as soon as its sync finishes. Tokens are never sent to the browser or written to logs, and read-only access to public repositories is enough.
- **Sign-in.** The session cookie is HttpOnly, SameSite=Lax and Secure over HTTPS, and the database keeps only a SHA-256 hash of it. The OAuth `state` is checked against a short-lived cookie, and signing out deletes the session on the server. See the [sign-in decision record](docs/decisions/0001-github-sign-in.md).
- **Webhooks.** Every delivery's `X-Hub-Signature-256` is checked against the webhook secret in constant time, and bodies over 25 MiB are refused.
- **Access.** Only people who can push to a repository can extract or review its decisions. Without sign-in, those actions need `ADMIN_API_KEY`. Questions are rate-limited per visitor and per account.
- **Model input.** Discussion text is passed to the model as data, with an instruction to ignore commands inside it, and every quote is checked against the source.
- **Server.** Caddy is the only public entry point and serves HTTPS. The API, worker, database, Ollama, Prometheus and Grafana listen on `127.0.0.1` only. Backups are readable only by `postgres`.

## Before deploying

- [ ] Serve the site over HTTPS and set `PUBLIC_URL` and `APP_URL` to the HTTPS URL.
- [ ] Keep `.env` (owner-only) and the App's `.pem` key out of Git; `deploy/install.sh` generates the secrets it needs.
- [ ] Set the App's callback URL to `PUBLIC_URL/api/v1/auth/callback` and its webhook secret on both sides.
- [ ] Keep `ADMIN_API_KEY` private.
