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


# The citing paper's journal names a metascience / research-integrity venue.
_META_JOURNAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bresearch\s+integrity\b", re.IGNORECASE),
    re.compile(r"\baccountability\s+in\s+research\b", re.IGNORECASE),
    re.compile(r"\bscientometrics\b", re.IGNORECASE),
    re.compile(r"\bmeta[\s-]?research\b", re.IGNORECASE),
)

# The citing paper's title/abstract indicates a retraction investigation context.
_META_TEXT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bretract\w*\b", re.IGNORECASE),
    re.compile(r"\bunreliab\w*\b", re.IGNORECASE),
    re.compile(r"\bpaper\s+mill\w*\b", re.IGNORECASE),
    re.compile(r"\bfabricat\w*\b", re.IGNORECASE),
    re.compile(r"\bresearch\s+integrity\b", re.IGNORECASE),
    re.compile(r"\bscientific\s+misconduct\b", re.IGNORECASE),
    re.compile(r"\bquestionable\s+research\b", re.IGNORECASE),
    re.compile(r"\baudit\s+of\s+published\b", re.IGNORECASE),
)


def is_metascience_retraction_context(
    paper_title: str = "",
    paper_journal: str = "",
    paper_abstract: str = "",
) -> tuple[bool, tuple[str, ...]]:
    """Classify whether the citing paper itself is a metascience/retraction study.

    Metascience and research-integrity papers legitimately cite retracted work
    as data, so a retracted reference in such a paper is study context rather
    than a citation defect. Matching is case-insensitive and word-bounded: the
    journal must name a metascience venue, or the title/abstract must indicate
    a retraction, unreliability, paper-mill, fabrication, misconduct, or audit
    investigation. Returns ``(matched, matched_terms)`` with lowercased matched
    terms in a deterministic order (journal patterns first, then text).
    """
    journal = _SPACE_RE.sub(" ", paper_journal).strip().lower()
    text = _SPACE_RE.sub(" ", f"{paper_title} {paper_abstract}").strip().lower()
    matched: list[str] = []
    for pattern in _META_JOURNAL_PATTERNS:
        hit = pattern.search(journal) if journal else None
        if hit is not None and hit.group(0) not in matched:
            matched.append(hit.group(0))
    for pattern in _META_TEXT_PATTERNS:
        hit = pattern.search(text) if text else None
        if hit is not None and hit.group(0) not in matched:
            matched.append(hit.group(0))
    return (True, tuple(matched)) if matched else (False, ())


def evaluate_citation(
    citation: CitationRecord,
    *,
    crossref_payload: dict[str, Any] | None = None,
    openalex_payload: dict[str, Any] | None = None,
    location: str = "",
    paper_title: str = "",
    paper_journal: str = "",
    paper_abstract: str = "",
) -> Finding | None:
    """Evaluate one bibliography entry against cached Crossref/OpenAlex metadata.

    The optional ``paper_title``/``paper_journal``/``paper_abstract`` describe
    the citing paper; when it is itself a metascience/retraction study, a
    retracted reference is capped at NEEDS_HUMAN_REVIEW instead of being
    reported as a VERIFIED_ANOMALY citation defect.
    """
    # 1. Retracted ("zombie") citation check — fact-based, VERIFIED_ANOMALY eligible
    notices: list[dict[str, str]] = []
    if crossref_payload is not None:
        notices.extend(extract_crossref_retractions(crossref_payload))
    openalex_retracted = bool(openalex_payload and openalex_payload.get("is_retracted") is True)
    if notices or openalex_retracted:
        is_meta_study, meta_terms = is_metascience_retraction_context(
            paper_title=paper_title,
            paper_journal=paper_journal,
            paper_abstract=paper_abstract,
        )
        notice_doi = notices[0]["notice_doi"] if notices else ""
        notice_date = notices[0]["date"] if notices else ""
        proof: dict[str, Any] = {
            "cited_doi": citation.doi,
            "cited_title": citation.title,
            "crossref_notices": notices,
            "openalex_is_retracted": openalex_retracted,
        }
        if is_meta_study:
            # The citing paper studies retractions/reliability itself, so the
            # retracted reference is expected context, not a citation defect:
            # cap the finding at human review instead of VERIFIED_ANOMALY.
            proof["meta_study_terms"] = list(meta_terms)
            return Finding(
                detector="CITATIONS",
                code="RETRACTED_CITED_IN_META_STUDY",
                tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
                summary=(
                    f"Cited reference {citation.doi or citation.title!r} is marked retracted; "
                    "the citing paper itself is a metascience/research-integrity study, so the "
                    "retracted citation is treated as study context rather than a defect."
                ),
                location=location,
                log10_fp=None,
                reported_values=(citation.doi or citation.title,),
                proof=proof,
                public_eligible=False,
            )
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
            proof=proof,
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
