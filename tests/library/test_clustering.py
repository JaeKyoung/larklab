import math

from larklab.library.clustering import build_clusters


def _unit(x: float, y: float, z: float = 0.0) -> list[float]:
    norm = math.sqrt(x * x + y * y + z * z)
    return [x / norm, y / norm, z / norm]


def test_empty_vectors_produce_no_clusters():
    assert build_clusters({}) == []


def test_orthogonal_vectors_stay_singletons_ordered_by_id():
    clusters = build_clusters(
        {
            3: _unit(0, 0, 1),
            1: _unit(1, 0, 0),
            2: _unit(0, 1, 0),
        }
    )

    assert [(c.representative_id, c.member_ids) for c in clusters] == [
        (1, (1,)),
        (2, (2,)),
        (3, (3,)),
    ]


def test_close_vectors_merge_with_medoid_representative():
    # 2 sits right between 1 and 3, so it is the medoid of the three-paper cluster.
    v1 = _unit(1.0, 0.0)
    v2 = _unit(0.98, 0.20)
    v3 = _unit(0.92, 0.39)
    far = _unit(0.0, 1.0)

    clusters = build_clusters({1: v1, 2: v2, 3: v3, 4: far}, threshold=0.75)

    assert len(clusters) == 2
    big, single = clusters  # largest cluster first
    assert big.member_ids == (1, 2, 3)
    assert big.representative_id == 2
    assert single.member_ids == (4,)
    assert single.representative_id == 4


def test_complete_linkage_prevents_chaining():
    # A=(1, 0), B=(cos 35°, sin 35°), C=(cos 70°, sin 70°):
    # cos(A, B) ≈ 0.819 >= 0.75, cos(B, C) ≈ 0.819 >= 0.75,
    # but cos(A, C) ≈ 0.342 < 0.75, so complete linkage must NOT merge all three.
    a = _unit(1.0, 0.0)
    b = _unit(math.cos(math.radians(35)), math.sin(math.radians(35)))
    c = _unit(math.cos(math.radians(70)), math.sin(math.radians(70)))

    clusters = build_clusters({1: a, 2: b, 3: c}, threshold=0.75)

    assert len(clusters) == 2
    assert sorted(len(cl.member_ids) for cl in clusters) == [1, 2]
