"""SQLite + sqlite-vec storage for the reference-paper library."""

import json
import sqlite3
import struct
from collections.abc import Iterable
from typing import Self

import sqlite_vec

from larklab.library.clustering import PaperCluster, build_clusters
from larklab.models import Paper

# Matryoshka truncation of the embedding model's native 4096 dimensions; the table
# below is created with it, and the embedder cuts its vectors to it.
EMBED_DIM = 1024
_PAPER_COLUMNS = "(title, authors, journal, abstract, doi)"
_PAPER_PLACEHOLDERS = "(?, ?, ?, ?, ?)"
_DUPLICATE_SIMILARITY = 0.8  # cosine similarity above this = probably the same paper
_DUPLICATE_CANDIDATES = 10
_MAX_KNN_K = 4096  # sqlite-vec hard limit on `k` in a MATCH query


class PaperRepository:
    """Use as a context manager: the schema is created on enter, the connection
    closed on exit. Every write runs in one transaction (all or nothing)."""

    def __init__(self, db_path: str):
        self._db_path = db_path
        self._connection: sqlite3.Connection | None = None

    def __enter__(self) -> Self:
        self._init_schema()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        if self._connection:
            self._connection.close()
            self._connection = None

    # --- reads -------------------------------------------------------------

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM papers").fetchone()[0]

    def get_by_id(self, paper_id: int) -> Paper | None:
        row = self._db.execute(
            "SELECT * FROM papers WHERE id = ?", (paper_id,)
        ).fetchone()
        return _row_to_paper(row) if row else None

    def get_by_title(self, title: str) -> Paper | None:
        row = self._db.execute(
            "SELECT * FROM papers WHERE title = ?", (title,)
        ).fetchone()
        return _row_to_paper(row) if row else None

    def list_papers(self) -> list[Paper]:
        rows = self._db.execute("SELECT * FROM papers ORDER BY id").fetchall()
        return [_row_to_paper(row) for row in rows]

    def ids_without_embedding(self) -> list[int]:
        """Papers invisible to similarity search because they lack a vector."""
        rows = self._db.execute(
            "SELECT id FROM papers WHERE id NOT IN (SELECT paper_id FROM papers_vec)"
            " ORDER BY id"
        ).fetchall()
        return [row["id"] for row in rows]

    def search_similar(
        self, embedding: list[float], limit: int = 5
    ) -> list[tuple[Paper, float]]:
        """Closest papers as (paper, cosine similarity), most similar first."""
        rows = self._db.execute(
            """SELECT p.*, v.distance
               FROM papers_vec v
               JOIN papers p ON p.id = v.paper_id
               WHERE v.embedding MATCH ?
                 AND k = ?
               ORDER BY v.distance""",
            (json.dumps(embedding), limit),
        ).fetchall()
        return [(_row_to_paper(row), 1 - row["distance"]) for row in rows]

    def search_similar_clusters(
        self, embedding: list[float], limit: int = 3
    ) -> list[tuple[Paper, float]]:
        """Closest papers from distinct clusters as (paper, cosine similarity), most
        similar first. Scores and titles are exact paper-level matches (so thresholds
        stay calibrated), with at most one paper per cluster."""
        total = self._db.execute("SELECT COUNT(*) FROM papers_vec").fetchone()[0]
        if total == 0 or limit <= 0:
            return []
        rows = self._db.execute(
            """SELECT p.*, cm.cluster_id, v.distance
               FROM papers_vec v
               JOIN papers p ON p.id = v.paper_id
               LEFT JOIN cluster_members cm ON cm.paper_id = v.paper_id
               WHERE v.embedding MATCH ?
                 AND k = ?
               ORDER BY v.distance""",
            (json.dumps(embedding), min(total, _MAX_KNN_K)),
        ).fetchall()
        picked: list[tuple[Paper, float]] = []
        seen_clusters: set[tuple[str, int]] = set()
        for row in rows:
            cluster_key = (
                ("cluster", row["cluster_id"])
                if row["cluster_id"] is not None
                else ("paper", row["id"])
            )
            if cluster_key in seen_clusters:
                continue
            seen_clusters.add(cluster_key)
            picked.append((_row_to_paper(row), 1 - row["distance"]))
            if len(picked) == limit:
                break
        return picked

    def list_clusters(self) -> list[tuple[Paper, list[Paper]]]:
        """All clusters as (representative paper, member papers), largest first."""
        papers_by_id = {paper.id: paper for paper in self.list_papers()}
        cluster_rows = self._db.execute(
            "SELECT id, representative_id FROM clusters ORDER BY id"
        ).fetchall()
        member_rows = self._db.execute(
            "SELECT cluster_id, paper_id FROM cluster_members"
            " ORDER BY cluster_id, paper_id"
        ).fetchall()
        members_by_cluster: dict[int, list[Paper]] = {}
        for row in member_rows:
            paper = papers_by_id.get(row["paper_id"])
            if paper is not None:
                members_by_cluster.setdefault(row["cluster_id"], []).append(paper)

        clusters: list[tuple[Paper, list[Paper]]] = []
        for row in cluster_rows:
            rep = papers_by_id.get(row["representative_id"])
            if rep is None:
                continue
            clusters.append((rep, members_by_cluster.get(row["id"], [])))
        return clusters

    def find_duplicates(self, paper: Paper) -> list[tuple[Paper, float]]:
        """Existing papers that look like `paper`, as (paper, similarity score).

        An identical title is a certain match; otherwise close embeddings are.
        """
        same_title = self.get_by_title(paper.title)
        if same_title:
            return [(same_title, 1.0)]
        if not paper.embedding:
            return []
        candidates = self.search_similar(paper.embedding, limit=_DUPLICATE_CANDIDATES)
        return [
            (existing, similarity)
            for existing, similarity in candidates
            if similarity > _DUPLICATE_SIMILARITY
        ]

    # --- writes ------------------------------------------------------------

    def add(self, paper: Paper) -> int:
        """Insert a paper (and its embedding, if set). Returns the new id."""
        with self._db:
            paper_id = self._insert_paper(paper)
            if paper.embedding:
                self._rebuild_clusters()
            return paper_id

    def update(self, paper_id: int, paper: Paper) -> None:
        """Overwrite metadata; the embedding is replaced only if `paper` has one."""
        with self._db:
            self._db.execute(
                """UPDATE papers
                   SET title = ?, authors = ?, journal = ?, abstract = ?, doi = ?
                   WHERE id = ?""",
                (*_paper_values(paper), paper_id),
            )
            if paper.embedding:
                self._delete_embedding(paper_id)
                self._insert_embedding(paper_id, paper.embedding)
                self._rebuild_clusters()

    def delete(self, paper_id: int) -> bool:
        """Delete a paper and its embedding. Returns False if the id is unknown."""
        with self._db:
            self._delete_embedding(paper_id)
            cursor = self._db.execute("DELETE FROM papers WHERE id = ?", (paper_id,))
            if cursor.rowcount > 0:
                self._rebuild_clusters()
        return cursor.rowcount > 0

    def replace_all(self, papers: Iterable[Paper]) -> int:
        """Swap the whole library for `papers` atomically; ids restart at 1.

        Papers with a duplicate title are skipped. Returns how many were stored.
        """
        stored = 0
        seen_titles: set[str] = set()
        with self._db:
            self._db.execute("DELETE FROM papers_vec")
            self._db.execute("DELETE FROM papers")
            self._db.execute("DELETE FROM sqlite_sequence WHERE name = 'papers'")
            for paper in papers:
                if paper.title in seen_titles:
                    continue
                seen_titles.add(paper.title)
                self._insert_paper(paper)
                stored += 1
            self._rebuild_clusters()
        return stored

    def replace_all_embeddings(self, embeddings: dict[int, list[float]]) -> None:
        """Swap every stored vector atomically. Compute `embeddings` first so a
        failure while embedding never leaves the library without vectors."""
        with self._db:
            self._db.execute("DELETE FROM papers_vec")
            for paper_id, embedding in embeddings.items():
                self._insert_embedding(paper_id, embedding)
            self._write_clusters(build_clusters(embeddings))

    # --- internals ---------------------------------------------------------

    @property
    def _db(self) -> sqlite3.Connection:
        if self._connection is None:
            self._connection = sqlite3.connect(self._db_path)
            self._connection.enable_load_extension(True)
            sqlite_vec.load(self._connection)
            self._connection.enable_load_extension(False)
            self._connection.row_factory = sqlite3.Row
        return self._connection

    def _init_schema(self) -> None:
        self._db.executescript(f"""
            CREATE TABLE IF NOT EXISTS papers (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                title    TEXT NOT NULL UNIQUE,
                authors  TEXT NOT NULL,
                journal  TEXT NOT NULL,
                abstract TEXT NOT NULL,
                doi      TEXT
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS papers_vec USING vec0 (
                paper_id INTEGER PRIMARY KEY,
                embedding FLOAT[{EMBED_DIM}] distance_metric=cosine
            );

            CREATE TABLE IF NOT EXISTS clusters (
                id                INTEGER PRIMARY KEY,
                representative_id INTEGER NOT NULL REFERENCES papers(id)
            );

            CREATE TABLE IF NOT EXISTS cluster_members (
                cluster_id INTEGER NOT NULL REFERENCES clusters(id),
                paper_id   INTEGER NOT NULL UNIQUE REFERENCES papers(id),
                PRIMARY KEY (cluster_id, paper_id)
            );
        """)
        self._migrate_legacy_columns()
        self._ensure_clusters_index()

    def _ensure_clusters_index(self) -> None:
        """Rebuild clusters if papers_vec and cluster_members are out of sync
        (e.g. an older DB migrating for the first time, or a restored backup)."""
        out_of_sync = self._db.execute(
            """SELECT EXISTS(
                   SELECT paper_id FROM papers_vec
                   EXCEPT
                   SELECT paper_id FROM cluster_members
               ) OR EXISTS(
                   SELECT paper_id FROM cluster_members
                   EXCEPT
                   SELECT paper_id FROM papers_vec
               )"""
        ).fetchone()[0]
        if out_of_sync:
            with self._db:
                self._rebuild_clusters()

    def _rebuild_clusters(self) -> None:
        """Rebuild clusters and cluster_members from papers_vec; call inside a
        transaction."""
        rows = self._db.execute(
            "SELECT paper_id, embedding FROM papers_vec ORDER BY paper_id"
        ).fetchall()
        vectors = {
            row["paper_id"]: list(struct.unpack(f"<{EMBED_DIM}f", row["embedding"]))
            for row in rows
        }
        self._write_clusters(build_clusters(vectors))

    def _write_clusters(self, clusters: list[PaperCluster]) -> None:
        """Replace clusters and cluster_members inside a transaction."""
        self._db.execute("DELETE FROM cluster_members")
        self._db.execute("DELETE FROM clusters")
        for cluster_id, cluster in enumerate(clusters, 1):
            self._db.execute(
                "INSERT INTO clusters (id, representative_id) VALUES (?, ?)",
                (cluster_id, cluster.representative_id),
            )
            self._db.executemany(
                "INSERT INTO cluster_members (cluster_id, paper_id) VALUES (?, ?)",
                [(cluster_id, pid) for pid in cluster.member_ids],
            )

    def _migrate_legacy_columns(self) -> None:
        """Older databases stored a `url` column instead of `doi`."""
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(papers)")}
        if "doi" not in columns:
            self._db.execute("ALTER TABLE papers ADD COLUMN doi TEXT")
        if "url" in columns:
            self._db.execute("ALTER TABLE papers DROP COLUMN url")

    def _insert_paper(self, paper: Paper) -> int:
        """INSERT the paper and its embedding (if set); call inside a transaction."""
        cursor = self._db.execute(
            f"INSERT INTO papers {_PAPER_COLUMNS} VALUES {_PAPER_PLACEHOLDERS}",
            _paper_values(paper),
        )
        if paper.embedding:
            self._insert_embedding(cursor.lastrowid, paper.embedding)
        return cursor.lastrowid

    def _insert_embedding(self, paper_id: int, embedding: list[float]) -> None:
        self._db.execute(
            "INSERT INTO papers_vec (paper_id, embedding) VALUES (?, ?)",
            (paper_id, json.dumps(embedding)),
        )

    def _delete_embedding(self, paper_id: int) -> None:
        self._db.execute("DELETE FROM papers_vec WHERE paper_id = ?", (paper_id,))


def _paper_values(paper: Paper) -> tuple:
    return (
        paper.title,
        json.dumps(paper.authors),
        paper.journal,
        paper.abstract,
        paper.doi,
    )


def _row_to_paper(row: sqlite3.Row) -> Paper:
    return Paper(
        id=row["id"],
        title=row["title"],
        authors=json.loads(row["authors"]),
        journal=row["journal"],
        abstract=row["abstract"],
        doi=row["doi"] or "",
    )
