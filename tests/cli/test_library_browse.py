"""db-search and db-list."""

from larklab.cli.library.browse import list_papers, search_paper
from larklab.library.repository import EMBED_DIM


def test_search_requires_a_query_or_journal(run):
    assert run(search_paper, []).exit_code != 0


def test_list_clusters_prints_grouped_papers_and_representative(
    run, repository, make_paper, one_hot
):
    near = [0.0] * EMBED_DIM
    near[0], near[1] = 0.995, 0.1
    norm = (0.995**2 + 0.1**2) ** 0.5
    near = [x / norm for x in near]

    repository.add(make_paper("DINO", embedding=one_hot(0)))
    repository.add(make_paper("DINOv2", embedding=near))
    repository.add(make_paper("RFdiffusion", embedding=one_hot(2)))

    result = run(list_papers, ["--clusters"])

    assert result.exit_code == 0
    assert "2 clusters, 3 papers" in result.output
    assert "[Cluster 1] (2 papers)" in result.output
    assert "* [1] DINO" in result.output
    assert "[2] DINOv2" in result.output
    assert "[Cluster 2] (1 paper)" in result.output
    assert "* [3] RFdiffusion" in result.output


def test_list_clusters_on_empty_library(run):
    result = run(list_papers, ["--clusters"])

    assert result.exit_code == 0
    assert "No search clusters found." in result.output
