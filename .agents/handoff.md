# Handoff — 2026-12-15

## Current state

`main` at `7fbcf93` (PR #19 and #20 merged); branch `feat/search-clusters` pushed from
worktree `.claude/worktrees/search-clusters` for PR review on GitHub web. The checkout
the cron runs (`/Users/jk_cssb/larklab`) stays cleanly on `main`. 359 offline tests
pass; `ruff check` and `ruff format --check` are clean.

## State of the system

- cron (`crontab -l`), logs to `/tmp/larklab.log` (cleared on reboot; kept on purpose):
  - 08:00 `digest --days-back 999 --max-results 200 --batches 5 --cleanup --output-json data/last_digest.json`
  - 11:00 `recommend arxiv biorxiv -n 999`
  - 12:00 `recommend pubmed -t 0.6 -n 999`
- Reference library (`data/larklab.db`, gitignored): **43 papers**, all OK (`db-check`).
  Once `feat/search-clusters` is merged and pulled, opening the DB automatically
  populates `clusters` (28 topic clusters) and `cluster_members` (43 mappings).
- `data/crawl_progress.json`: `arxiv` `2026-12-12T04:05:15+00:00` (725 seen),
  `biorxiv` `2026-12-14T00:00:00+00:00`, `pubmed` `2026-12-13T00:00:00+00:00`.
- `data/recommend.lock` is gitignored (`data/*.lock`).

## What was done (2026-12-15)

- **PR #19 (`fix/harden-crawlers-and-delivery`, merged)**: hardened bioRxiv (US-Eastern
  days, `(v2+)` display, null/empty-field guards, `read_until`), arXiv (429 retry
  counter reset, `published` guard, case-insensitive `is_arxiv_doi`), PubMed (crawl-only
  network retries, `esearch` pacing, optional `NCBI_API_KEY`, `ElementTree` XML parsing,
  unquoted journal sanitization), Slack cards (truncation, permanent payload error
  handling in outbox and digest), channel-scoped `outbox.json`, embedder retries and
  single-item fallback, and moved agent config to `AGENTS.md` + `.agents/` with
  `.claude/` symlinks.
- **PR #20 (`chore/community-health-files`, merged)**: added MIT `LICENSE`,
  `CODE_OF_CONDUCT.md`, `CONTRIBUTING.md`, `SECURITY.md`, `.github/ISSUE_TEMPLATE/`,
  and `license = "MIT"` in `pyproject.toml`.
- **`feat/search-clusters` (pushed, PR pending)**:
  - Added `library/clustering.py` (complete-linkage clustering at cosine >= 0.75 with
    medoid representative).
  - Added `clusters` (`id`, `representative_id`) and `cluster_members` (`cluster_id`,
    `paper_id`) tables in `PaperRepository`, rebuilt atomically inside every embedding
    write transaction and reconciled on open whenever `papers_vec` and `cluster_members`
    differ.
  - Updated `find_similar_references` to query `papers_vec` (capped at sqlite-vec's
    `k <= 4096` limit) and keep at most one paper per cluster, preserving exact paper
    cosine similarity scores (`-t 0.5`/`-t 0.6`) and plain paper titles while keeping
    Top-3 diverse across topics.
  - Added `db-list --clusters` and `print_paper_clusters` to inspect the clusters and
    their `papers` mappings.

## Next steps

1. **Merge PR for `feat/search-clusters`** on GitHub web, then `git pull` on `main`
   and remove `.claude/worktrees/search-clusters`.
2. **Optional DB update**: `[15]` (`10.1101/2025.03.23.644666`, bioRxiv) is now
   published in *Nature* (`10.1038/s41586-026-10656-8`, *De novo design of miniproteins
   targeting GPCRs*). Run `pixi run db-add 10.1038/s41586-026-10656-8` and choose
   `update` if you want to switch it to the journal record.
3. **Optional `NCBI_API_KEY`**: add to `.env` to speed up PubMed crawling (~3x).

## Skipped on purpose (the user will do these later)

- Embedding cache or `--limit`: a run that fails while embedding, and a `--no-slack`
  preview before the real run, embed everything again (1-2 h for whole PubMed).
- Digest: a digest with one transiently failed card is posted again as a whole next run
  (no per-card retry).
- PubMed days above the 10000-result search limit are read in part (rest skipped with a
  warning); stopping there would block the crawl for good.
- Check all journal names in **one** esearch (`warninglist.quotedphrasesnotfound`):
  saves ~10-20 s a run.
- Stream `embed_papers` (generator): 6000-10000 vectors are ~200-330 MB in memory.
- One request pause inside `_get` instead of four call sites (adds 0.4 s to every
  `db-add` lookup).
- Threaded abstract enrichment in `digest` (2-3x), within NCBI's 3 req/s.
- The try/except around `fetch_paper_metadata` in `backup.py` / `health.py` is
  redundant because the lookup isolates each source.
- Gmail trash batching was tested with fakes only (reads were also checked against the
  real API).
- arXiv papers held longer than the 2-day overlap are still missed.
- Renaming `-t/--threshold` to something clearer (`--min-similarity`) would need an
  alias so the cron lines keep working.

## Working notes

- The user opens PRs on GitHub web (`gh` is not installed): give title and body as code
  blocks. Commits follow `.github/git_commit_template.md`; use `git commit -F file`.
  Do not add `Co-Authored-By` lines.
- A worktree's fresh pixi env has no `.pyc` for PyPI packages, so timings there look
  ~0.2 s slower than in the main env: compare in the same env.

## Open questions

- Threshold and journal choice for PubMed (`-t 0.6` vs `-c`).
- Abstract coverage: ~33% of Scholar digest papers still end up as snippets because
  some sites block the page fetch.
- launchd plists are documented (`docs/scheduling.md`) but not set up; only cron is.
