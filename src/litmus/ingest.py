"""Zero-key open-access ingestion (Europe PMC, Crossref, OpenAlex) with SHA-256 disk cache."""

from __future__ import annotations

import gzip
import io
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from litmus import __version__
from litmus.detectors.images import build_paper_image
from litmus.io_utils import canonical_json_dumps, sha256_bytes, write_atomic, write_atomic_text
from litmus.models import PaperImage, PaperTable
from litmus.parse import extract_pdf_pages, load_pdf_tables, load_tables_from_path

FetchFn = Callable[[str, dict[str, str], float], bytes]
_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_PMCID_RE = re.compile(r"(PMC\d+)", re.IGNORECASE)
_PLOS_SUPPL_RE = re.compile(r"^(p[a-z]{3})\.(\d+)\.(s\d+)\.[A-Za-z0-9]+$", re.IGNORECASE)
_SPRINGER_SUPPL_RE = re.compile(r"_MOESM\d+_ESM\.[A-Za-z0-9]+$", re.IGNORECASE)
_TABULAR_SUPPL_SUFFIXES = frozenset({".csv", ".tsv", ".xlsx", ".xls", ".docx", ".pdf"})
_IMAGE_SUPPL_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif"})
_DIRECT_SUPPL_SUFFIXES = _TABULAR_SUPPL_SUFFIXES | _IMAGE_SUPPL_SUFFIXES | {".zip"}
_SUPPL_PARSE_ERRORS = (OSError, ValueError, zipfile.BadZipFile, EOFError, ET.ParseError)
_PLOS_JOURNAL_SLUGS = {
    "pone": "plosone",
    "pbio": "plosbiology",
    "pgen": "plosgenetics",
    "pcbi": "ploscompbiol",
    "ppat": "plospathogens",
    "pmed": "plosmedicine",
    "pntd": "plosntds",
    "pdig": "plosdigitalhealth",
    "pwat": "ploswater",
    "pclm": "plosclimate",
}


@dataclass(frozen=True)
class CachedResponse:
    """Content-addressed HTTP response artifact."""

    url: str
    sha256: str
    body: bytes
    from_cache: bool


_HOST_MIN_INTERVALS = {
    "eutils.ncbi.nlm.nih.gov": 0.34,
    "www.ebi.ac.uk": 0.1,
    "api.crossref.org": 0.05,
    "api.openalex.org": 0.05,
    "journals.plos.org": 0.1,
    "static-content.springer.com": 0.1,
}


class _HostThrottle:
    """Thread-safe per-host request scheduler that spaces concurrent HTTP calls."""

    def __init__(self, intervals: dict[str, float] | None = None) -> None:
        self._intervals = dict(_HOST_MIN_INTERVALS if intervals is None else intervals)
        self._lock = threading.Lock()
        self._next_slot: dict[str, float] = {}

    def wait(self, host: str) -> None:
        interval = self._intervals.get(host, 0.0)
        if interval <= 0.0:
            return
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot.get(host, 0.0))
            self._next_slot[host] = slot + interval
        delay = slot - now
        if delay > 0.0:
            time.sleep(delay)


_HOST_THROTTLE = _HostThrottle()


def default_http_fetch(
    url: str,
    headers: dict[str, str],
    timeout: float = 30.0,
    *,
    max_retries: int = 3,
) -> bytes:
    """Fetch URL with stdlib urllib, explicit timeout, gzip support, and retryable error backoff."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    host = urllib.parse.urlsplit(url).netloc.lower()
    for attempt in range(max_retries + 1):
        _HOST_THROTTLE.wait(host)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                raw = resp.read()
                encoding = resp.headers.get("Content-Encoding", "").lower()
                if encoding == "gzip":
                    return gzip.decompress(raw)
                return raw
        except urllib.error.HTTPError as exc:
            if exc.code not in _RETRYABLE_STATUSES or attempt >= max_retries:
                raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            delay = float(retry_after) if retry_after and retry_after.isdigit() else (1.0 * (2**attempt))
            exc.close()
            time.sleep(min(delay, 10.0))
        except (urllib.error.URLError, TimeoutError):
            if attempt >= max_retries:
                raise
            time.sleep(min(1.0 * (2**attempt), 10.0))
    raise RuntimeError(f"Exhausted HTTP retries for {url}")


class ContentCache:
    """SHA-256 content-addressed cache supporting concurrent and 100% offline re-runs."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        contact_email: str = "research@aegeanworks.studio",
        offline: bool = False,
        fetcher: FetchFn | None = None,
    ) -> None:
        self.cache_dir = cache_dir
        self.contact_email = contact_email
        self.offline = offline
        self._fetcher = fetcher or default_http_fetch
        self._inflight_lock = threading.Lock()
        self._inflight: dict[str, list[Any]] = {}

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": (
                f"litmus/{__version__} "
                f"(+https://github.com/AegeanWorks/litmus; mailto:{self.contact_email})"
            ),
            "Accept": "application/json, application/xml, */*",
            "Accept-Encoding": "gzip",
        }

    def _url_index_path(self, url: str) -> Path:
        key = sha256_bytes(url.encode("utf-8"))
        return self.cache_dir / "index" / "url" / f"{key}.json"

    def _blob_path(self, digest: str) -> Path:
        return self.cache_dir / "objects" / digest[:2] / f"{digest}.blob"

    def _read_cached(self, url: str) -> CachedResponse | None:
        idx_path = self._url_index_path(url)
        if not idx_path.exists():
            return None
        try:
            meta = json.loads(idx_path.read_text(encoding="utf-8"))
            digest = str(meta["sha256"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        blob_path = self._blob_path(digest)
        if not blob_path.exists():
            return None
        try:
            body = blob_path.read_bytes()
        except OSError:
            return None
        if sha256_bytes(body) != digest:
            return None
        return CachedResponse(url=url, sha256=digest, body=body, from_cache=True)

    def _acquire_inflight(self, url: str) -> threading.Lock:
        with self._inflight_lock:
            entry = self._inflight.get(url)
            if entry is None:
                lock = threading.Lock()
                self._inflight[url] = [lock, 1]
                return lock
            entry[1] += 1
            return entry[0]

    def _release_inflight(self, url: str, lock: threading.Lock) -> None:
        with self._inflight_lock:
            entry = self._inflight.get(url)
            if entry is not None and entry[0] is lock:
                entry[1] -= 1
                if entry[1] <= 0:
                    del self._inflight[url]

    def fetch(self, url: str, *, timeout: float = 30.0) -> CachedResponse:
        """Return cached bytes or fetch once per URL across concurrent threads, storing atomically."""
        cached = self._read_cached(url)
        if cached is not None:
            return cached

        if self.offline:
            raise FileNotFoundError(
                f"Offline cache miss for {url}\n"
                "Why: --offline was requested and this URL is not in the local cache.\n"
                "Fix: Re-run without --offline to populate the cache."
            )

        lock = self._acquire_inflight(url)
        try:
            with lock:
                cached = self._read_cached(url)
                if cached is not None:
                    return cached
                body = self._fetcher(url, self._headers(), timeout)
                digest = sha256_bytes(body)
                write_atomic(self._blob_path(digest), body)
                write_atomic_text(
                    self._url_index_path(url),
                    canonical_json_dumps({"url": url, "sha256": digest}),
                )
                return CachedResponse(url=url, sha256=digest, body=body, from_cache=False)
        finally:
            self._release_inflight(url, lock)

    def fetch_json(self, url: str, *, timeout: float = 30.0) -> tuple[dict[str, Any], str]:
        """Fetch and decode JSON, returning (parsed_dict, sha256)."""
        resp = self.fetch(url, timeout=timeout)
        return json.loads(resp.body.decode("utf-8")), resp.sha256


def extract_crossref_retractions(crossref_payload: dict[str, Any]) -> list[dict[str, str]]:
    """Extract retraction notices from Crossref `updated-by` (Retraction Watch) and `update-to`."""
    message = crossref_payload.get("message", crossref_payload)
    notices: list[dict[str, str]] = []
    for field_name in ("updated-by", "update-to"):
        entries = message.get(field_name, [])
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            update_type = str(entry.get("type", "")).lower()
            if update_type in {"retraction", "retraction-and-replacement"}:
                date_parts = entry.get("updated", {}).get("date-parts", [[]])
                date_str = "-".join(str(p) for p in date_parts[0]) if date_parts and date_parts[0] else ""
                notices.append(
                    {
                        "field": field_name,
                        "type": update_type,
                        "notice_doi": str(entry.get("DOI", "")),
                        "source": str(entry.get("source", "")),
                        "date": date_str,
                    }
                )
    return notices


def fetch_crossref_work(cache: ContentCache, doi: str) -> tuple[dict[str, Any], str]:
    """Fetch Crossref metadata for a DOI (polite pool via mailto)."""
    encoded = urllib.parse.quote(doi.strip(), safe="")
    url = f"https://api.crossref.org/works/{encoded}?mailto={urllib.parse.quote(cache.contact_email)}"
    return cache.fetch_json(url)


def fetch_openalex_work(cache: ContentCache, doi: str) -> tuple[dict[str, Any], str]:
    """Fetch OpenAlex singleton work by DOI ($0 keyless endpoint)."""
    encoded = urllib.parse.quote(doi.strip(), safe="")
    select = "doi,title,publication_year,is_retracted,open_access,primary_location,referenced_works"
    url = (
        f"https://api.openalex.org/works/doi:{encoded}"
        f"?select={select}&mailto={urllib.parse.quote(cache.contact_email)}"
    )
    return cache.fetch_json(url)


def search_europe_pmc(
    cache: ContentCache,
    query: str,
    *,
    page_size: int = 25,
) -> tuple[list[dict[str, Any]], str]:
    """Search Europe PMC for open-access papers with supplementary data."""
    params = urllib.parse.urlencode(
        {
            "query": query,
            "format": "json",
            "resultType": "core",
            "pageSize": min(max(1, page_size), 1000),
        }
    )
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?{params}"
    payload, digest = cache.fetch_json(url)
    results = payload.get("resultList", {}).get("result", [])
    return list(results), digest


def _normalize_pmcid(raw_id: Any) -> str:
    text = str(raw_id or "").strip()
    if not text:
        return ""
    match = _PMCID_RE.search(text)
    if match:
        return match.group(1).upper()
    if text.isdigit():
        return f"PMC{text}"
    return ""


def search_ncbi_pmc(
    cache: ContentCache,
    term: str,
    *,
    retmax: int = 25,
) -> tuple[list[str], str]:
    """Search NCBI PMC E-utilities esearch and return normalized ['PMC...', ...] IDs."""
    params = urllib.parse.urlencode(
        {
            "db": "pmc",
            "term": term,
            "retmax": min(max(1, retmax), 1000),
            "retmode": "json",
        }
    )
    url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?{params}"
    payload, digest = cache.fetch_json(url)
    raw_ids = payload.get("esearchresult", {}).get("idlist", [])
    pmcids: list[str] = []
    for raw_id in raw_ids:
        normalized = _normalize_pmcid(raw_id)
        if normalized:
            pmcids.append(normalized)
    return pmcids, digest


def ncbi_pmc_xml_url(pmcid: str) -> str:
    """Build the NCBI PMC efetch full-text JATS XML URL for a PMCID."""
    cleaned = pmcid.strip()
    numeric_id = cleaned[3:] if cleaned.upper().startswith("PMC") else cleaned
    encoded_id = urllib.parse.quote(numeric_id, safe="")
    return f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pmc&id={encoded_id}&retmode=xml"


def fetch_ncbi_pmc_xml(cache: ContentCache, pmcid: str) -> tuple[bytes, str]:
    """Fetch full-text JATS XML from NCBI PMC efetch."""
    resp = cache.fetch(ncbi_pmc_xml_url(pmcid))
    return resp.body, resp.sha256


def _normalize_openalex_work(item: dict[str, Any]) -> dict[str, Any]:
    ids = item.get("ids") if isinstance(item.get("ids"), dict) else {}
    raw_doi = str(item.get("doi") or ids.get("doi") or "").strip()
    doi = _DOI_PREFIX_RE.sub("", raw_doi).strip()
    pmcid = _normalize_pmcid(ids.get("pmcid"))
    title = str(item.get("title") or "").strip()

    journal_title = ""
    primary_loc = item.get("primary_location")
    if isinstance(primary_loc, dict):
        source = primary_loc.get("source")
        if isinstance(source, dict):
            journal_title = str(source.get("display_name") or "").strip()

    raw_year = item.get("publication_year")
    pub_year = str(raw_year).strip() if raw_year is not None else ""

    return {
        "doi": doi,
        "pmcid": pmcid,
        "title": title,
        "journalTitle": journal_title,
        "pubYear": pub_year,
        "inEPMC": "N",
        "hasSuppl": "N",
    }


def search_openalex_oa(
    cache: ContentCache,
    *,
    year: int = 2026,
    per_page: int = 25,
    search_query: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """Search OpenAlex open-access works and normalize into sweep record format."""
    params_dict: dict[str, Any] = {
        "filter": f"is_oa:true,publication_year:{year}",
        "per-page": min(max(1, per_page), 200),
        "select": "doi,title,publication_year,ids,primary_location",
        "mailto": cache.contact_email,
    }
    cleaned_query = search_query.strip()
    if cleaned_query:
        params_dict["search"] = cleaned_query
    params = urllib.parse.urlencode(params_dict, safe=":,")
    url = f"https://api.openalex.org/works?{params}"
    payload, digest = cache.fetch_json(url)
    results = payload.get("results", [])
    records = [
        _normalize_openalex_work(item)
        for item in results
        if isinstance(item, dict)
    ]
    return records, digest


def extract_suppl_zip_bundle(
    zip_bytes: bytes,
    extract_dir: Path,
    *,
    max_member_bytes: int = 50 * 1024 * 1024,
    max_members: int = 200,
    max_total_bytes: int = 200 * 1024 * 1024,
    max_images: int = 0,
) -> tuple[tuple[PaperTable, ...], list[tuple[str, list[str]]], tuple[PaperImage, ...]]:
    """Extract tabular, PDF, and optional image members from a supplementary ZIP."""
    extract_dir.mkdir(parents=True, exist_ok=True)
    tables: list[PaperTable] = []
    pdf_texts: list[tuple[str, list[str]]] = []
    images: list[PaperImage] = []
    extracted = 0
    total_bytes = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        for info in archive.infolist():
            if extracted >= max_members or info.is_dir() or info.file_size > max_member_bytes:
                continue
            member_name = Path(info.filename).name
            suffix = Path(member_name).suffix.lower()
            is_image = max_images > 0 and suffix in _IMAGE_SUPPL_SUFFIXES
            if suffix not in _TABULAR_SUPPL_SUFFIXES and not is_image:
                continue
            if is_image and len(images) >= max_images:
                continue
            if total_bytes + info.file_size > max_total_bytes:
                break
            data = archive.read(info.filename)
            total_bytes += len(data)
            extracted += 1
            target = extract_dir / member_name
            if target.exists():
                target = extract_dir / f"{extracted:03d}_{member_name}"
            write_atomic(target, data)
            if is_image:
                try:
                    images.append(
                        build_paper_image(
                            image_id=member_name,
                            source_file=member_name,
                            source_sha256=sha256_bytes(data),
                            data=data,
                        )
                    )
                except (OSError, ValueError, RuntimeError):
                    continue
                continue
            if suffix == ".pdf":
                try:
                    pages = extract_pdf_pages(target)
                    tables.extend(load_pdf_tables(target, pages=pages))
                except (OSError, ValueError, ET.ParseError):
                    continue
                pdf_texts.append((member_name, pages))
                continue
            try:
                tables.extend(load_tables_from_path(target))
            except _SUPPL_PARSE_ERRORS:
                continue
    return tuple(tables), pdf_texts, tuple(images)


def extract_tables_from_suppl_zip(
    zip_bytes: bytes,
    extract_dir: Path,
    *,
    max_member_bytes: int = 50 * 1024 * 1024,
    max_members: int = 200,
    max_total_bytes: int = 200 * 1024 * 1024,
) -> tuple[PaperTable, ...]:
    """Safely extract tabular and PDF supplementary files from a ZIP."""
    tables, _pdf_texts, _images = extract_suppl_zip_bundle(
        zip_bytes,
        extract_dir,
        max_member_bytes=max_member_bytes,
        max_members=max_members,
        max_total_bytes=max_total_bytes,
    )
    return tables


def direct_suppl_url(doi: str, href: str) -> str | None:
    """Map a JATS supplementary-material href to a PLOS or Springer Nature direct URL."""
    clean_href = href.strip()
    if not clean_href:
        return None
    filename = Path(clean_href).name
    suffix = Path(filename).suffix.lower()
    if suffix not in _DIRECT_SUPPL_SUFFIXES:
        return None

    plos_match = _PLOS_SUPPL_RE.match(filename)
    if plos_match:
        prefix, article_num, supp_id = (
            plos_match.group(1).lower(),
            plos_match.group(2),
            plos_match.group(3),
        )
        slug = _PLOS_JOURNAL_SLUGS.get(prefix)
        if not slug:
            return None
        return (
            f"https://journals.plos.org/{slug}/article/file?type=supplementary"
            f"&id=info:doi/10.1371/journal.{prefix}.{article_num}.{supp_id}"
        )

    clean_doi = doi.strip()
    if clean_doi.lower().startswith("10.1038/") and _SPRINGER_SUPPL_RE.search(filename):
        encoded_doi = urllib.parse.quote(f"art:{clean_doi}", safe="")
        encoded_name = urllib.parse.quote(filename, safe="")
        return (
            f"https://static-content.springer.com/esm/{encoded_doi}/MediaObjects/{encoded_name}"
        )
    return None


def fetch_direct_suppl_bundle(
    cache: ContentCache,
    doi: str,
    hrefs: tuple[str, ...],
    extract_dir: Path,
    *,
    want_tables: bool = True,
    want_images: bool = False,
    max_images: int = 8,
    max_file_bytes: int = 50 * 1024 * 1024,
) -> tuple[
    tuple[PaperTable, ...],
    list[tuple[str, list[str]]],
    tuple[PaperImage, ...],
    list[str],
    list[str],
]:
    """Fetch publisher-hosted supplementary tables, PDFs, images, and ZIPs from JATS hrefs."""
    extract_dir.mkdir(parents=True, exist_ok=True)
    tables: list[PaperTable] = []
    pdf_texts: list[tuple[str, list[str]]] = []
    images: list[PaperImage] = []
    urls: list[str] = []
    warnings: list[str] = []
    used_names: set[str] = set()
    for idx, href in enumerate(hrefs, start=1):
        if want_images and len(images) >= max_images and not want_tables:
            break
        href_suffix = Path(href.strip()).suffix.lower()
        is_zip = href_suffix == ".zip"
        is_table = want_tables and href_suffix in _TABULAR_SUPPL_SUFFIXES
        is_image = want_images and href_suffix in _IMAGE_SUPPL_SUFFIXES
        if not (is_zip or is_table or is_image):
            continue
        url = direct_suppl_url(doi, href)
        if not url:
            continue
        try:
            resp = cache.fetch(url)
        except (urllib.error.URLError, TimeoutError, FileNotFoundError, ValueError, OSError) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            warnings.append(f"Direct supplement skipped for {href}: {exc}")
            continue
        if len(resp.body) > max_file_bytes:
            warnings.append(f"Direct supplement skipped for {href}: exceeded size limit")
            continue
        filename = Path(href).name
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename) or f"supp_{idx}{href_suffix}"
        if safe_name in used_names:
            safe_name = f"{idx:02d}_{safe_name}"
        used_names.add(safe_name)
        urls.append(url)
        if is_zip:
            try:
                z_tables, z_pdf_texts, z_images = extract_suppl_zip_bundle(
                    resp.body,
                    extract_dir / f"{safe_name}_unzipped",
                    max_images=max_images if want_images else 0,
                )
            except _SUPPL_PARSE_ERRORS as exc:
                warnings.append(f"Direct supplement ZIP parse skipped for {href}: {exc}")
                continue
            if want_tables:
                tables.extend(z_tables)
                pdf_texts.extend(z_pdf_texts)
            if want_images:
                images.extend(z_images)
            continue
        target = extract_dir / safe_name
        write_atomic(target, resp.body)
        if is_image:
            try:
                images.append(
                    build_paper_image(
                        image_id=safe_name,
                        source_file=safe_name,
                        source_sha256=resp.sha256,
                        data=resp.body,
                    )
                )
            except (OSError, ValueError, RuntimeError) as exc:
                warnings.append(f"Direct image parse skipped for {href}: {exc}")
            continue
        if href_suffix == ".pdf":
            try:
                pages = extract_pdf_pages(target)
                tables.extend(load_pdf_tables(target, pages=pages))
            except (OSError, ValueError, ET.ParseError) as exc:
                warnings.append(f"Direct PDF parse skipped for {href}: {exc}")
                continue
            pdf_texts.append((safe_name, pages))
            continue
        try:
            tables.extend(load_tables_from_path(target))
        except _SUPPL_PARSE_ERRORS as exc:
            warnings.append(f"Direct supplement parse skipped for {href}: {exc}")
    return tuple(tables), pdf_texts, tuple(images), urls, warnings


def fetch_direct_suppl_tables(
    cache: ContentCache,
    doi: str,
    hrefs: tuple[str, ...],
    extract_dir: Path,
    *,
    max_file_bytes: int = 50 * 1024 * 1024,
) -> tuple[tuple[PaperTable, ...], list[str], list[str]]:
    """Fetch publisher-hosted supplementary tables (including PDF/ZIP tables) from JATS hrefs."""
    tables, _pdf_texts, _images, urls, warnings = fetch_direct_suppl_bundle(
        cache,
        doi,
        hrefs,
        extract_dir,
        want_tables=True,
        want_images=False,
        max_file_bytes=max_file_bytes,
    )
    return tables, urls, warnings


def fetch_direct_suppl_images(
    cache: ContentCache,
    doi: str,
    hrefs: tuple[str, ...],
    extract_dir: Path,
    *,
    max_images: int = 8,
    max_file_bytes: int = 20 * 1024 * 1024,
) -> tuple[tuple[PaperImage, ...], list[str], list[str]]:
    """Fetch publisher-hosted supplementary images (including images inside ZIPs) from JATS hrefs."""
    _tables, _pdf_texts, images, urls, warnings = fetch_direct_suppl_bundle(
        cache,
        doi,
        hrefs,
        extract_dir,
        want_tables=False,
        want_images=True,
        max_images=max_images,
        max_file_bytes=max_file_bytes,
    )
    return images, urls, warnings
