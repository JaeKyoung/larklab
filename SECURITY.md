# Security Policy

## Supported Versions

Security fixes are applied to the latest commit on the `main` branch.

## Reporting a Vulnerability

Please do **not** report security vulnerabilities through public GitHub issues.

Instead, report them privately using one of the following methods:

- **GitHub Security Advisories**: Use the "Report a vulnerability" button in the repository's **Security** tab.
- **Email**: Send details to `dreamfosh35@gmail.com`.

Please include a clear description of the issue, steps to reproduce it, and any potential impact.

## Handling Local Credentials

LarkLab runs locally and uses user-supplied credentials:

- Gmail OAuth files under `credentials/` (read + trash scopes only; `send` scope is intentionally excluded)
- Tokens and optional API keys in `.env` (`SLACK_BOT_TOKEN`, `NCBI_API_KEY`)

When filing public issues or pull requests, always redact tokens, OAuth JSON files, and personal email content.
