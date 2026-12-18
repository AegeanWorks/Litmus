"""Dark-theme 1200x675 AegeanWorks PNG evidence card renderer (lazy Pillow import)."""

from __future__ import annotations

import io
import json
import textwrap
from pathlib import Path
from typing import Any

from litmus.io_utils import write_atomic


def _load_font(size: int, mono: bool = False) -> Any:
    from PIL import ImageFont

    candidates = (
        ["DejaVuSansMono.ttf", "consola.ttf", "Courier New.ttf"]
        if mono
        else ["DejaVuSans-Bold.ttf", "DejaVuSans.ttf", "segoeui.ttf", "arial.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size=size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def render_evidence_card(pack_dir: Path, *, output_path: Path | None = None) -> Path:
    """Render a crisp 1200x675 PNG evidence card from a pack's verdict.json."""
    from PIL import Image, ImageDraw

    verdict = json.loads((pack_dir / "verdict.json").read_text(encoding="utf-8"))
    paper = verdict["paper"]
    finding = verdict["finding"]
    prov = verdict["provenance"]

    width, height = 1200, 675
    bg = "#0E1116"
    panel = "#161D26"
    border = "#263241"
    accent = "#2DD4BF"
    text_col = "#E6EDF3"
    muted = "#8B949E"
    alert = "#EF4444" if finding["tier"] == "VERIFIED_ANOMALY" else "#F59E0B"

    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)

    f_brand = _load_font(22)
    f_title = _load_font(28)
    f_sub = _load_font(18)
    f_mono = _load_font(18, mono=True)
    f_small = _load_font(15, mono=True)

    # Header bar
    draw.rectangle([0, 0, width, 64], fill=panel)
    draw.line([0, 64, width, 64], fill=border, width=2)
    draw.rectangle([28, 20, 44, 44], fill=accent)
    draw.text((58, 18), "AegeanWorks  |  LITMUS MACHINE AUDIT", fill=text_col, font=f_brand)
    draw.text((width - 210, 20), "@AegeanWorks", fill=accent, font=f_brand)

    # Paper title & tier badge
    title_lines = textwrap.wrap(str(paper.get("title") or paper["doi"]), width=56)[:2]
    y = 86
    for line in title_lines:
        draw.text((32, y), line, fill=text_col, font=f_title)
        y += 36
    meta_line = (
        f"{paper.get('journal') or 'Journal'}  |  {paper.get('year') or 'N/A'}  |  "
        f"DOI: {paper['doi']}"
    )
    draw.text((32, y + 6), meta_line, fill=muted, font=f_sub)

    badge_text = f" {finding['tier']} "
    draw.rectangle([width - 310, 88, width - 32, 130], fill=alert)
    draw.text((width - 296, 98), badge_text, fill="#FFFFFF", font=f_sub)

    # Main evidence panel
    panel_top = 196
    panel_bottom = 556
    draw.rounded_rectangle(
        [32, panel_top, width - 32, panel_bottom],
        radius=12,
        fill=panel,
        outline=border,
        width=2,
    )
    draw.text(
        (56, panel_top + 20),
        f"DETECTOR: {finding['detector']}  ({finding['code']})",
        fill=accent,
        font=f_mono,
    )
    draw.text(
        (56, panel_top + 52),
        f"LOCATION: {finding['location'] or 'unspecified'}",
        fill=muted,
        font=f_mono,
    )

    summary_lines = textwrap.wrap(str(finding["summary"]), width=82)[:4]
    sy = panel_top + 96
    for line in summary_lines:
        draw.text((56, sy), line, fill=text_col, font=f_mono)
        sy += 28

    # Reported values box
    reported = ", ".join(str(v) for v in finding.get("reported_values", [])[:6])
    draw.line([56, sy + 14, width - 56, sy + 14], fill=border, width=1)
    draw.text((56, sy + 28), f"REPORTED VALUES: {reported}", fill=text_col, font=f_small)
    log_fp = finding.get("log10_fp")
    fp_str = "exact impossibility" if log_fp is None or log_fp == float("-inf") else f"10^({log_fp})"
    draw.text((56, sy + 56), f"FALSE-POSITIVE BOUND: {fp_str}", fill=accent, font=f_small)
    draw.text((56, sy + 84), f"CAVEAT: {finding['caveat']}", fill=muted, font=f_small)

    # Footer bar
    draw.rectangle([0, height - 76, width, height], fill=panel)
    draw.line([0, height - 76, width, height - 76], fill=border, width=2)
    draw.text(
        (32, height - 62),
        f"sha256: {prov['data_sha256'][:16]}...  |  verify offline: python reproduce.py",
        fill=text_col,
        font=f_small,
    )
    draw.text(
        (32, height - 34),
        f"bundle: {verdict['bundle_id'][:16]}...  |  MACHINE CHECK - HUMAN REVIEW REQUIRED",
        fill=muted,
        font=f_small,
    )

    dest = output_path or (pack_dir / "evidence_card.png")
    buffer = io.BytesIO()
    img.save(buffer, format="PNG", optimize=True)
    write_atomic(dest, buffer.getvalue())
    return dest
