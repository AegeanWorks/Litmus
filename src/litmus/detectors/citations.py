"""Citation integrity detector for retracted ('zombie') and unverifiable ('ghost') citations."""

from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Any

from litmus.ingest import extract_crossref_retractions
from litmus.models import CitationRecord, ConfidenceTier, Finding

_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")
_SPACE_RE = re.compile(r"\s+")


def normalize_title(title: str) -> str:
    """NFKD-normalize, strip accents/punctuation, and collapse whitespace."""
    decomposed = unicodedata.normalize("NFKD", title)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = stripped.casefold()
    cleaned = _SPACE_RE.sub(" ", _PUNCT_RE.sub(" ", lowered)).strip()
    return cleaned


def title_similarity(left: str, right: str) -> float:
    """Compute deterministic SequenceMatcher similarity on normalized titles."""
    a = normalize_title(left)
    b = normalize_title(right)
    if not a or not b:
        return 0.0
    full = difflib.SequenceMatcher(None, a, b).ratio()
    a_short = a.split(":", 1)[0].strip()
    b_short = b.split(":", 1)[0].strip()
    short = difflib.SequenceMatcher(None, a_short, b_short).ratio()
    return max(full, short)


def evaluate_citation(
    citation: CitationRecord,
    *,
    crossref_payload: dict[str, Any] | None = None,
    openalex_payload: dict[str, Any] | None = None,
    location: str = "",
) -> Finding | None:
    """Evaluate one bibliography entry against cached Crossref/OpenAlex metadata."""
    # 1. Retracted ("zombie") citation check — fact-based, VERIFIED_ANOMALY eligible
    notices: list[dict[str, str]] = []
    if crossref_payload is not None:
        notices.extend(extract_crossref_retractions(crossref_payload))
    openalex_retracted = bool(openalex_payload and openalex_payload.get("is_retracted") is True)
    if notices or openalex_retracted:
        notice_doi = notices[0]["notice_doi"] if notices else ""
        notice_date = notices[0]["date"] if notices else ""
        return Finding(
            detector="CITATIONS",
            code="RETRACTED_CITED",
            tier=ConfidenceTier.VERIFIED_ANOMALY,
            summary=(
                f"Cited reference {citation.doi or citation.title!r} is marked retracted "
                f"(notice={notice_doi or 'OpenAlex is_retracted'}, date={notice_date or 'unknown'})."
            ),
            location=location,
            log10_fp=float("-inf"),
            reported_values=(citation.doi or citation.title,),
            proof={
                "cited_doi": citation.doi,
                "cited_title": citation.title,
                "crossref_notices": notices,
                "openalex_is_retracted": openalex_retracted,
            },
            public_eligible=True,
        )

    # 2. Title match check when metadata resolved
    resolved_title = ""
    if crossref_payload is not None:
        msg = crossref_payload.get("message", crossref_payload)
        titles = msg.get("title", [])
        if isinstance(titles, list) and titles:
            resolved_title = str(titles[0])
    elif openalex_payload is not None:
        resolved_title = str(openalex_payload.get("title", ""))

    if resolved_title:
        if not citation.title:
            return None
        sim = title_similarity(citation.title, resolved_title)
        if sim >= 0.90:
            return None
        code = "WRONG_WORK" if sim < 0.75 else "METADATA_TYPO"
        return Finding(
            detector="CITATIONS",
            code=code,
            tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
            summary=(
                f"Cited DOI {citation.doi} resolves to a different title "
                f"(similarity={sim:.2f})."
            ),
            location=location,
            log10_fp=None,
            reported_values=(citation.doi, citation.title),
            proof={
                "cited_title": citation.title,
                "resolved_title": resolved_title,
                "similarity": round(sim, 4),
            },
            public_eligible=False,
        )

    # 3. Unresolved ("ghost") candidate — NEVER auto-VERIFIED_ANOMALY (policy hard rule)
    return Finding(
        detector="CITATIONS",
        code="GHOST_UNVERIFIABLE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Reference {citation.doi or citation.title!r} could not be located in "
            "Crossref or OpenAlex metadata."
        ),
        location=location,
        log10_fp=None,
        reported_values=(citation.doi or citation.title,),
        proof={"cited_doi": citation.doi, "cited_title": citation.title},
        public_eligible=False,
    )
