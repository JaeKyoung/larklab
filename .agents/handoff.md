# Handoff — 2026-12-15

## Current state

`main` at `fffe1d3` (PR #19 merged, `fix/harden-crawlers-and-delivery` deleted). No
open branches, nothing uncommitted except this file. The checkout the cron runs
(`/Users/jk_cssb/larklab`) stays on `main`; the old `.claude/worktrees/pubmed`
worktree was removed. 349 offline tests pass; `ruff check` and `ruff format --check`
are clean.

## State of the system

- cron (`crontab -l`), logs to `/tmp/larklab.log` (cleared on reboot; kept on purpose):
  - 08:00 `digest --days-back 999 --max-results 200 --batches 5 --cleanup --output-json data/last_digest.json`
  - 11:00 `recommend arxiv biorxiv -n 999`
  - 12:00 `recommend pubmed -t 0.6 -n 999`
- Reference library (`data/larklab.db`, gitignored): **43 papers**, all OK (`db-check`).
  Added AlphaProtein Novo (`10.64898/2026.10.01.756017`) and De novo design of cysteine
  proteases (`10.1038/s41586-026-11143-w`); exported to `data/papers.md`.
- `data/crawl_progress.json`: `arxiv` `2026-12-12T04:05:15+00:00` (725 seen),
  `biorxiv` `2026-12-14T00:00:00+00:00`, `pubmed` `2026-12-13T00:00:00+00:00`.
- `data/recommend.lock` is now gitignored (`data/*.lock`).
- `digest` trashes mail only with `--cleanup`; mail that parsed to no papers is never
  trashed; a digest whose failed cards all failed permanently (e.g. `msg_too_long`) now
  counts as delivered so it does not repeat forever.

## What was done (2026-12-15)

- **Crawler hardening (`fix/harden-crawlers-and-delivery`)**:
  - **bioRxiv**: US-Eastern finished-day window (`America/New_York`), keep revisions and
    display `(v2+)` via `Paper.version` / `Paper.display_title`, skip and log entries
    with missing or null fields, return `read_until` on complete crawls.
  - **arXiv**: isolate per-category crawl state so HTTP 429 retries reset `read` counts
    instead of falsely capping; guard missing `published` timestamps; make
    `is_arxiv_doi` case-insensitive.
  - **PubMed**: retry network errors during crawls only (`retry_network=True`, keeping
    per-paper `digest` lookups fast), pace requests after `esearch`, optional
    `NCBI_API_KEY` from `.env` (redacted in logs), `ElementTree` XML parsing failing the
    day on invalid/empty efetch replies, sanitize query syntax and Boolean operators in
    unquoted journal fallbacks.
- **Slack & outbox**:
  - Truncate long author lists (>10 / 500 chars) and abstracts (>2,800 chars) in cards.
  - Track `permanent_failed_indexes` so `msg_too_long` etc. neither loop in
    `outbox.json` for 14 days nor block `digest --cleanup` forever.
  - Channel-scoped `outbox.json` (`run_recommendations(..., channel=...)` required) and
    title fallback in `merge_recommendations`.
- **Embedder**: retry `embed_text`, cap input at 16,000 chars, and fall back via
  `_embed_one` (with 2,000-char prefix retry) for single-text and rejected batches.
- **Agent config & docs**: moved `CLAUDE.md` → `AGENTS.md` (`@AGENTS.md` import in
  `CLAUDE.md`), moved shared skills/memory/handoff to `.agents/` with `.claude/`
  relative symlinks, added `name` fields to `pack`/`unpack` skills, updated
  `setup-guide.md`, `commands.md`, and `architecture.md`, and ignored `data/*.lock` and
  `.claude/worktrees/`.

## Next steps

1. **Separate the reference DB from the search representation (beyond display dedup)**:
   - Measured on current 43-paper DB + `data/last_digest.json` (76 papers):
     - 28/43 reference papers have a nearest neighbor at cosine >= 0.75 (18/43 >= 0.80),
       forming tight clusters (12-paper protein design cluster, 3-paper DINO/DINOv2/DINOv3
       cluster, 2-paper JEPA cluster, 2-paper AlphaFold/RoseTTAFold cluster).
     - Returned Top-3 references have 0.647 average pairwise similarity; 9.2% of digest
       papers get a near-duplicate ref pair (>= 0.78), e.g. DINOv3 + DINOv2 + DINO
       (avg 0.796). Broad "hub" papers (e.g. AnewOmni 22/76, core eukaryotic complexes
       17/76, human pathogens PPI 15/76) dominate Top-3 appearances.
   - Core tension: `papers` is a growing personal reading archive, while using 1 raw
     abstract vector per paper directly as the search representation causes cluster
     duplication, recall inflation as DB grows, and broad-abstract hubness.
   - Chosen direction to design & implement (in a new worktree):
     - **Option B — Two-level index + hubness calibration**: keep exact paper vectors
       (`papers_vec`) for precision (optionally mean-centered / CSLS to suppress broad
       hubs), auto-cluster papers into topics on `db-rebuild`, and aggregate/report at
       most one representative per cluster so Top-3 spans distinct research angles
       without centroid blurring.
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
