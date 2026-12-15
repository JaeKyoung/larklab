import pytest

from larklab.library import similarity
from larklab.library.similarity import find_similar_references


def test_scores_are_similarities_not_distances(
    repository, make_paper, one_hot, monkeypatch
):
    repository.add(make_paper("Ref A", embedding=one_hot(0)))
    repository.add(make_paper("Ref B", embedding=one_hot(1)))
    papers = [make_paper("Close to A"), make_paper("Close to B")]
    monkeypatch.setattr(similarity, "embed_papers", lambda p: [one_hot(0), one_hot(1)])

    first, second = find_similar_references(papers, repository)

    assert first[0] == ("Ref A", pytest.approx(1.0, abs=1e-6))  # identical → 1, not 0
    assert first[1] == ("Ref B", pytest.approx(0.0, abs=1e-6))
    assert second[0][0] == "Ref B"


def test_at_most_three_references_are_returned(
    repository, make_paper, one_hot, monkeypatch
):
    for axis in range(5):
        repository.add(make_paper(f"Ref {axis}", embedding=one_hot(axis)))
    monkeypatch.setattr(similarity, "embed_papers", lambda p: [one_hot(0)])

    [similar] = find_similar_references([make_paper("Query")], repository)

    assert len(similar) == 3


def test_an_empty_library_gives_empty_lists_aligned_with_the_papers(
    repository, make_paper, one_hot, monkeypatch
):
    monkeypatch.setattr(similarity, "embed_papers", lambda p: [one_hot(0), one_hot(1)])

    assert find_similar_references([make_paper("A"), make_paper("B")], repository) == [
        [],
        [],
    ]


def test_clustered_references_count_once_so_top_three_span_distinct_topics(
    repository, make_paper, one_hot, monkeypatch
):
    from larklab.library.repository import EMBED_DIM

    def near(axis: int, delta: float) -> list[float]:
        vec = [0.0] * EMBED_DIM
        vec[axis] = 1.0
        vec[10] = delta
        norm = (1.0 + delta * delta) ** 0.5
        return [x / norm for x in vec]

    # Three near-identical DINO papers + two distinct topics.
    repository.add(make_paper("DINO", embedding=near(0, 0.0)))
    repository.add(make_paper("DINOv2", embedding=near(0, 0.05)))
    repository.add(make_paper("DINOv3", embedding=near(0, 0.10)))
    repository.add(make_paper("LeJEPA", embedding=one_hot(1)))
    repository.add(make_paper("RFdiffusion", embedding=one_hot(2)))
    # Query matches DINOv3 identically (not the medoid DINOv2).
    monkeypatch.setattr(similarity, "embed_papers", lambda p: [near(0, 0.10)])

    [similar] = find_similar_references([make_paper("Vision SSL")], repository)

    # Top-1 is the exact closest actual member (exact title & exact cosine 1.0),
    # and Top-2/Top-3 come from the other two distinct clusters.
    assert similar[0] == ("DINOv3", pytest.approx(1.0, abs=1e-6))
    assert {title for title, _ in similar[1:]} == {"LeJEPA", "RFdiffusion"}
