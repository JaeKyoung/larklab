"""Recommendations Slack could not take, kept until a later run delivers them.

A failed post must not lose papers: `recommend` saves what was not delivered here,
sends it again together with the next run's recommendations, and the file shrinks
or disappears as soon as Slack accepts them.
"""

import json
import logging
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from larklab.models import Paper, Recommendation
from larklab.utils.files import read_json_or, write_text_atomically
from larklab.utils.text import normalize_title

logger = logging.getLogger(__name__)

_MAX_AGE_DAYS = 14  # a paper this old is no longer worth recommending

_TaggedEntry = tuple[str | None, Recommendation]


def load_outbox(path: Path, *, channel: str | None = None) -> list[Recommendation]:
    """Recommendations waiting for delivery; empty if there are none.

    When `channel` is set, only entries queued for that channel (plus legacy
    entries without a channel) are returned. A missing or unreadable file means
    "nothing waiting" — never an error.
    """
    return [
        rec
        for entry_channel, rec in _load_tagged(path)
        if channel is None or entry_channel in (channel, None)
    ]


def save_outbox(
    path: Path, recommendations: list[Recommendation], *, channel: str | None = None
) -> None:
    """Replace the waiting list for `channel` (or the whole file when None).

    Entries belonging to other channels stay untouched; the file is removed once
    nothing is waiting for any channel.
    """
    other_channels: list[_TaggedEntry] = []
    if channel is not None:
        other_channels = [
            entry for entry in _load_tagged(path) if entry[0] not in (channel, None)
        ]
    combined: list[_TaggedEntry] = [
        *other_channels,
        *((channel, rec) for rec in recommendations),
    ]
    if not combined:
        path.unlink(missing_ok=True)
        return
    write_text_atomically(
        path,
        json.dumps(
            [_to_dict(rec, entry_channel) for entry_channel, rec in combined],
            ensure_ascii=False,
            indent=2,
            default=datetime.isoformat,
        ),
    )


def merge_recommendations(
    waiting: list[Recommendation], new: list[Recommendation]
) -> list[Recommendation]:
    """Waiting plus new, one entry per paper (the newest score wins), best first."""
    by_paper = {
        (rec.paper.doi.lower() or normalize_title(rec.paper.title)): rec
        for rec in [*waiting, *new]
    }
    return sorted(by_paper.values(), key=lambda rec: rec.score, reverse=True)


def _load_tagged(path: Path) -> list[_TaggedEntry]:
    waiting = read_json_or(
        path,
        _parse_entries,
        default=[],
        what="outbox",
    )
    oldest = datetime.now(UTC) - timedelta(days=_MAX_AGE_DAYS)
    return [
        (entry_channel, rec)
        for entry_channel, rec in waiting
        if rec.paper.published_at is None or rec.paper.published_at >= oldest
    ]


def _parse_entries(items: list[dict]) -> list[_TaggedEntry]:
    """Every entry that can be read; a damaged one is skipped, not the whole file."""
    entries = []
    for item in items:
        try:
            entries.append(_from_dict(item))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            logger.warning("Skipping an unreadable outbox entry: %s", error)
    return entries


def _to_dict(recommendation: Recommendation, channel: str | None = None) -> dict:
    # asdict, so a field added to Paper later is saved without touching this file
    entry: dict = {
        "paper": asdict(recommendation.paper),
        "similar_papers": recommendation.similar_papers,
    }
    if channel is not None:
        entry["channel"] = channel
    return entry


def _from_dict(item: dict) -> _TaggedEntry:
    paper = item["paper"]
    published_at = paper.get("published_at")
    channel = item.get("channel")
    if channel is not None and not isinstance(channel, str):
        raise TypeError("channel must be a string")
    return (
        channel,
        Recommendation(
            paper=Paper(
                **{
                    **paper,
                    "published_at": datetime.fromisoformat(published_at)
                    if published_at
                    else None,
                }
            ),
            similar_papers=[(title, score) for title, score in item["similar_papers"]],
        ),
    )
