"""End-to-end Europe PMC open-access forensic sweep engine."""

from __future__ import annotations

import dataclasses
import json
import re
import tempfile
import urllib.error
import urllib.parse
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from litmus.detectors import (
    check_grim,
    check_grimmer,
    check_test_statistic,
    detect_duplicate_blocks,
    detect_image_anomalies,
    detect_prng_in_table,
)
from litmus.detectors.citations import evaluate_citation
from litmus.detectors.prng import default_seed_bank
from litmus.evidence import compute_finding_id, write_evidence_pack
from litmus.ingest import (
    ContentCache,
    FetchFn,
    extract_crossref_retractions,
    extract_suppl_zip_bundle,
    fetch_crossref_work,
    fetch_direct_suppl_bundle,
    fetch_ncbi_pmc_xml,
    fetch_openalex_work,
    ncbi_pmc_xml_url,
    search_europe_pmc,
    search_ncbi_pmc,
    search_openalex_oa,
)
from litmus.jats import (
    extract_jats_citations,
    extract_jats_metadata,
    extract_jats_plain_text,
    extract_jats_stat_claims,
    extract_jats_tables,
    extract_stat_claims_from_text,
    extract_suppl_hrefs,
    extract_table_grim_triples,
)
from litmus.models import (
    CitationRecord,
    ConfidenceTier,
    Finding,
    PaperDocument,
    PaperImage,
    PaperTable,
)
from litmus.render import render_evidence_card
from litmus.sweep_executor import (
    normalize_executor,
    normalize_seed_max,
    normalize_workers,
    run_paper_audits,
)
from litmus.sweep_state import ProgressCallback
from litmus.xthreads import draft_thread_for_pack

_EPMC_REST_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
_DEFAULT_NCBI_TERM = "open access[filter] AND 2025:2026[pdat]"
_EPMC_QUERY_TOKENS = ("HAS_SUPPL:", "HAS_FT:", "SRC:", "PUB_YEAR:", "OPEN_ACCESS:")
_VALID_SWEEP_SOURCES = frozenset({"auto", "ncbi", "openalex", "epmc"})
_DISCOVERY_WINDOW = 200
_NETWORK_OR_PARSE_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    json.JSONDecodeError,
    ValueError,
    FileNotFoundError,
    OSError,
)
_SUPPL_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    zipfile.BadZipFile,
    EOFError,
    OSError,
    ValueError,
    RuntimeError,
    FileNotFoundError,
)
_ROW_INDEX_RE = re.compile(r":row(\d+)$")
_INTEGER_SCALE_RE = re.compile(
    r"\b(?:vas|visual\s+analog(?:ue)?\s+scale|likert|scores?|subscores?|points?|counts?|"
    r"number\s+of|items?|episodes?|symptoms?|grades?|stages?|categories|"
    r"correct\s+answers?|errors?|attempts?)\b",
    re.IGNORECASE,
)
_CONTINUOUS_UNIT_RE = re.compile(
    r"(?:\b(?:uIU|IU/mL|IU/L|mg/dL|mmol/L|µmol/L|umol/L|ng/mL|pg/mL|pmol|nmol|kg|cm|mm|mL|"
    r"fold|years?|months?|weeks?|days?|hours?|minutes?|mmHg|rpm|Hz|nm)\b|°C|%)",
    re.IGNORECASE,
)


def _has_integer_scale_evidence(text: str) -> bool:
    if not text or _CONTINUOUS_UNIT_RE.search(text):
        return False
    return bool(_INTEGER_SCALE_RE.search(text))


def _extract_journal_and_year(record: dict[str, Any]) -> tuple[str, int | None]:
    journal = str(record.get("journalTitle") or "").strip()
    journal_info = record.get("journalInfo")
    if not journal and isinstance(journal_info, dict):
        j_obj = journal_info.get("journal")
        if isinstance(j_obj, dict):
            journal = str(j_obj.get("title") or "").strip()

    raw_year = record.get("pubYear")
    if raw_year is None and isinstance(journal_info, dict):
        raw_year = journal_info.get("yearOfPublication")
    year: int | None = None
    if raw_year is not None:
        try:
            year = int(str(raw_year).strip())
        except ValueError:
            year = None
    return journal, year


def _extract_authors(record: dict[str, Any]) -> tuple[str, ...]:
    author_list = record.get("authorList")
    if not isinstance(author_list, dict):
        return ()
    entries = author_list.get("author")
    if not isinstance(entries, list):
        return ()
    names: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        full = str(entry.get("fullName") or "").strip()
        if not full:
            last = str(entry.get("lastName") or "").strip()
            first = str(entry.get("firstName") or "").strip()
            full = f"{last}, {first}".strip(", ") if first else last
        if full:
            names.append(full)
    return tuple(names)


def _close_http_error(exc: BaseException) -> None:
    if isinstance(exc, urllib.error.HTTPError):
        exc.close()


def _check_retraction_gate(
    doi: str,
    cache: ContentCache,
    warnings: list[str],
) -> list[dict[str, str]]:
    if not doi:
        return []
    try:
        cr_payload, _ = fetch_crossref_work(cache, doi)
    except _NETWORK_OR_PARSE_ERRORS as exc:
        _close_http_error(exc)
        warnings.append(f"Crossref gate skipped for {doi}: {exc}")
        return []
    return extract_crossref_retractions(cr_payload)


def _fetch_fulltext_with_fallback(
    pmcid: str,
    *,
    in_epmc: bool,
    cache: ContentCache,
    warnings: list[str],
) -> tuple[bytes, str, str] | None:
    if in_epmc:
        encoded = urllib.parse.quote(pmcid, safe="")
        epmc_url = f"{_EPMC_REST_BASE}/{encoded}/fullTextXML"
        try:
            resp = cache.fetch(epmc_url)
            return resp.body, resp.sha256, epmc_url
        except (urllib.error.URLError, TimeoutError, FileNotFoundError) as exc:
            _close_http_error(exc)
            warnings.append(
                f"fullTextXML fetch failed for {pmcid} ({exc}); falling back to NCBI PMC"
            )
        except _NETWORK_OR_PARSE_ERRORS as exc:
            _close_http_error(exc)
            warnings.append(f"fullTextXML fetch failed for {pmcid}: {exc}")
            return None

    ncbi_url = ncbi_pmc_xml_url(pmcid)
    try:
        xml_bytes, xml_sha = fetch_ncbi_pmc_xml(cache, pmcid)
        return xml_bytes, xml_sha, ncbi_url
    except _NETWORK_OR_PARSE_ERRORS as exc:
        _close_http_error(exc)
        warnings.append(f"NCBI PMC XML fetch failed for {pmcid}: {exc}")
        return None


def _already_retracted_result(
    *,
    doi: str,
    pmcid: str,
    title: str,
    retraction_notices: list[dict[str, str]],
    warnings: list[str],
) -> dict[str, Any]:
    return {
        "doi": doi,
        "pmcid": pmcid,
        "title": title,
        "status": "already_retracted",
        "retraction_notices": retraction_notices,
        "tables_count": 0,
        "images_count": 0,
        "citations_count": 0,
        "stat_claims_count": 0,
        "findings_count": 0,
        "verified_count": 0,
        "review_count": 0,
        "corroboration": {
            "verified_classes": [],
            "independent_classes_count": 0,
            "corroborated": False,
        },
        "findings": [],
        "packs": [],
        "warnings": warnings,
    }


def _fetch_suppl_archive(
    pmcid: str,
    cache: ContentCache,
    warnings: list[str],
    *,
    want_images: bool = False,
) -> tuple[tuple[PaperTable, ...], list[tuple[str, list[str]]], tuple[PaperImage, ...]]:
    encoded = urllib.parse.quote(pmcid, safe="")
    url = f"{_EPMC_REST_BASE}/{encoded}/supplementaryFiles?includeInlineImage=n"
    try:
        resp = cache.fetch(url)
        with tempfile.TemporaryDirectory() as tmp_dir:
            return extract_suppl_zip_bundle(
                resp.body,
                Path(tmp_dir),
                max_images=8 if want_images else 0,
            )
    except _SUPPL_ERRORS as exc:
        _close_http_error(exc)
        warnings.append(f"Supplementary ZIP skipped for {pmcid}: {exc}")
        return (), [], ()


def _audit_citations(
    citations: tuple[CitationRecord, ...],
    cache: ContentCache,
    max_citations: int,
    *,
    paper_title: str = "",
    paper_journal: str = "",
    paper_abstract: str = "",
) -> list[Finding]:
    findings: list[Finding] = []
    checked = 0
    for idx, cit in enumerate(citations, start=1):
        if checked >= max_citations:
            break
        if not cit.doi.strip():
            continue
        checked += 1

        cr_payload: dict[str, Any] | None = None
        oa_payload: dict[str, Any] | None = None
        try:
            cr_payload, _ = fetch_crossref_work(cache, cit.doi)
        except _NETWORK_OR_PARSE_ERRORS as exc:
            _close_http_error(exc)
            cr_payload = None
        try:
            oa_payload, _ = fetch_openalex_work(cache, cit.doi)
        except _NETWORK_OR_PARSE_ERRORS as exc:
            _close_http_error(exc)
            oa_payload = None

        hit = evaluate_citation(
            cit,
            crossref_payload=cr_payload,
            openalex_payload=oa_payload,
            location=f"Ref {idx}",
            paper_title=paper_title,
            paper_journal=paper_journal,
            paper_abstract=paper_abstract,
        )
        if hit is not None:
            findings.append(hit)
    return findings


def _audit_stat_claims(stat_claims: list[dict[str, Any]]) -> list[Finding]:
    findings: list[Finding] = []
    for claim in stat_claims:
        kind = claim.get("kind")
        location = str(claim.get("location") or "")
        if kind == "stat":
            hit = check_test_statistic(
                str(claim["stat_type"]),
                str(claim["stat_raw"]),
                str(claim["p_raw"]),
                df1=float(claim["df1"]),
                df2=float(claim["df2"]) if claim.get("df2") is not None else None,
                p_operator=str(claim.get("p_operator") or "="),
                location=location,
            )
            if hit is not None:
                findings.append(hit)
        elif kind == "mean_sd":
            if not _has_integer_scale_evidence(str(claim.get("snippet") or "")):
                continue
            n_val = claim.get("n")
            if not isinstance(n_val, int) or isinstance(n_val, bool) or n_val <= 0:
                continue
            mean_raw = str(claim["mean_raw"])
            sd_raw = str(claim["sd_raw"])
            grim_hit = check_grim(mean_raw, n_val, location=location, n_explicit=True)
            if grim_hit is not None:
                findings.append(grim_hit)
            grimmer_hit = check_grimmer(
                mean_raw,
                sd_raw,
                n_val,
                location=location,
                n_explicit=True,
            )
            if grimmer_hit is not None:
                findings.append(grimmer_hit)
    return findings


def _table_row_context(table: PaperTable, row_idx: int | None) -> list[str]:
    parts = [table.caption]
    if row_idx is None or row_idx < 0 or row_idx >= len(table.rows):
        return parts
    row = table.rows[row_idx]
    if row:
        parts.append(row[0])
    if row_idx > 0:
        prev = table.rows[row_idx - 1]
        non_empty = [cell.strip() for cell in prev if cell.strip()]
        if len(non_empty) > 1 and len(set(non_empty)) == 1:
            parts.append(non_empty[0])
    return parts


def _audit_table_grim(tables: tuple[PaperTable, ...]) -> list[Finding]:
    findings: list[Finding] = []
    grouped: dict[tuple[str, str], list[tuple[PaperTable, dict[str, Any]]]] = {}
    for table in tables:
        for triple in extract_table_grim_triples(table):
            column_key = str(triple["location"]).rsplit(":row", 1)[0]
            grouped.setdefault((table.table_id, column_key), []).append((table, triple))

    for items in grouped.values():
        evaluated: list[tuple[PaperTable, dict[str, Any], Finding | None]] = []
        for table, triple in items:
            hit = check_grim(
                str(triple["mean"]),
                int(triple["n"]),
                location=str(triple["location"]),
                n_explicit=True,
            )
            evaluated.append((table, triple, hit))
        consistent = sum(1 for _, _, hit in evaluated if hit is None)
        impossible = len(evaluated) - consistent
        column_confirms = (
            len(evaluated) >= 3 and consistent >= 2 and consistent > impossible
        )
        for table, triple, grim_hit in evaluated:
            row_match = _ROW_INDEX_RE.search(str(triple["location"]))
            row_idx = int(row_match.group(1)) - 1 if row_match else None
            keyword_confirms = any(
                _has_integer_scale_evidence(part)
                for part in _table_row_context(table, row_idx)
            )
            if not (column_confirms or keyword_confirms):
                continue
            if grim_hit is not None:
                findings.append(grim_hit)
            grimmer_hit = check_grimmer(
                str(triple["mean"]),
                str(triple["sd"]),
                int(triple["n"]),
                location=str(triple["location"]),
                n_explicit=True,
            )
            if grimmer_hit is not None:
                findings.append(grimmer_hit)
    return findings


_ANOMALY_CLASSES = {
    "GRIM": "numeric_impossibility",
    "GRIM_PCT": "numeric_impossibility",
    "GRIMMER": "numeric_impossibility",
    "STATCHECK": "numeric_impossibility",
    "PRNG_SEED": "synthetic_sequence",
    "DUPLICATE_BLOCK": "duplicated_data",
    "IMAGE_FORENSICS": "image_duplication",
    "CITATIONS": "citation_integrity",
}


def _anomaly_class(detector: str) -> str:
    return _ANOMALY_CLASSES.get(detector, detector.lower())


def _apply_corroboration(
    findings: list[Finding],
    *,
    require_corroboration: bool,
) -> list[Finding]:
    """Downgrade verified findings to review unless >= 2 independent anomaly classes agree."""
    verified_classes = {
        _anomaly_class(f.detector)
        for f in findings
        if f.tier == ConfidenceTier.VERIFIED_ANOMALY
    }
    if not require_corroboration or len(verified_classes) >= 2:
        return findings
    return [
        dataclasses.replace(f, tier=ConfidenceTier.NEEDS_HUMAN_REVIEW, public_eligible=False)
        if f.tier == ConfidenceTier.VERIFIED_ANOMALY
        else f
        for f in findings
    ]


def _corroboration_metadata(findings: list[Finding]) -> list[dict[str, Any]]:
    """Attach independent anomaly-class corroboration metadata to each finding."""
    verified_classes = sorted(
        {
            _anomaly_class(f.detector)
            for f in findings
            if f.tier == ConfidenceTier.VERIFIED_ANOMALY
        }
    )
    metadata: list[dict[str, Any]] = []
    for finding in findings:
        clazz = _anomaly_class(finding.detector)
        if finding.tier == ConfidenceTier.VERIFIED_ANOMALY:
            corroborated = len(verified_classes) >= 2
        else:
            corroborated = any(item != clazz for item in verified_classes)
        metadata.append(
            {
                "evidence_class": clazz,
                "supported_classes": list(verified_classes),
                "corroboration_count": len(verified_classes),
                "corroborated": corroborated,
            }
        )
    return metadata


def audit_paper_from_epmc_record(
    record: dict[str, Any],
    cache: ContentCache,
    out_dir: Path,
    *,
    render_card: bool = False,
    max_citations: int = 25,
    check_suppl: bool = True,
    include_review: bool = False,
    full_seeds: bool = False,
    check_images: bool = False,
    require_corroboration: bool = False,
    seed_max: int | None = None,
) -> dict[str, Any]:
    """Audit a single Europe PMC record across JATS full text, suppl tables, images, and citations."""
    out_root = Path(out_dir)
    doi = str(record.get("doi") or "").strip()
    pmcid = str(record.get("pmcid") or "").strip()
    title = str(record.get("title") or "").strip()
    journal, year = _extract_journal_and_year(record)
    authors = _extract_authors(record)
    abstract = str(record.get("abstractText") or "").strip()
    warnings: list[str] = []

    retraction_notices = _check_retraction_gate(doi, cache, warnings)
    if retraction_notices:
        return _already_retracted_result(
            doi=doi,
            pmcid=pmcid,
            title=title,
            retraction_notices=retraction_notices,
            warnings=warnings,
        )

    jats_tables: tuple[PaperTable, ...] = ()
    citations: tuple[CitationRecord, ...] = ()
    stat_claims: list[dict[str, Any]] = []
    suppl_hrefs: tuple[str, ...] = ()
    paper_text = abstract
    source_urls: list[str] = []

    if pmcid:
        in_epmc = str(record.get("inEPMC") or "").upper() == "Y"
        fetched = _fetch_fulltext_with_fallback(
            pmcid,
            in_epmc=in_epmc,
            cache=cache,
            warnings=warnings,
        )
        if fetched is not None:
            xml_bytes, xml_sha, xml_url = fetched
            source_urls.append(xml_url)
            xml_text = xml_bytes.decode("utf-8", errors="replace")
            if not doi or not title or not journal or year is None:
                jats_meta = extract_jats_metadata(xml_bytes)
                if not doi and jats_meta["doi"]:
                    doi = str(jats_meta["doi"])
                    retraction_notices = _check_retraction_gate(doi, cache, warnings)
                    if retraction_notices:
                        if not title and jats_meta["title"]:
                            title = str(jats_meta["title"])
                        return _already_retracted_result(
                            doi=doi,
                            pmcid=pmcid,
                            title=title,
                            retraction_notices=retraction_notices,
                            warnings=warnings,
                        )
                if not title and jats_meta["title"]:
                    title = str(jats_meta["title"])
                if not journal and jats_meta["journal"]:
                    journal = str(jats_meta["journal"])
                if year is None and jats_meta["year"] is not None:
                    year = int(jats_meta["year"])
            jats_tables = extract_jats_tables(
                xml_bytes,
                source_file=f"{pmcid}_fullText.xml",
                source_sha256=xml_sha,
            )
            citations = extract_jats_citations(xml_bytes)
            suppl_hrefs = extract_suppl_hrefs(xml_bytes)
            stat_claims = extract_jats_stat_claims(xml_text)
            plain = extract_jats_plain_text(xml_text)
            if plain:
                paper_text = plain

    suppl_tables: tuple[PaperTable, ...] = ()
    suppl_pdf_texts: list[tuple[str, list[str]]] = []
    images: tuple[PaperImage, ...] = ()
    if check_suppl and pmcid and str(record.get("hasSuppl") or "").upper() == "Y":
        encoded = urllib.parse.quote(pmcid, safe="")
        source_urls.append(f"{_EPMC_REST_BASE}/{encoded}/supplementaryFiles?includeInlineImage=n")
        suppl_tables, suppl_pdf_texts, images = _fetch_suppl_archive(
            pmcid, cache, warnings, want_images=check_images
        )
    need_direct_tables = (
        check_suppl and not suppl_tables and not suppl_pdf_texts and bool(suppl_hrefs)
    )
    need_direct_images = check_images and not images and bool(suppl_hrefs)
    if need_direct_tables or need_direct_images:
        with tempfile.TemporaryDirectory() as tmp_dir:
            d_tables, d_pdf_texts, d_images, d_urls, d_warnings = fetch_direct_suppl_bundle(
                cache,
                doi,
                suppl_hrefs,
                Path(tmp_dir),
                want_tables=need_direct_tables,
                want_images=need_direct_images,
            )
        if need_direct_tables:
            suppl_tables = d_tables
            suppl_pdf_texts = d_pdf_texts
        if need_direct_images:
            images = d_images
        source_urls.extend(d_urls)
        warnings.extend(d_warnings)
    for pdf_name, pdf_pages in suppl_pdf_texts:
        for page_num, page_text in enumerate(pdf_pages, start=1):
            stat_claims.extend(
                extract_stat_claims_from_text(
                    page_text,
                    location_prefix=f"PDF {pdf_name}:p{page_num}:",
                )
            )

    all_tables = jats_tables + suppl_tables
    findings: list[Finding] = []
    if seed_max is not None:
        seed_override = default_seed_bank(compact=not full_seeds, seed_max=seed_max)
    elif full_seeds:
        seed_override = default_seed_bank(compact=False)
    else:
        seed_override = None
    for table in all_tables:
        findings.extend(
            detect_prng_in_table(table, paper_text=paper_text, seeds=seed_override)
        )
    if all_tables:
        findings.extend(detect_duplicate_blocks(all_tables))
    if images:
        findings.extend(detect_image_anomalies(images))
    pdf_tables = tuple(t for t in suppl_tables if t.source_file.lower().endswith(".pdf"))
    findings.extend(_audit_table_grim(jats_tables + pdf_tables))
    findings.extend(_audit_stat_claims(stat_claims))
    findings.extend(
        _audit_citations(
            citations,
            cache,
            max_citations,
            paper_title=title,
            paper_journal=journal,
            paper_abstract=abstract,
        )
    )
    findings = _apply_corroboration(findings, require_corroboration=require_corroboration)
    corroboration_meta = _corroboration_metadata(findings)
    verified_classes = sorted(
        {
            _anomaly_class(f.detector)
            for f in findings
            if f.tier == ConfidenceTier.VERIFIED_ANOMALY
        }
    )

    paper_doc = PaperDocument(
        doi=doi or pmcid or "unknown",
        title=title or doi or pmcid or "Untitled",
        journal=journal,
        year=year,
        authors=authors,
        abstract=abstract,
        full_text=paper_text,
        tables=all_tables,
        citations=citations,
        source_urls=tuple(source_urls),
    )

    allowed_tiers = {ConfidenceTier.VERIFIED_ANOMALY}
    if include_review:
        allowed_tiers.add(ConfidenceTier.NEEDS_HUMAN_REVIEW)

    packs: list[str] = []
    finding_pack_names = [""] * len(findings)
    finding_ids = [
        compute_finding_id(
            paper_doc.doi, finding.detector, finding.location, finding.proof
        )
        for finding in findings
    ]
    for idx, finding in enumerate(findings):
        if finding.tier not in allowed_tiers:
            continue
        pack_dir = write_evidence_pack(out_root, paper_doc, finding)
        try:
            draft_thread_for_pack(pack_dir)
        except ValueError as exc:
            warnings.append(f"X thread draft skipped for {pack_dir.name}: {exc}")
        if render_card:
            render_evidence_card(pack_dir)
        packs.append(str(pack_dir))
        finding_pack_names[idx] = pack_dir.name

    return {
        "doi": doi,
        "pmcid": pmcid,
        "title": title,
        "journal": journal,
        "year": year,
        "status": "audited",
        "retraction_notices": [],
        "tables_count": len(all_tables),
        "images_count": len(images),
        "citations_count": len(citations),
        "stat_claims_count": len(stat_claims),
        "findings_count": len(findings),
        "verified_count": sum(1 for f in findings if f.tier == ConfidenceTier.VERIFIED_ANOMALY),
        "review_count": sum(1 for f in findings if f.tier == ConfidenceTier.NEEDS_HUMAN_REVIEW),
        "corroboration": {
            "verified_classes": verified_classes,
            "independent_classes_count": len(verified_classes),
            "corroborated": len(verified_classes) >= 2,
        },
        "findings": [
            {
                "finding_id": fid,
                "detector": f.detector,
                "code": f.code,
                "tier": f.tier.value,
                "location": f.location,
                "summary": f.summary,
                "public_eligible": f.public_eligible,
                "pack": pack_name,
                **meta,
            }
            for f, meta, fid, pack_name in zip(
                findings, corroboration_meta, finding_ids, finding_pack_names
            )
        ],
        "packs": packs,
        "warnings": warnings,
    }


def _looks_like_epmc_query(query: str) -> bool:
    stripped = query.strip()
    if not stripped:
        return True
    upper = stripped.upper()
    return any(token in upper for token in _EPMC_QUERY_TOKENS)


def _resolve_ncbi_term(query: str) -> str:
    if _looks_like_epmc_query(query):
        return _DEFAULT_NCBI_TERM
    return query.strip()


def _ncbi_stub_record(pmcid: str) -> dict[str, Any]:
    return {
        "doi": "",
        "pmcid": pmcid,
        "title": "",
        "journalTitle": "",
        "pubYear": None,
        "inEPMC": "N",
        "hasSuppl": "N",
    }


def _discover_ncbi_records(
    cache: ContentCache,
    query: str,
    limit: int,
) -> tuple[list[dict[str, Any]], str, str]:
    term = _resolve_ncbi_term(query)
    window = max(limit, _DISCOVERY_WINDOW)
    pmcids, search_sha256 = search_ncbi_pmc(cache, term, retmax=window)
    return [_ncbi_stub_record(pid) for pid in pmcids], search_sha256, "ncbi"


def _discover_records(
    cache: ContentCache,
    query: str,
    *,
    limit: int,
    source: str,
) -> tuple[list[dict[str, Any]], str, str]:
    norm_source = source.strip().lower()
    if norm_source not in _VALID_SWEEP_SOURCES:
        raise ValueError(
            f"Unsupported sweep source: {source!r}\n"
            "Why: source must be one of auto, ncbi, openalex, epmc.\n"
            "Fix: Pass --source with a valid option."
        )
    window = max(limit, _DISCOVERY_WINDOW)
    if norm_source == "epmc":
        records, search_sha256 = search_europe_pmc(cache, query, page_size=window)
        return records, search_sha256, "epmc"
    if norm_source == "ncbi":
        return _discover_ncbi_records(cache, query, limit)
    if norm_source == "openalex":
        oa_query = "" if _looks_like_epmc_query(query) else query.strip()
        raw_records, search_sha256 = search_openalex_oa(
            cache,
            per_page=window,
            search_query=oa_query,
        )
        filtered = [
            rec
            for rec in raw_records
            if str(rec.get("doi") or "").strip() or str(rec.get("pmcid") or "").strip()
        ]
        return filtered, search_sha256, "openalex"

    auto_errors: tuple[type[BaseException], ...] = (
        (urllib.error.URLError, TimeoutError, FileNotFoundError)
        if cache.offline
        else (urllib.error.URLError, TimeoutError)
    )
    try:
        records, search_sha256 = search_europe_pmc(cache, query, page_size=window)
        return records, search_sha256, "epmc"
    except auto_errors as exc:
        _close_http_error(exc)
        return _discover_ncbi_records(cache, query, limit)


def _process_audit_payload(
    payload: tuple[dict[str, Any], str, str, bool, str, dict[str, Any]],
) -> dict[str, Any]:
    """Module-level picklable worker for ProcessPoolExecutor."""
    record, out_dir_str, cache_dir_str, offline, contact_email, options = payload
    cache = ContentCache(
        Path(cache_dir_str),
        contact_email=contact_email,
        offline=offline,
    )
    return audit_paper_from_epmc_record(record, cache, Path(out_dir_str), **options)


def record_sweep_history(
    paper_results: list[dict[str, Any]], history_path: Path
) -> int:
    """Append audited-paper findings to the verdict history ledger; returns entries written."""
    from litmus.history import AuditHistory, build_history_entry

    timeline = []
    for res in paper_results:
        if res.get("status") != "audited":
            continue
        for finding in res.get("findings", []):
            timeline.append(
                build_history_entry(
                    finding_id=str(finding.get("finding_id") or ""),
                    doi=str(res.get("doi") or ""),
                    title=str(res.get("title") or ""),
                    journal=str(res.get("journal") or ""),
                    year=res.get("year"),
                    detector=str(finding.get("detector") or ""),
                    code=str(finding.get("code") or ""),
                    tier=str(finding.get("tier") or ""),
                    location=str(finding.get("location") or ""),
                    summary=str(finding.get("summary") or ""),
                    pack=str(finding.get("pack") or ""),
                )
            )
    AuditHistory(Path(history_path)).append_entries(
        [json.dumps(entry, ensure_ascii=False) for entry in timeline]
    )
    return len(timeline)


def run_sweep(
    query: str,
    *,
    limit: int = 10,
    cache_dir: Path,
    out_dir: Path,
    contact_email: str = "research@aegeanworks.studio",
    offline: bool = False,
    render_card: bool = False,
    fetcher: FetchFn | None = None,
    max_citations: int = 25,
    check_suppl: bool = True,
    include_review: bool = False,
    source: str = "auto",
    full_seeds: bool = False,
    workers: int = 1,
    cache: ContentCache | None = None,
    executor: str = "thread",
    check_images: bool = False,
    require_corroboration: bool = False,
    seed_max: int | None = None,
    resume: bool = False,
    state_path: Path | None = None,
    progress_cb: ProgressCallback | None = None,
    history_path: Path | None = None,
) -> dict[str, Any]:
    """Search open-access literature and audit matching papers with optional concurrency/resume."""
    worker_count = normalize_workers(workers)
    executor_name = normalize_executor(executor)
    normalized_seed_max = normalize_seed_max(seed_max)
    active_cache = cache or ContentCache(
        Path(cache_dir),
        contact_email=contact_email,
        offline=offline,
        fetcher=fetcher,
    )
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    records, search_sha256, active_source = _discover_records(
        active_cache,
        query,
        limit=limit,
        source=source,
    )
    selected = records[: max(0, limit)]
    options: dict[str, Any] = {
        "render_card": render_card,
        "max_citations": max_citations,
        "check_suppl": check_suppl,
        "include_review": include_review,
        "full_seeds": full_seeds,
        "check_images": check_images,
        "require_corroboration": require_corroboration,
        "seed_max": normalized_seed_max,
    }

    def _audit_record(record: dict[str, Any]) -> dict[str, Any]:
        return audit_paper_from_epmc_record(
            record,
            active_cache,
            out_root,
            **options,
        )

    paper_results, resumed_count = run_paper_audits(
        selected,
        _audit_record,
        query=query,
        source=active_source,
        out_dir=out_root,
        cache_dir=Path(cache_dir),
        offline=offline,
        contact_email=contact_email,
        options=options,
        workers=worker_count,
        executor=executor_name,
        fetcher_provided=fetcher is not None,
        shared_cache=cache,
        process_fn=_process_audit_payload,
        resume=resume,
        state_path=state_path,
        progress_cb=progress_cb,
    )

    history_entries = 0
    if history_path is not None:
        history_entries = record_sweep_history(paper_results, Path(history_path))

    all_packs = [p for res in paper_results for p in res["packs"]]
    verified_findings = [
        {"doi": res["doi"], "pmcid": res["pmcid"], **finding}
        for res in paper_results
        for finding in res["findings"]
        if finding["tier"] == ConfidenceTier.VERIFIED_ANOMALY.value
    ]
    return {
        "query": query,
        "source": active_source,
        "search_sha256": search_sha256,
        "papers_queried": len(selected),
        "papers_audited": sum(1 for r in paper_results if r["status"] == "audited"),
        "papers_already_retracted": sum(
            1 for r in paper_results if r["status"] == "already_retracted"
        ),
        "total_findings": sum(r["findings_count"] for r in paper_results),
        "verified_findings_count": len(verified_findings),
        "verified_findings": verified_findings,
        "workers": worker_count,
        "executor": executor_name,
        "resumed_papers": resumed_count,
        "history_entries": history_entries,
        "packs": all_packs,
        "papers": paper_results,
    }


_BATCH_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_job_id(raw_id: str, index: int) -> str:
    sanitized = _BATCH_ID_RE.sub("_", raw_id.strip()).strip("._")
    return sanitized or f"job-{index}"


def _normalize_batch_jobs(jobs: Any) -> list[dict[str, Any]]:
    raw_jobs = jobs.get("jobs") if isinstance(jobs, dict) else jobs
    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise ValueError(
            "Batch manifest has no jobs list\n"
            "Why: a batch manifest must contain a non-empty 'jobs' array.\n"
            'Fix: create a manifest such as {"jobs": [{"id": "plos", "query": "PLoS One[journal]"}]}.'
        )
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, job in enumerate(raw_jobs, start=1):
        if not isinstance(job, dict):
            raise ValueError(
                f"Batch job #{index} is not an object\n"
                "Why: every job entry must be a JSON object with an id and a query.\n"
                f"Fix: replace job #{index} with an object such as {{\"id\": \"job-{index}\", \"query\": \"...\"}}."
            )
        query = str(job.get("query") or "").strip()
        if not query:
            raise ValueError(
                f"Batch job #{index} is missing a query\n"
                "Why: every batch job needs a non-empty search query.\n"
                f"Fix: add a 'query' field to job #{index}."
            )
        raw_id = str(job.get("id") or f"job-{index}")
        job_id = _safe_job_id(raw_id, index)
        if job_id in seen_ids:
            raise ValueError(
                f"Duplicate batch job id: {job_id}\n"
                "Why: job ids name output subdirectories and must be unique.\n"
                "Fix: give every job a distinct 'id'."
            )
        seen_ids.add(job_id)
        normalized.append({"id": job_id, "query": query, "options": job})
    return normalized


def _job_int_option(job: dict[str, Any], key: str, default: int) -> int:
    raw = job.get(key, default)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(
            f"Batch job {job.get('id')!r} has invalid {key}={raw!r}\n"
            "Why: numeric job options must be integers.\n"
            f"Fix: set '{key}' to an integer in the manifest."
        )
    return raw


def _job_seed_max_option(job: dict[str, Any], default: int | None) -> int | None:
    raw = job.get("seed_max", default)
    return normalize_seed_max(raw)


def run_batch(
    jobs: list[dict[str, Any]] | dict[str, Any],
    *,
    cache_dir: Path,
    out_dir: Path,
    workers: int = 4,
    contact_email: str = "research@aegeanworks.studio",
    offline: bool = False,
    render_card: bool = False,
    fetcher: FetchFn | None = None,
    max_citations: int = 25,
    check_suppl: bool = True,
    include_review: bool = False,
    source: str = "auto",
    full_seeds: bool = False,
    executor: str = "thread",
    check_images: bool = False,
    require_corroboration: bool = False,
    seed_max: int | None = None,
    resume: bool = False,
    progress_cb: ProgressCallback | None = None,
    history_dir: Path | None = None,
) -> dict[str, Any]:
    """Run multiple independent sweep queries concurrently in isolated output subdirectories."""
    worker_count = normalize_workers(workers)
    default_executor = normalize_executor(executor)
    normalize_seed_max(seed_max)
    normalized = _normalize_batch_jobs(jobs)
    cache_path = Path(cache_dir)
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    shared_cache = ContentCache(
        cache_path,
        contact_email=contact_email,
        offline=offline,
        fetcher=fetcher,
    )

    def _run_job(entry: dict[str, Any]) -> dict[str, Any]:
        job_id = entry["id"]
        options = entry["options"]
        job_out = out_root / job_id
        try:
            job_limit = _job_int_option(options, "limit", 10)
            job_max_citations = _job_int_option(options, "max_citations", max_citations)
            job_workers = _job_int_option(options, "workers", 1)
            job_source = str(options.get("source", source))
            job_executor = str(options.get("executor", default_executor))
            job_render_card = bool(options.get("render_card", render_card))
            job_check_suppl = bool(options.get("check_suppl", check_suppl))
            job_check_images = bool(options.get("check_images", check_images))
            job_include_review = bool(options.get("include_review", include_review))
            job_full_seeds = bool(options.get("full_seeds", full_seeds))
            job_require_corroboration = bool(
                options.get("require_corroboration", require_corroboration)
            )
            job_seed_max = _job_seed_max_option(options, seed_max)
            job_resume = bool(options.get("resume", resume))
            raw_history = options.get("history")
            if raw_history is not None:
                if not isinstance(raw_history, str) or not raw_history.strip():
                    raise ValueError(
                        f"Batch job {job_id!r} has invalid history={raw_history!r}\n"
                        "Why: a job-level history path must be a non-empty string.\n"
                        "Fix: set 'history' to a file path such as 'findings/job.jsonl'."
                    )
                job_history: Path | None = Path(raw_history)
            elif history_dir is not None:
                job_history = Path(history_dir) / f"{job_id}.litmus_history.jsonl"
            else:
                job_history = None

            def _job_progress(event: dict[str, Any]) -> None:
                if progress_cb is not None:
                    progress_cb({"job_id": job_id, **event})

            job_cache = (
                shared_cache if normalize_executor(job_executor) == "thread" else None
            )
            summary = run_sweep(
                entry["query"],
                limit=job_limit,
                cache_dir=cache_path,
                out_dir=job_out,
                contact_email=contact_email,
                offline=offline,
                render_card=job_render_card,
                fetcher=fetcher,
                max_citations=job_max_citations,
                check_suppl=job_check_suppl,
                include_review=job_include_review,
                source=job_source,
                full_seeds=job_full_seeds,
                workers=job_workers,
                cache=job_cache,
                executor=job_executor,
                check_images=job_check_images,
                require_corroboration=job_require_corroboration,
                seed_max=job_seed_max,
                resume=job_resume,
                progress_cb=_job_progress if progress_cb is not None else None,
                history_path=job_history,
            )
        except Exception as exc:
            return {
                "job_id": job_id,
                "query": entry["query"],
                "out_dir": str(job_out),
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
                "summary": None,
                "history_path": None,
            }
        return {
            "job_id": job_id,
            "query": entry["query"],
            "out_dir": str(job_out),
            "status": "ok",
            "error": None,
            "summary": summary,
            "history_path": str(job_history) if job_history is not None else None,
        }

    if worker_count <= 1 or len(normalized) <= 1:
        results = [_run_job(entry) for entry in normalized]
    else:
        with ThreadPoolExecutor(
            max_workers=min(worker_count, len(normalized)),
            thread_name_prefix="litmus-batch",
        ) as pool:
            results = list(pool.map(_run_job, normalized))

    return {
        "jobs_total": len(results),
        "jobs_ok": sum(1 for item in results if item["status"] == "ok"),
        "jobs_failed": sum(1 for item in results if item["status"] == "failed"),
        "workers": worker_count,
        "executor": default_executor,
        "jobs": results,
    }
