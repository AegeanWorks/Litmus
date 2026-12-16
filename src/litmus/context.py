"""Mandatory text-context guard to exclude disclosed synthetic/simulated data."""

from __future__ import annotations

import re

from litmus.models import ContextAssessment, ContextStatus

_DISCLOSURE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsimulat\w*\b", re.IGNORECASE),
    re.compile(r"\bsynthe\w*\b", re.IGNORECASE),
    re.compile(r"\bmonte\s+carlo\b", re.IGNORECASE),
    re.compile(r"\bin\s+silico\b", re.IGNORECASE),
    re.compile(r"\bcomputer[- ]generat\w*\b", re.IGNORECASE),
    re.compile(r"\bartificial\w*\b", re.IGNORECASE),
    re.compile(r"\bpseudorandom\w*\b", re.IGNORECASE),
    re.compile(r"\brandomly\s+generat\w*\b", re.IGNORECASE),
)

_ALLOCATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brandom(?:ly)?\s+assign\w*\b", re.IGNORECASE),
    re.compile(r"\brandomi[sz]ation\b", re.IGNORECASE),
    re.compile(r"\ballocation\s+sequence\b", re.IGNORECASE),
    re.compile(r"\bpermuted\s+block\b", re.IGNORECASE),
)

_TOY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\billustrative\b", re.IGNORECASE),
    re.compile(r"\btoy\s+(?:example|data|dataset|table)\b", re.IGNORECASE),
    re.compile(r"\bhypothetical\b", re.IGNORECASE),
)

_SIM_SECTION_RE = re.compile(
    r"\b(?:simulation\s+study|monte\s+carlo\s+(?:simulation|study)|synthetic\s+experiments?)\b",
    re.IGNORECASE,
)

_SEED_DISCLOSURE_RE = re.compile(
    r"\b(?:random\s+)?seed\s*(?:=|of|:|was|is)?\s*(\d{1,10})\b",
    re.IGNORECASE,
)


def _find_matches(text: str, patterns: tuple[re.Pattern[str], ...]) -> tuple[str, ...]:
    hits: list[str] = []
    for pat in patterns:
        for match in pat.finditer(text):
            hits.append(match.group(0).lower())
    return tuple(dict.fromkeys(hits))


def assess_table_context(
    *,
    table_caption: str,
    surrounding_text: str,
    paper_text: str = "",
) -> ContextAssessment:
    """Classify whether a table is disclosed as synthetic, allocation, toy, or measured."""
    local_text = f"{table_caption}\n{surrounding_text}"
    full_text = f"{local_text}\n{paper_text}"
    disclosed_seeds = tuple(
        sorted({int(m.group(1)) for m in _SEED_DISCLOSURE_RE.finditer(full_text)})
    )

    disclosure_hits = _find_matches(local_text, _DISCLOSURE_PATTERNS)
    if disclosure_hits:
        return ContextAssessment(
            status=ContextStatus.SIMULATION_DISCLOSED,
            matched_terms=disclosure_hits,
            disclosed_seeds=disclosed_seeds,
        )

    toy_hits = _find_matches(local_text, _TOY_PATTERNS)
    if toy_hits:
        return ContextAssessment(
            status=ContextStatus.TOY_ILLUSTRATIVE,
            matched_terms=toy_hits,
            disclosed_seeds=disclosed_seeds,
        )

    alloc_hits = _find_matches(local_text, _ALLOCATION_PATTERNS)
    if alloc_hits:
        return ContextAssessment(
            status=ContextStatus.ALLOCATION_CONTEXT,
            matched_terms=alloc_hits,
            disclosed_seeds=disclosed_seeds,
        )

    sim_section_hits = _find_matches(paper_text, (_SIM_SECTION_RE,))
    if sim_section_hits:
        return ContextAssessment(
            status=ContextStatus.SIMULATION_SECTION_PRESENT,
            matched_terms=sim_section_hits,
            disclosed_seeds=disclosed_seeds,
        )

    return ContextAssessment(
        status=ContextStatus.MEASURED_CLAIMED,
        matched_terms=(),
        disclosed_seeds=disclosed_seeds,
    )
