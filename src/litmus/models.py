"""Core immutable domain models for Litmus forensic audits."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any


class ConfidenceTier(str, Enum):
    """Strict confidence tiering for forensic findings."""

    VERIFIED_ANOMALY = "VERIFIED_ANOMALY"
    NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"
    INCONCLUSIVE = "INCONCLUSIVE"


class ContextStatus(str, Enum):
    """Mandatory text-context classification before tiering PRNG hits."""

    MEASURED_CLAIMED = "MEASURED_CLAIMED"
    SIMULATION_DISCLOSED = "SIMULATION_DISCLOSED"
    SIMULATION_SECTION_PRESENT = "SIMULATION_SECTION_PRESENT"
    ALLOCATION_CONTEXT = "ALLOCATION_CONTEXT"
    TOY_ILLUSTRATIVE = "TOY_ILLUSTRATIVE"


@dataclass(frozen=True)
class ParsedNumber:
    """Exact representation of a reported numeric cell."""

    raw: str
    value: Decimal
    decimals: int
    row: int
    col: int
    table_id: str
    extraction_confidence: float = 1.0

    @property
    def scaled_int(self) -> int:
        """Exact integer value scaled by 10**decimals."""
        scale = Decimal(10) ** self.decimals
        return int((self.value * scale).to_integral_value())


@dataclass(frozen=True)
class PaperTable:
    """A structured table extracted from a paper or supplementary dataset."""

    table_id: str
    source_file: str
    source_sha256: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    caption: str = ""
    surrounding_text: str = ""
    sheet_name: str = ""
    multi_block: bool = False
    span_groups: tuple[tuple[int, ...], ...] = ()


@dataclass(frozen=True)
class PaperImage:
    """Perceptual and pixel fingerprints for one supplementary image."""

    image_id: str
    source_file: str
    source_sha256: str
    width: int
    height: int
    pixel_sha256: str
    dhash: str
    block_size: int = 32
    identical_block_pairs: tuple[tuple[int, int, int, int], ...] = ()
    block_fingerprints: tuple[tuple[str, int, int], ...] = ()
    gray_grid: bytes = b""
    grid_width: int = 0
    grid_height: int = 0


@dataclass(frozen=True)
class CitationRecord:
    """A bibliography entry extracted from a paper."""

    raw_text: str
    doi: str = ""
    title: str = ""
    authors: tuple[str, ...] = ()
    year: int | None = None
    venue: str = ""


@dataclass(frozen=True)
class PaperDocument:
    """Full audit input for one peer-reviewed paper."""

    doi: str
    title: str
    journal: str = ""
    year: int | None = None
    authors: tuple[str, ...] = ()
    abstract: str = ""
    full_text: str = ""
    tables: tuple[PaperTable, ...] = ()
    citations: tuple[CitationRecord, ...] = ()
    source_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContextAssessment:
    """Result of scanning paper and table context for synthetic disclosures."""

    status: ContextStatus
    matched_terms: tuple[str, ...] = ()
    disclosed_seeds: tuple[int, ...] = ()


@dataclass(frozen=True)
class Finding:
    """A single deterministic forensic finding with proof transcript."""

    detector: str
    code: str
    tier: ConfidenceTier
    summary: str
    location: str
    log10_fp: float | None
    reported_values: tuple[str, ...]
    proof: dict[str, Any] = field(default_factory=dict)
    caveat: str = (
        "Mathematical inconsistency indicates an error; "
        "it does not by itself establish intent."
    )
    public_eligible: bool = False
