"""End-to-end Europe PMC open-access forensic sweep engine."""

from __future__ import annotations

import json
import tempfile
import urllib.error
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any

from litmus.detectors import (
    check_grim,
    check_grimmer,
    check_test_statistic,
    detect_duplicate_blocks,
    detect_prng_in_table,
)
from litmus.detectors.citations import evaluate_citation
from litmus.evidence import write_evidence_pack
from litmus.ingest import (
    ContentCache,
    FetchFn,
    extract_crossref_retractions,
    extract_tables_from_suppl_zip,
    fetch_crossref_work,
    fetch_openalex_work,
    search_europe_pmc,
)
from litmus.jats import (
    extract_jats_citations,
    extract_jats_plain_text,
    extract_jats_stat_claims,
    extract_jats_tables,
)
from litmus.models import CitationRecord, ConfidenceTier, Finding, PaperDocument, PaperTable
from litmus.render import render_evidence_card
from litmus.xthreads import draft_thread_for_pack

_EPMC_REST_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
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


def _fetch_epmc_fulltext(
    pmcid: str,
    cache: ContentCache,
    warnings: list[str],
) -> tuple[bytes, str] | None:
    encoded = urllib.parse.quote(pmcid, safe="")
    url = f"{_EPMC_REST_BASE}/{encoded}/fullTextXML"
    try:
        resp = cache.fetch(url)
    except _NETWORK_OR_PARSE_ERRORS as exc:
        _close_http_error(exc)
        warnings.append(f"fullTextXML fetch failed for {pmcid}: {exc}")
        return None
    return resp.body, resp.sha256


def _fetch_suppl_tables(
    pmcid: str,
    cache: ContentCache,
    warnings: list[str],
) -> tuple[PaperTable, ...]:
    encoded = urllib.parse.quote(pmcid, safe="")
    url = f"{_EPMC_REST_BASE}/{encoded}/supplementaryFiles?includeInlineImage=n"
    try:
        resp = cache.fetch(url)
        with tempfile.TemporaryDirectory() as tmp_dir:
            return extract_tables_from_suppl_zip(resp.body, Path(tmp_dir))
    except _SUPPL_ERRORS as exc:
        _close_http_error(exc)
        warnings.append(f"Supplementary ZIP skipped for {pmcid}: {exc}")
        return ()


def _audit_citations(
    citations: tuple[CitationRecord, ...],
    cache: ContentCache,
    max_citations: int,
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


def audit_paper_from_epmc_record(
    record: dict[str, Any],
    cache: ContentCache,
    out_dir: Path,
    *,
    render_card: bool = False,
    max_citations: int = 25,
    check_suppl: bool = True,
    include_review: bool = False,
) -> dict[str, Any]:
    """Audit a single Europe PMC record across JATS full text, suppl tables, and citations."""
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
        return {
            "doi": doi,
            "pmcid": pmcid,
            "title": title,
            "status": "already_retracted",
            "retraction_notices": retraction_notices,
            "tables_count": 0,
            "citations_count": 0,
            "stat_claims_count": 0,
            "findings_count": 0,
            "verified_count": 0,
            "review_count": 0,
            "findings": [],
            "packs": [],
            "warnings": warnings,
        }

    jats_tables: tuple[PaperTable, ...] = ()
    citations: tuple[CitationRecord, ...] = ()
    stat_claims: list[dict[str, Any]] = []
    paper_text = abstract
    source_urls: list[str] = []

    if pmcid and str(record.get("inEPMC") or "").upper() == "Y":
        encoded = urllib.parse.quote(pmcid, safe="")
        source_urls.append(f"{_EPMC_REST_BASE}/{encoded}/fullTextXML")
        fetched = _fetch_epmc_fulltext(pmcid, cache, warnings)
        if fetched is not None:
            xml_bytes, xml_sha = fetched
            xml_text = xml_bytes.decode("utf-8", errors="replace")
            jats_tables = extract_jats_tables(
                xml_bytes,
                source_file=f"{pmcid}_fullText.xml",
                source_sha256=xml_sha,
            )
            citations = extract_jats_citations(xml_bytes)
            stat_claims = extract_jats_stat_claims(xml_text)
            plain = extract_jats_plain_text(xml_text)
            if plain:
                paper_text = plain

    suppl_tables: tuple[PaperTable, ...] = ()
    if check_suppl and pmcid and str(record.get("hasSuppl") or "").upper() == "Y":
        encoded = urllib.parse.quote(pmcid, safe="")
        source_urls.append(f"{_EPMC_REST_BASE}/{encoded}/supplementaryFiles?includeInlineImage=n")
        suppl_tables = _fetch_suppl_tables(pmcid, cache, warnings)

    all_tables = jats_tables + suppl_tables
    findings: list[Finding] = []
    for table in all_tables:
        findings.extend(detect_prng_in_table(table, paper_text=paper_text))
    if all_tables:
        findings.extend(detect_duplicate_blocks(all_tables))
    findings.extend(_audit_stat_claims(stat_claims))
    findings.extend(_audit_citations(citations, cache, max_citations))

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
    for finding in findings:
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

    return {
        "doi": doi,
        "pmcid": pmcid,
        "title": title,
        "status": "audited",
        "retraction_notices": [],
        "tables_count": len(all_tables),
        "citations_count": len(citations),
        "stat_claims_count": len(stat_claims),
        "findings_count": len(findings),
        "verified_count": sum(1 for f in findings if f.tier == ConfidenceTier.VERIFIED_ANOMALY),
        "review_count": sum(1 for f in findings if f.tier == ConfidenceTier.NEEDS_HUMAN_REVIEW),
        "findings": [
            {
                "detector": f.detector,
                "code": f.code,
                "tier": f.tier.value,
                "location": f.location,
                "summary": f.summary,
                "public_eligible": f.public_eligible,
            }
            for f in findings
        ],
        "packs": packs,
        "warnings": warnings,
    }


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
) -> dict[str, Any]:
    """Search Europe PMC and run full forensic audits across matching open-access papers."""
    cache = ContentCache(
        Path(cache_dir),
        contact_email=contact_email,
        offline=offline,
        fetcher=fetcher,
    )
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    records, search_sha256 = search_europe_pmc(cache, query, page_size=limit)
    selected = records[: max(0, limit)]

    paper_results: list[dict[str, Any]] = []
    for record in selected:
        paper_results.append(
            audit_paper_from_epmc_record(
                record,
                cache,
                out_root,
                render_card=render_card,
                max_citations=max_citations,
                check_suppl=check_suppl,
                include_review=include_review,
            )
        )

    all_packs = [p for res in paper_results for p in res["packs"]]
    verified_findings = [
        {"doi": res["doi"], "pmcid": res["pmcid"], **finding}
        for res in paper_results
        for finding in res["findings"]
        if finding["tier"] == ConfidenceTier.VERIFIED_ANOMALY.value
    ]
    return {
        "query": query,
        "search_sha256": search_sha256,
        "papers_queried": len(selected),
        "papers_audited": sum(1 for r in paper_results if r["status"] == "audited"),
        "papers_already_retracted": sum(
            1 for r in paper_results if r["status"] == "already_retracted"
        ),
        "total_findings": sum(r["findings_count"] for r in paper_results),
        "verified_findings_count": len(verified_findings),
        "verified_findings": verified_findings,
        "packs": all_packs,
        "papers": paper_results,
    }
