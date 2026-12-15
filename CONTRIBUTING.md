# Contributing to LarkLab

Thanks for your interest in contributing to LarkLab!

## Development Setup

LarkLab uses [pixi](https://pixi.sh) with `pyproject.toml` for dependency and task management.

```bash
pixi install
pixi run pre-commit install
```

## Running Tests and Linters

All unit tests run completely offline (no network, Ollama, Gmail, or Slack calls):

```bash
pixi run test
pixi run lint
pixi run format
```

## Project Guidelines

- Write all code, comments, commit messages, and documentation in English.
- Keep dependencies downward-only (`cli → pipelines → sources / processing / library → models`; `outputs → models`; `utils` has no internal imports). See [docs/architecture.md](docs/architecture.md) for details.
- Mirror `src/larklab/` structure under `tests/` using fakes and temporary SQLite databases. Scripts that talk to live Gmail or Slack belong in `scripts/manual/`, never in `tests/`.
- Never post to live Slack during tests or development runs (use fakes or `--no-slack`).
- Never commit `credentials/`, `.env`, or local database/state files (`data/*.db`, `data/*.json`).
- Update `docs/` and `README.md` when behavior or CLI options change.

## Commits and Pull Requests

1. Create a focused branch from `main` (if you run daily cron jobs from the main checkout, develop in a separate `git worktree`).
2. Follow `.github/git_commit_template.md`:
   - `<Type>: <Subject>` (imperative mood, capitalized, no trailing period, max 50 chars)
   - Wrap body lines at 72 chars explaining what and why
3. Ensure `pixi run test` and `pixi run lint` pass before opening a PR.
4. Fill out the sections in `.github/pull_request_template.md` when opening your PR on GitHub.

## Code of Conduct

Participation in this project is governed by the [Code of Conduct](CODE_OF_CONDUCT.md).
