"""Group reference-paper vectors into tight topic clusters.

Papers that are all mutually close (complete-linkage cosine similarity >= threshold)
share a cluster in `clusters` / `cluster_members`, so Top-3 scoring picks at most
one paper per lineage instead of repeating near-identical references.
"""

import math
from dataclasses import dataclass

# Every pair inside a cluster must meet this similarity (complete linkage),
# preventing chaining across distinct sub-topics while keeping lineages like
# DINO/DINOv2/DINOv3 or ProteinMPNN/LigandMPNN together.
CLUSTER_SIMILARITY_THRESHOLD = 0.75


@dataclass(frozen=True)
class PaperCluster:
    """One topic cluster built from one or more reference papers."""

    representative_id: int  # medoid: member most central to the cluster
    member_ids: tuple[int, ...]  # sorted paper IDs in this cluster


def build_clusters(
    vectors: dict[int, list[float]],
    *,
    threshold: float = CLUSTER_SIMILARITY_THRESHOLD,
) -> list[PaperCluster]:
    """Cluster `vectors` (paper_id -> vector) via complete-linkage clustering.

    Returns clusters ordered largest-first (ties broken by representative ID).
    """
    if not vectors:
        return []

    paper_ids = sorted(vectors)
    normalized = {pid: _normalize(vectors[pid]) for pid in paper_ids}
    similarities = _pairwise_similarities(paper_ids, normalized)

    groups: list[list[int]] = [[pid] for pid in paper_ids]
    while len(groups) > 1:
        best_score = -1.0
        best_pair: tuple[int, int] | None = None
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                score = min(similarities[(a, b)] for a in groups[i] for b in groups[j])
                if score > best_score:
                    best_score = score
                    best_pair = (i, j)
        if best_pair is None or best_score < threshold:
            break
        i, j = best_pair
        groups[i] = sorted(groups[i] + groups[j])
        del groups[j]

    clusters = [
        PaperCluster(
            representative_id=_medoid(members, similarities),
            member_ids=tuple(members),
        )
        for members in groups
    ]
    return sorted(clusters, key=lambda c: (-len(c.member_ids), c.representative_id))


def _pairwise_similarities(
    paper_ids: list[int], normalized: dict[int, list[float]]
) -> dict[tuple[int, int], float]:
    scores: dict[tuple[int, int], float] = {}
    for i, a in enumerate(paper_ids):
        scores[(a, a)] = 1.0
        vec_a = normalized[a]
        for b in paper_ids[i + 1 :]:
            score = sum(x * y for x, y in zip(vec_a, normalized[b], strict=True))
            scores[(a, b)] = score
            scores[(b, a)] = score
    return scores


def _medoid(members: list[int], similarities: dict[tuple[int, int], float]) -> int:
    """Member with the highest total similarity to its cluster (lowest ID wins ties)."""
    return max(
        members,
        key=lambda pid: (sum(similarities[(pid, other)] for other in members), -pid),
    )


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm > 0 else list(vector)
