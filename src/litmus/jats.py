"""JATS full-text XML parser for tables, bibliography citations, stat claims, and suppl links."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from typing import Any

from litmus.models import CitationRecord, PaperTable
from litmus.parse import is_summary_label, is_summary_row, normalize_p_value

_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"

_BLOCK_TAGS = frozenset(
    {
        "abstract",
        "article",
        "back",
        "body",
        "caption",
        "div",
        "front",
        "li",
        "list",
        "list-item",
        "p",
        "ref",
        "ref-list",
        "sec",
        "table",
        "table-wrap",
        "table-wrap-foot",
        "tbody",
        "td",
        "th",
        "thead",
        "title",
        "tr",
    }
)

_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
_SPACE_RE = re.compile(r"\s+")
_TAG_RE = re.compile(r"</?([A-Za-z_][\w:.-]*)(?:\s+[^>]*)?>")

_NUM = r"[+\-\u2212]?(?:\d+(?:\.\d+)?|\.\d+)"
_SUP_EXP = r"(?:[+\-\u2212]?\d+|[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+)"
_DF = r"\d+(?:\.\d+)?"
_P_OP = r"(?:<=|>=|[=<>≤≥])"
_HS = r"[^\S\n]*"
_P_NUM = (
    rf"{_NUM}(?:[eE][+\-]?\d+|{_HS}(?:×|x|\*){_HS}10"
    rf"(?:{_HS}(?:\^|\*\*){_HS}?)?{_HS}{_SUP_EXP})?"
)

_T_STAT_RE = re.compile(
    rf"(?<![A-Za-z0-9_])t{_HS}\({_HS}(?P<df1>{_DF}){_HS}\){_HS}={_HS}(?P<stat>{_NUM})"
    rf"{_HS}[,;]{_HS}p{_HS}(?P<op>{_P_OP}){_HS}(?P<p>{_P_NUM})",
    re.IGNORECASE,
)
_F_STAT_RE = re.compile(
    rf"(?<![A-Za-z0-9_])F{_HS}\({_HS}(?P<df1>{_DF}){_HS},{_HS}(?P<df2>{_DF}){_HS}\)"
    rf"{_HS}={_HS}(?P<stat>{_NUM}){_HS}[,;]{_HS}p{_HS}(?P<op>{_P_OP}){_HS}(?P<p>{_P_NUM})",
    re.IGNORECASE,
)
_CHI2_STAT_RE = re.compile(
    rf"(?<![A-Za-z0-9_])(?:chi{_HS}\^?{_HS}2|χ{_HS}2|χ²){_HS}\({_HS}(?P<df1>{_DF})"
    rf"(?:{_HS},{_HS}[nN]{_HS}={_HS}\d+)?{_HS}\){_HS}={_HS}(?P<stat>{_NUM})"
    rf"{_HS}[,;]{_HS}p{_HS}(?P<op>{_P_OP}){_HS}(?P<p>{_P_NUM})",
    re.IGNORECASE,
)
_R_STAT_RE = re.compile(
    rf"(?<![A-Za-z0-9_])r{_HS}\({_HS}(?P<df1>{_DF}){_HS}\){_HS}={_HS}(?P<stat>{_NUM})"
    rf"{_HS}[,;]{_HS}p{_HS}(?P<op>{_P_OP}){_HS}(?P<p>{_P_NUM})",
    re.IGNORECASE,
)

_MEAN_PM_SD_RE = re.compile(
    rf"(?:(?<![A-Za-z0-9_])(?:mean|M){_HS}(?:=|:)?{_HS})?"
    rf"(?<![\d.])(?P<mean>{_NUM})(?!{_HS}%){_HS}(?:±|\+/-|\+-){_HS}"
    rf"(?:SD{_HS}(?:=|:)?{_HS})?(?P<sd>{_NUM})(?!{_HS}%){_HS}"
    rf"(?:\({_HS}[nN]{_HS}={_HS}(?P<n1>\d+)(?!\.\d){_HS}\)"
    rf"|[,;]{_HS}[nN]{_HS}={_HS}(?P<n2>\d+)(?!\.\d))",
    re.IGNORECASE,
)
_MEAN_LABELED_SD_RE = re.compile(
    rf"(?<![A-Za-z0-9_])(?:mean|M){_HS}(?:=|:|[ \t]){_HS}(?P<mean>{_NUM})(?!{_HS}%)"
    rf"{_HS}[,;]{_HS}SD{_HS}(?:=|:|[ \t]){_HS}(?P<sd>{_NUM})(?!{_HS}%){_HS}"
    rf"(?:\({_HS}[nN]{_HS}={_HS}(?P<n1>\d+)(?!\.\d){_HS}\)"
    rf"|[,;]{_HS}[nN]{_HS}={_HS}(?P<n2>\d+)(?!\.\d))",
    re.IGNORECASE,
)

# Table-cell patterns for GRIM/GRIMMER triple extraction (n comes from the column header).
_DEC = r"[+\-\u2212]?(?:\d+\.\d+|\.\d+)"
_HEADER_N_RE = re.compile(rf"(?<![A-Za-z0-9_])[nN]{_HS}={_HS}(?P<n>\d{{1,9}})(?![\d.,]*\d)")
_MEAN_SD_CELL_RE = re.compile(
    rf"(?<![\d.])(?P<mean>{_DEC})(?!{_HS}%){_HS}(?:±|\+/-|\+-){_HS}(?P<sd>{_DEC})(?!{_HS}%)"
)
_MEAN_PAREN_SD_CELL_RE = re.compile(
    rf"(?<![\d.])(?P<mean>{_DEC})(?!{_HS}%){_HS}\({_HS}(?P<sd>{_DEC}){_HS}\)(?!{_HS}%)"
)
_RANGE_DASH = r"[-\u2013\u2014\u2212]"
_RANGE_CELL_RE = re.compile(
    "(?<![\\d.])" + _NUM + _HS + _RANGE_DASH + _HS + _NUM + "(?![\\d.])"
)


def _local_name(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    if tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def _parse_xml_root(xml_bytes: bytes) -> ET.Element | None:
    if not xml_bytes or not xml_bytes.strip():
        return None
    try:
        return ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None


def _iter_local(root: ET.Element, name: str) -> list[ET.Element]:
    return [el for el in root.iter() if _local_name(el.tag) == name]


def _text_content(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    return _SPACE_RE.sub(" ", "".join(elem.itertext())).strip()


def _normalize_num(raw: str) -> str:
    return raw.strip().replace("\u2212", "-")


def _normalize_p_op(op: str) -> str:
    if op in {"<", "<=", "≤"}:
        return "<"
    if op in {">", ">=", "≥"}:
        return ">"
    return "="


def _parse_span(raw: str | None, *, max_span: int = 50) -> int:
    if raw is None:
        return 1
    try:
        return max(1, min(int(str(raw).strip()), max_span))
    except ValueError:
        return 1


def _iter_cell_children(tr: ET.Element) -> list[tuple[str, ET.Element]]:
    result: list[tuple[str, ET.Element]] = []
    for child in tr:
        tag = _local_name(child.tag)
        if tag in {"th", "td"}:
            result.append((tag, child))
    return result


def _extract_section_rows(
    tr_elements: list[ET.Element],
) -> list[tuple[list[str], bool, list[tuple[int, int]]]]:
    """Build a row grid for <tr>, honoring rowspan/colspan and recording colspan ranges."""
    rows_out: list[tuple[list[str], bool, list[tuple[int, int]]]] = []
    active_spans: dict[int, tuple[int, str, bool, int, int]] = {}
    for tr in tr_elements:
        carried: dict[int, tuple[str, bool]] = {}
        next_spans: dict[int, tuple[int, str, bool, int, int]] = {}
        row_spans: list[tuple[int, int]] = []
        for col, (rows_left, text, is_th, span_start, span_len) in active_spans.items():
            carried[col] = (text, is_th)
            if rows_left > 1:
                next_spans[col] = (rows_left - 1, text, is_th, span_start, span_len)
            if span_len > 1 and (span_start, span_len) not in row_spans:
                row_spans.append((span_start, span_len))

        placed: dict[int, tuple[str, bool]] = {}
        col = 0
        for tag, child in _iter_cell_children(tr):
            while col in carried or col in placed:
                col += 1
            is_th = tag == "th"
            text = _text_content(child)
            colspan = _parse_span(child.attrib.get("colspan"))
            rowspan = _parse_span(child.attrib.get("rowspan"))
            if colspan > 1:
                row_spans.append((col, colspan))
            for offset in range(colspan):
                target = col + offset
                placed[target] = (text, is_th)
                if rowspan > 1:
                    next_spans[target] = (rowspan - 1, text, is_th, col, colspan)
            col += colspan

        active_spans = next_spans
        if not placed and not carried:
            continue
        width = max(max(placed, default=-1), max(carried, default=-1)) + 1
        cells: list[str] = []
        saw_cell = False
        all_th = True
        for idx in range(width):
            if idx in placed:
                text, is_th = placed[idx]
                saw_cell = True
                if not is_th:
                    all_th = False
            elif idx in carried:
                text, is_th = carried[idx]
                saw_cell = True
                if not is_th:
                    all_th = False
            else:
                text = ""
            cells.append(text)
        rows_out.append((cells, saw_cell and all_th, row_spans))
    return rows_out


_PLAIN_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")


def _numeric_span_groups(
    body_rows: list[list[str]],
    body_spans: list[list[tuple[int, int]]],
    width: int,
) -> tuple[tuple[int, ...], ...]:
    """Union columns merged by a colspan cell in rows that contain numeric data."""
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for row, spans in zip(body_rows, body_spans):
        if not spans:
            continue
        if not any(_PLAIN_NUMBER_RE.match(cell.strip()) for cell in row if cell):
            continue
        for start, length in spans:
            lo = max(0, start)
            hi = min(width, start + length)
            for col_idx in range(lo + 1, hi):
                union(lo, col_idx)
    components: dict[int, set[int]] = {}
    for node in list(parent):
        components.setdefault(find(node), set()).add(node)
    groups = [
        tuple(sorted(cols))
        for cols in components.values()
        if len(cols) > 1
    ]
    groups.sort()
    return tuple(groups)


def _extract_single_table(
    table_el: ET.Element,
    *,
    table_id: str,
    source_file: str,
    source_sha256: str,
    caption: str,
    surrounding_text: str,
) -> PaperTable | None:
    head_rows: list[list[str]] = []
    body_rows: list[list[str]] = []
    body_spans: list[list[tuple[int, int]]] = []

    def _consume_grid(
        grid_rows: list[tuple[list[str], bool, list[tuple[int, int]]]],
        *,
        force_head: bool = False,
    ) -> None:
        for cells, all_th, spans in grid_rows:
            if not any(cells):
                continue
            if force_head or (not head_rows and not body_rows and all_th):
                head_rows.append(cells)
            else:
                body_rows.append(cells)
                body_spans.append(spans)

    direct_trs: list[ET.Element] = []
    for child in table_el:
        cname = _local_name(child.tag)
        if cname == "thead":
            if direct_trs:
                _consume_grid(_extract_section_rows(direct_trs))
                direct_trs = []
            _consume_grid(_extract_section_rows(_iter_local(child, "tr")), force_head=True)
        elif cname == "tbody":
            if direct_trs:
                _consume_grid(_extract_section_rows(direct_trs))
                direct_trs = []
            _consume_grid(_extract_section_rows(_iter_local(child, "tr")))
        elif cname == "tr":
            direct_trs.append(child)
    if direct_trs:
        _consume_grid(_extract_section_rows(direct_trs))

    if not head_rows and not body_rows:
        return None

    headers: tuple[str, ...] = ()
    if len(head_rows) == 1:
        headers = tuple(head_rows[0])
    elif len(head_rows) > 1:
        width = max(len(r) for r in head_rows)
        merged: list[str] = []
        for col in range(width):
            parts: list[str] = []
            for hrow in head_rows:
                val = hrow[col] if col < len(hrow) else ""
                if val and (not parts or parts[-1] != val):
                    parts.append(val)
            merged.append(" / ".join(parts))
        headers = tuple(merged)

    rows = tuple(tuple(r) for r in body_rows)
    width = max(
        [len(headers)] + [len(r) for r in body_rows],
        default=0,
    )
    return PaperTable(
        table_id=table_id,
        source_file=source_file,
        source_sha256=source_sha256,
        headers=headers,
        rows=rows,
        caption=caption,
        surrounding_text=surrounding_text,
        span_groups=_numeric_span_groups(body_rows, body_spans, width),
    )


def extract_jats_tables(
    xml_bytes: bytes,
    source_file: str,
    source_sha256: str,
) -> tuple[PaperTable, ...]:
    """Extract structured PaperTable records from JATS <table-wrap> elements."""
    root = _parse_xml_root(xml_bytes)
    if root is None:
        return ()

    tables: list[PaperTable] = []
    for idx, tw in enumerate(_iter_local(root, "table-wrap"), start=1):
        label = ""
        caption_text = ""
        foot_parts: list[str] = []
        table_els: list[ET.Element] = []

        for child in tw:
            cname = _local_name(child.tag)
            if cname == "label":
                label = _text_content(child)
            elif cname == "caption":
                caption_text = _text_content(child)
            elif cname == "table-wrap-foot":
                ft = _text_content(child)
                if ft:
                    foot_parts.append(ft)
            elif cname == "table":
                table_els.append(child)

        if not table_els:
            table_els = _iter_local(tw, "table")

        base_id = label or tw.attrib.get("id", "").strip() or f"table_{idx}"
        if label and caption_text:
            full_caption = f"{label}: {caption_text}"
        else:
            full_caption = caption_text or label
        surrounding = " ".join(foot_parts)

        for t_idx, table_el in enumerate(table_els, start=1):
            tid = base_id if len(table_els) == 1 else f"{base_id}_{t_idx}"
            parsed = _extract_single_table(
                table_el,
                table_id=tid,
                source_file=source_file,
                source_sha256=source_sha256,
                caption=full_caption,
                surrounding_text=surrounding,
            )
            if parsed is not None:
                tables.append(parsed)

    return tuple(tables)


def extract_table_grim_triples(table: PaperTable) -> list[dict[str, Any]]:
    """Extract explicit mean ± SD (or mean (SD)) triples from columns headed by an integer n.

    Only columns whose header states an explicit integer sample size (e.g.
    "Control (n = 30)", "Group A (n=24)", "Treated, N=18") are audited; n is
    never guessed. Percentage rows/headers (containing "%") and numeric range
    cells (e.g. "3.40-5.60", confidence intervals) are skipped so false
    positives are avoided.
    """
    triples: list[dict[str, Any]] = []
    for col_idx, col_name in enumerate(table.headers):
        if "%" in col_name or is_summary_label(col_name):
            continue
        n_match = _HEADER_N_RE.search(col_name)
        if n_match is None:
            continue
        n_val = int(n_match.group("n"))
        if n_val <= 0:
            continue
        for row_idx, row in enumerate(table.rows):
            if is_summary_row(row):
                continue
            if col_idx >= len(row):
                continue
            cell = row[col_idx]
            if "%" in cell or _RANGE_CELL_RE.search(cell):
                continue
            matches: list[tuple[int, int, str, str]] = []
            for pattern in (_MEAN_SD_CELL_RE, _MEAN_PAREN_SD_CELL_RE):
                for match in pattern.finditer(cell):
                    matches.append(
                        (match.start(), match.end(), match.group("mean"), match.group("sd"))
                    )
            matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
            taken: list[tuple[int, int]] = []
            for start, end, mean_raw, sd_raw in matches:
                if any(start < t_end and t_start < end for t_start, t_end in taken):
                    continue
                taken.append((start, end))
                triples.append(
                    {
                        "mean": _normalize_num(mean_raw),
                        "sd": _normalize_num(sd_raw),
                        "n": n_val,
                        "location": f"{table.table_id}:{col_name}:row{row_idx + 1}",
                    }
                )
    return triples


def _extract_ref_doi(ref_el: ET.Element) -> str:
    for el in ref_el.iter():
        lname = _local_name(el.tag)
        if lname in {"pub-id", "object-id"}:
            id_type = el.attrib.get("pub-id-type", "").strip().lower()
            if id_type == "doi":
                raw = _text_content(el)
                return _DOI_PREFIX_RE.sub("", raw).strip()
        elif lname == "ext-link":
            link_type = el.attrib.get("ext-link-type", "").strip().lower()
            if link_type == "doi":
                raw = _text_content(el) or el.attrib.get(_XLINK_HREF, "").strip()
                return _DOI_PREFIX_RE.sub("", raw).strip()
    return ""


def _extract_ref_authors(ref_el: ET.Element) -> tuple[str, ...]:
    authors: list[str] = []
    for el in ref_el.iter():
        lname = _local_name(el.tag)
        if lname == "name":
            surname = ""
            given = ""
            for child in el:
                cl = _local_name(child.tag)
                if cl == "surname":
                    surname = _text_content(child)
                elif cl == "given-names":
                    given = _text_content(child)
            full = f"{surname}, {given}".strip(", ") if given else surname
            if full:
                authors.append(full)
        elif lname == "string-name":
            val = _text_content(el)
            if val:
                authors.append(val)
    return tuple(authors)


def extract_jats_citations(xml_bytes: bytes) -> tuple[CitationRecord, ...]:
    """Extract bibliography entries from JATS <ref-list><ref> elements."""
    root = _parse_xml_root(xml_bytes)
    if root is None:
        return ()

    citations: list[CitationRecord] = []
    for ref_el in _iter_local(root, "ref"):
        raw_text = _text_content(ref_el)
        if not raw_text:
            continue

        doi = _extract_ref_doi(ref_el)
        title = ""
        for title_tag in ("article-title", "chapter-title", "data-title"):
            found = _iter_local(ref_el, title_tag)
            if found:
                title = _text_content(found[0])
                if title:
                    break

        year: int | None = None
        year_els = _iter_local(ref_el, "year")
        if year_els:
            ym = _YEAR_RE.search(_text_content(year_els[0]))
            if ym:
                year = int(ym.group(1))

        venue = ""
        source_els = _iter_local(ref_el, "source")
        if source_els:
            venue = _text_content(source_els[0])

        citations.append(
            CitationRecord(
                raw_text=raw_text,
                doi=doi,
                title=title,
                authors=_extract_ref_authors(ref_el),
                year=year,
                venue=venue,
            )
        )
    return tuple(citations)


def _walk_plain_text(elem: ET.Element, parts: list[str]) -> None:
    tag = _local_name(elem.tag)
    is_block = tag in _BLOCK_TAGS
    if is_block:
        parts.append("\n")
    if elem.text:
        parts.append(elem.text)
    for child in elem:
        _walk_plain_text(child, parts)
        if child.tail:
            parts.append(child.tail)
    if is_block:
        parts.append("\n")


def extract_jats_plain_text(xml_text: str) -> str:
    """Convert JATS XML (or fragment/plain text) to clean block-separated plain text."""
    if not xml_text:
        return ""

    stripped = xml_text.lstrip()
    root: ET.Element | None = None
    if stripped.startswith("<"):
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            if not stripped.startswith(("<?xml", "<!DOCTYPE")):
                try:
                    root = ET.fromstring(f"<root>{xml_text}</root>")
                except ET.ParseError:
                    root = None

    if root is not None:
        parts: list[str] = []
        _walk_plain_text(root, parts)
        joined = "".join(parts)
    else:
        def _replace_tag(match: re.Match[str]) -> str:
            tname = match.group(1).split(":")[-1].lower()
            return "\n" if tname in _BLOCK_TAGS else ""

        joined = html.unescape(_TAG_RE.sub(_replace_tag, xml_text))

    lines = [" ".join(line.split()) for line in joined.splitlines()]
    return "\n".join(line for line in lines if line)


def _snippet_around(text: str, start: int, end: int, radius: int = 35) -> str:
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    line_lo = text.rfind("\n", 0, start)
    line_hi = text.find("\n", end)
    if line_lo != -1:
        lo = max(lo, line_lo + 1)
    if line_hi != -1:
        hi = min(hi, line_hi)
    return _SPACE_RE.sub(" ", text[lo:hi]).strip()


def _extract_stat_claims_from_plain(
    plain: str,
    *,
    location_prefix: str = "",
) -> list[dict[str, Any]]:
    if not plain:
        return []

    claims: list[dict[str, Any]] = []
    seen_spans: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in seen_spans)

    stat_patterns: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("f", _F_STAT_RE),
        ("t", _T_STAT_RE),
        ("chi2", _CHI2_STAT_RE),
        ("r", _R_STAT_RE),
    )

    raw_matches: list[tuple[int, int, str, re.Match[str]]] = []
    for stat_type, pattern in stat_patterns:
        for match in pattern.finditer(plain):
            raw_matches.append((match.start(), match.end(), stat_type, match))
    raw_matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))

    stat_idx = 0
    for start, end, stat_type, match in raw_matches:
        if _overlaps(start, end):
            continue
        seen_spans.append((start, end))
        stat_idx += 1
        df1 = float(match.group("df1"))
        df2 = float(match.group("df2")) if "df2" in match.groupdict() and match.group("df2") else None
        stat_raw = _normalize_num(match.group("stat"))
        p_raw = normalize_p_value(match.group("p"))
        p_op = _normalize_p_op(match.group("op"))
        snippet = _snippet_around(plain, start, end)
        df_desc = f"{match.group('df1')},{match.group('df2')}" if df2 is not None else match.group("df1")
        label = "F" if stat_type == "f" else stat_type
        claims.append(
            {
                "kind": "stat",
                "stat_type": stat_type,
                "stat_raw": stat_raw,
                "df1": df1,
                "df2": df2,
                "p_operator": p_op,
                "p_raw": p_raw,
                "snippet": snippet,
                "location": f"{location_prefix}Text:{label}({df_desc})#{stat_idx}",
            }
        )

    mean_matches: list[tuple[int, int, re.Match[str]]] = []
    for pattern in (_MEAN_PM_SD_RE, _MEAN_LABELED_SD_RE):
        for match in pattern.finditer(plain):
            mean_matches.append((match.start(), match.end(), match))
    mean_matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))

    mean_idx = 0
    for start, end, match in mean_matches:
        if _overlaps(start, end):
            continue
        n_str = match.group("n1") or match.group("n2")
        if not n_str:
            continue
        n_val = int(n_str)
        if n_val <= 0:
            continue
        seen_spans.append((start, end))
        mean_idx += 1
        mean_raw = _normalize_num(match.group("mean"))
        sd_raw = _normalize_num(match.group("sd"))
        snippet = _snippet_around(plain, start, end)
        claims.append(
            {
                "kind": "mean_sd",
                "mean_raw": mean_raw,
                "sd_raw": sd_raw,
                "n": n_val,
                "snippet": snippet,
                "location": f"{location_prefix}Text:M={mean_raw}(n={n_val})#{mean_idx}",
            }
        )

    return claims


def extract_jats_stat_claims(xml_text: str) -> list[dict[str, Any]]:
    """Extract APA-style test statistics and mean ± SD (n = N) triples from JATS text."""
    return _extract_stat_claims_from_plain(extract_jats_plain_text(xml_text))


def extract_stat_claims_from_text(
    text: str,
    *,
    location_prefix: str = "",
) -> list[dict[str, Any]]:
    """Extract APA-style test statistics and mean ± SD (n = N) triples from plain text."""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    plain = "\n".join(line for line in lines if line)
    return _extract_stat_claims_from_plain(plain, location_prefix=location_prefix)


def extract_suppl_hrefs(xml_bytes: bytes) -> tuple[str, ...]:
    """Extract xlink:href targets from supplementary-material and media tags."""
    root = _parse_xml_root(xml_bytes)
    if root is None:
        return ()

    target_tags = {"supplementary-material", "inline-supplementary-material", "media"}
    hrefs: list[str] = []
    for el in root.iter():
        if _local_name(el.tag) not in target_tags:
            continue
        href = el.attrib.get(_XLINK_HREF, "").strip()
        if not href:
            for attr_name, attr_val in el.attrib.items():
                if attr_name == "href" or attr_name.endswith("}href") or attr_name.endswith(":href"):
                    href = attr_val.strip()
                    if href:
                        break
        if href:
            hrefs.append(href)
    return tuple(dict.fromkeys(hrefs))


def _extract_first_text(elements: list[ET.Element]) -> str:
    for el in elements:
        text = _text_content(el)
        if text:
            return text
    return ""


def extract_jats_metadata(xml_bytes: bytes) -> dict[str, Any]:
    """Extract DOI, title, journal title, and publication year from JATS front matter."""
    empty: dict[str, Any] = {"doi": "", "title": "", "journal": "", "year": None}
    root = _parse_xml_root(xml_bytes)
    if root is None:
        return empty

    front_els = _iter_local(root, "front")
    front = front_els[0] if front_els else None
    meta_scope = front if front is not None else root

    article_meta_els = _iter_local(meta_scope, "article-meta")
    article_meta = article_meta_els[0] if article_meta_els else None

    journal_meta_els = _iter_local(meta_scope, "journal-meta")
    journal = ""
    if journal_meta_els:
        journal = _extract_first_text(_iter_local(journal_meta_els[0], "journal-title"))

    if article_meta is None:
        return {"doi": "", "title": "", "journal": journal, "year": None}

    doi = ""
    for el in _iter_local(article_meta, "article-id"):
        if el.attrib.get("pub-id-type", "").strip().lower() == "doi":
            raw_doi = _text_content(el)
            doi = _DOI_PREFIX_RE.sub("", raw_doi).strip()
            if doi:
                break

    title = _extract_first_text(_iter_local(article_meta, "article-title"))
    if not journal:
        journal = _extract_first_text(_iter_local(article_meta, "journal-title"))

    year: int | None = None
    for pub_date in _iter_local(article_meta, "pub-date"):
        year_text = _extract_first_text(_iter_local(pub_date, "year"))
        if year_text:
            ym = _YEAR_RE.search(year_text)
            if ym:
                year = int(ym.group(1))
                break

    return {"doi": doi, "title": title, "journal": journal, "year": year}
