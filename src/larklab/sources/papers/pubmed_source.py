"""PubMed E-utilities: look up a paper by DOI or title, and crawl a day's papers."""

import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from itertools import batched
from zoneinfo import ZoneInfo

import httpx

from larklab.models import JOURNAL_SOURCE_PREFIX, CrawlResult, Paper
from larklab.sources.papers import crawl_window
from larklab.utils.http import build_http_client
from larklab.utils.text import (
    canonical_journal_name,
    collapse_whitespace,
    normalize_title,
)

logger = logging.getLogger(__name__)

DEFAULT_CATEGORIES: list[str] = []  # no journal filter: every paper with an abstract

_ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
_EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
_TOOL_NAME = "larklab"
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 3
_BACKOFF_SECONDS = 1.0  # NCBI allows ~3 requests/s without an API key
_REQUEST_PAUSE_SECONDS = 0.4  # between requests without an API key (< 3 req/s)
_REQUEST_PAUSE_WITH_KEY_SECONDS = 0.12  # with NCBI_API_KEY (< 10 req/s)
_MAX_IDS = 10000  # esearch returns no more than this for one query; a day has <7000
_FETCH_BATCH_SIZE = 200  # records per efetch request
_MAX_RESULTS = 4000  # about one busy day; a crawl never stops in the middle of one
_PUBMED_TIMEZONE = ZoneInfo("America/New_York")  # where PubMed's days begin and end
_UNQUOTED_SYNTAX = re.compile(r"[()\[\]:]")
_BOOLEAN_OPERATORS = re.compile(r"\b(?:AND|OR|NOT)\b")


def fetch_by_doi(client: httpx.Client, doi: str) -> Paper | None:
    """Return the PubMed record for a DOI, or None if PubMed does not know it."""
    paper = _fetch_first_match(client, f"{doi}[doi]")
    if paper:
        paper.doi = doi
    return paper


def fetch_by_title(client: httpx.Client, title: str) -> Paper | None:
    """Return the best PubMed match for a title (DOI is filled when PubMed has it)."""
    return _fetch_first_match(client, f"{title}[Title]")


def crawl_recent(
    categories: list[str] | None = None,
    days_back: int = 1,
    max_results: int = _MAX_RESULTS,
    since: datetime | None = None,
) -> CrawlResult:
    """Collect the papers added to PubMed in the last `days_back` full days.

    With `since` it resumes the day after the last one already handled instead,
    catching up on missed days (at most a week). `categories` are journal names or
    abbreviations; without them every paper that has an abstract and a DOI comes
    back (3000 to 6000 a day), except preprints. Days are PubMed's own (US Eastern)
    and only finished days are read, so a paper indexed late in the evening is not
    skipped. The crawl never stops in the middle of a day, so `max_results` can be
    passed by one day. `read_until` is the last day read in full, where the next run
    resumes; when PubMed keeps failing on a day the result is marked incomplete, but
    the days before it still count.
    """
    window = crawl_window(
        datetime.now(_PUBMED_TIMEZONE).date() - timedelta(days=1), days_back, since
    )
    if window is None:
        return CrawlResult([])
    day, end = window

    papers: dict[str, Paper] = {}  # by normalized title: the first one wins
    complete = True
    read_until = None
    with build_http_client(timeout=60) as client:
        journal_terms = _journal_terms(client, categories or [])
        if categories and not journal_terms:
            return CrawlResult([])  # never fall back to all of PubMed on a typo
        while day <= end and len(papers) < max_results:
            day_papers = _papers_added_on(client, day, journal_terms)
            if day_papers is None:
                complete = False
                break
            for paper in day_papers:
                papers.setdefault(normalize_title(paper.title), paper)
            read_until = _start_of(day)
            day += timedelta(days=1)
    return CrawlResult(list(papers.values()), complete=complete, read_until=read_until)


def _start_of(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _papers_added_on(
    client: httpx.Client, day: date, journal_terms: list[str]
) -> list[Paper] | None:
    """Every paper added on `day` that has a title, abstract and DOI; None when
    PubMed kept failing."""
    found = _esearch(
        client, _day_query(day, journal_terms), retry_network=True, retmax=str(_MAX_IDS)
    )
    if found is None:
        return None
    time.sleep(_request_pause())
    ids = found.get("idlist", [])
    total = int(found.get("count", 0))
    if total > len(ids):
        # One search cannot return more, and stopping here would keep the crawl from
        # ever getting past this day (bulk loads of old records can exceed it).
        logger.warning(
            "PubMed %s: %d papers, but only the first %d can be read; the other %d "
            "are skipped.",
            day,
            total,
            len(ids),
            total - len(ids),
        )
    added_at = _start_of(day)  # the day PubMed added the paper: what Slack shows
    papers = []
    for chunk in batched(ids, _FETCH_BATCH_SIZE):
        response = _get(client, _EFETCH_URL, _efetch_params(chunk), retry_network=True)
        parsed = _parse_articles(response.text) if response else None
        if parsed is None:
            logger.warning("PubMed %s: no usable efetch reply; it is read again.", day)
            return None
        for paper in parsed:
            if paper.title and paper.abstract and paper.doi:
                paper.published_at = added_at
                papers.append(paper)
        time.sleep(_request_pause())
    logger.info("PubMed %s: %d papers, %d usable", day, len(ids), len(papers))
    return papers


def _day_query(day: date, journal_terms: list[str]) -> str:
    stamp = day.strftime("%Y/%m/%d")  # "edat": the day PubMed added the record
    query = f'hasabstract AND ("{stamp}"[edat] : "{stamp}"[edat])'
    if journal_terms:
        query += " AND (" + " OR ".join(journal_terms) + ")"
    else:
        # PubMed adds bioRxiv/medRxiv/arXiv preprints weeks late, hundreds in one
        # day: they come from their own sources, on time, and would repeat here.
        query += " NOT preprint[pt]"
    return query


def _journal_terms(client: httpx.Client, journals: list[str]) -> list[str]:
    """Search terms for the journals asked for.

    An exact title or abbreviation matches itself ("Bioinformatics", "Chem Sci").
    Any other spelling goes to PubMed unquoted, which maps it to the journal on its
    own ("Protein science" -> "protein sci"); the mapping is logged. A name PubMed
    cannot place is warned about and left out, so a typo never matches nothing
    quietly, every day.
    """
    terms = []
    for journal in journals:
        name = collapse_whitespace(journal.replace('"', ""))
        if not name:
            continue
        exact = _count_and_translation(client, f'"{name}"[jour]')
        if exact is None or exact[0] > 0:  # None: PubMed did not answer; try it anyway
            terms.append(f'"{name}"[jour]')
            continue
        fallback = _sanitize_unquoted_journal(name)
        mapped = (
            _count_and_translation(client, f"{fallback}[jour]") if fallback else None
        )
        if mapped and mapped[0] > 0:
            logger.info("PubMed reads %r as %s", name, mapped[1])
            terms.append(f"{fallback}[jour]")
        else:
            logger.warning("PubMed has no journal called %r; it is left out.", name)
    return terms


def _sanitize_unquoted_journal(name: str) -> str:
    """Strip query syntax and neutralize uppercase Boolean operators so an unquoted
    `name[jour]` fallback cannot break the query or widen it outside `[jour]`."""
    cleaned = _UNQUOTED_SYNTAX.sub(" ", name)
    cleaned = _BOOLEAN_OPERATORS.sub(lambda match: match.group(0).lower(), cleaned)
    return collapse_whitespace(cleaned)


def _count_and_translation(client: httpx.Client, term: str) -> tuple[int, str] | None:
    """How many records match, and how PubMed read the term; None if unknown."""
    found = _esearch(client, term, retry_network=True, retmax="0")
    time.sleep(_request_pause())
    if found is None or "count" not in found:
        return None
    return int(found["count"]), found.get("querytranslation", "")


def _fetch_first_match(client: httpx.Client, query: str) -> Paper | None:
    pmids = _search_pmids(client, query)
    if not pmids:
        return None
    response = _get(client, _EFETCH_URL, _efetch_params(pmids[:1]))
    if response is None:
        return None
    root = _parse_xml(response.text)
    if root is None:
        return None
    article = root.find("PubmedArticle")
    if article is None:
        return None
    paper = _paper_from_article(article)
    return paper if paper.title else None


def _search_pmids(client: httpx.Client, query: str) -> list[str]:
    found = _esearch(client, query)
    return found.get("idlist", []) if found else []


def _esearch(
    client: httpx.Client, term: str, *, retry_network: bool = False, **params: str
) -> dict | None:
    """The `esearchresult` of a PubMed search; None when PubMed failed or answered
    in an unexpected shape."""
    response = _get(
        client,
        _ESEARCH_URL,
        {"db": "pubmed", "term": term, "retmode": "json", **params},
        retry_network=retry_network,
    )
    if response is None:
        return None
    try:
        return response.json()["esearchresult"]
    except (KeyError, ValueError) as error:
        logger.debug("PubMed esearch returned unexpected data for %s: %s", term, error)
        return None


def _efetch_params(ids: Iterable[str]) -> dict[str, str]:
    return {
        "db": "pubmed",
        "id": ",".join(ids),
        "rettype": "abstract",
        "retmode": "xml",
    }


def _api_key() -> str:
    # From .env: `load_config()` loads it into the environment.
    return os.getenv("NCBI_API_KEY", "").strip()


def _contact_email() -> str:
    return os.getenv("CONTACT_EMAIL", "").strip()


def _request_pause() -> float:
    return _REQUEST_PAUSE_WITH_KEY_SECONDS if _api_key() else _REQUEST_PAUSE_SECONDS


def _get(
    client: httpx.Client,
    url: str,
    params: dict[str, str],
    *,
    retry_network: bool = False,
) -> httpx.Response | None:
    """GET with retry on rate limiting and server errors. Network errors (timeouts)
    are retried only with `retry_network`: the crawl needs every page, while a
    lookup per paper must not wait minutes when PubMed hangs."""
    api_key = _api_key()
    email = _contact_email()
    request_params = {**params, "tool": _TOOL_NAME}
    if email:
        request_params["email"] = email
    if api_key:
        request_params["api_key"] = api_key
    last_error = ""
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            response = client.get(url, params=request_params)
        except httpx.HTTPError as error:
            detail = str(error).replace(api_key, "***") if api_key else str(error)
            last_error = f"{type(error).__name__}: {detail}"
            if not retry_network:
                break
            if attempt < _MAX_ATTEMPTS:
                time.sleep(_BACKOFF_SECONDS * attempt)
            continue
        if response.status_code not in _RETRYABLE_STATUS_CODES:
            if not response.is_success:
                logger.warning("PubMed returned HTTP %d", response.status_code)
                return None
            return response
        last_error = f"HTTP {response.status_code}"
        if attempt < _MAX_ATTEMPTS:
            time.sleep(_BACKOFF_SECONDS * attempt)
    logger.warning(
        "PubMed request failed after %d attempt(s) (%s)", attempt, last_error
    )
    return None


def _parse_articles(xml: str) -> list[Paper] | None:
    """The papers of an efetch response; the source of each names its journal by
    the short name (`pubmed:Chem Sci`). None when the reply holds no records at all
    (invalid XML, an error body): the caller must not count those papers as read."""
    root = _parse_xml(xml)
    if root is None or not (
        root.findall("PubmedArticle") or root.findall("PubmedBookArticle")
    ):
        return None
    papers = []
    for article in root.findall("PubmedArticle"):
        paper = _paper_from_article(article)
        short_name = _element_text(article.find(".//Journal/ISOAbbreviation"))
        paper.source = JOURNAL_SOURCE_PREFIX + (short_name or paper.journal)
        papers.append(paper)
    return papers


def _parse_xml(xml: str) -> ET.Element | None:
    try:
        return ET.fromstring(xml)
    except ET.ParseError as error:
        logger.warning("PubMed returned invalid XML: %s", error)
        return None


def _paper_from_article(article: ET.Element) -> Paper:
    # The article's own ids only: the reference list further down has DOIs too.
    doi_el = article.find("./PubmedData/ArticleIdList/ArticleId[@IdType='doi']")
    doi = "".join(doi_el.itertext()).strip() if doi_el is not None else ""
    # Structured abstracts (Background/Methods/Results/...) span several tags. Look
    # only inside the article's own <Abstract>: <OtherAbstract> holds translations
    # and plain-language summaries.
    abstract_el = article.find(".//Abstract")
    abstract_sections = (
        [_element_text(section) for section in abstract_el.findall("AbstractText")]
        if abstract_el is not None
        else []
    )

    return Paper(
        title=_element_text(article.find(".//ArticleTitle")),
        authors=[
            _format_author(author)
            for author in article.findall(".//AuthorList/Author")
            if author.find("LastName") is not None
        ],
        journal=canonical_journal_name(_element_text(article.find(".//Journal/Title"))),
        abstract=" ".join(section for section in abstract_sections if section),
        doi=doi,
    )


def _format_author(author: ET.Element) -> str:
    last_name = _element_text(author.find("LastName"))
    first_name = _element_text(author.find("ForeName"))
    return f"{last_name}, {first_name}" if first_name else last_name


def _element_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return collapse_whitespace("".join(element.itertext()))
