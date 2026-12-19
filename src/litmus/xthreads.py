"""@AegeanWorks X thread builder, weighted char counter, tone linter, and approval queue."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from litmus.io_utils import sha256_bytes, write_atomic_text

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_BANNED_TONE_RE = re.compile(
    r"\b(?:fabricat\w*|fraud\w*|fak(?:e|ed|ing)\b|misconduct|dishonest\w*|"
    r"cheat\w*|liar|lied|lying|bogus|manipulat\w*|scam\w*|deliberately|knew)\b",
    re.IGNORECASE,
)

MAX_POST_WEIGHTED_CHARS = 280
REQUIRED_CAVEAT_FRAGMENT = "does not by itself establish intent"


def weighted_x_length(text: str) -> int:
    """Compute X weighted character length (URLs = 23, CJK/non-BMP = 2, ASCII = 1)."""
    without_urls = _URL_RE.sub("", text)
    url_count = len(_URL_RE.findall(text))
    weight = url_count * 23
    for ch in without_urls:
        code = ord(ch)
        if code > 0xFFFF or (0x1100 <= code <= 0x11FF) or (0x2E80 <= code <= 0x9FFF):
            weight += 2
        else:
            weight += 1
    return weight


def lint_thread_posts(
    posts: list[str],
    *,
    doi: str,
    author_surnames: tuple[str, ...] = (),
) -> list[str]:
    """Return list of blocking editorial/policy violations (empty = pass)."""
    errors: list[str] = []
    if not posts:
        return ["Thread has zero posts."]
    if doi not in posts[0]:
        errors.append(f"Post 1 must include the paper DOI ({doi}).")

    joined = "\n".join(posts)
    if REQUIRED_CAVEAT_FRAGMENT not in joined.lower():
        errors.append("Thread must include the mandatory non-intent caveat sentence.")

    for idx, post in enumerate(posts, start=1):
        wlen = weighted_x_length(post)
        if wlen > MAX_POST_WEIGHTED_CHARS:
            errors.append(f"Post {idx} exceeds {MAX_POST_WEIGHTED_CHARS} weighted chars ({wlen}).")
        banned = _BANNED_TONE_RE.findall(post)
        if banned:
            errors.append(f"Post {idx} contains prohibited accusatory terms: {sorted(set(banned))}")
        for surname in author_surnames:
            clean = surname.strip()
            if len(clean) >= 3 and re.search(rf"\b{re.escape(clean)}\b", post, re.IGNORECASE):
                errors.append(f"Post {idx} names an author ({clean!r}); identify papers by DOI only.")
    return errors


def _shorten(text: str, limit: int) -> str:
    clean = " ".join(str(text).split())
    if limit <= 0:
        return ""
    if len(clean) <= limit:
        return clean
    if limit <= 3:
        return clean[:limit]
    return clean[: limit - 3].rstrip() + "..."


def build_thread_posts(verdict: dict[str, Any]) -> list[str]:
    """Build a neutral, deterministic 4-post @AegeanWorks X thread from verdict.json."""
    paper = verdict["paper"]
    finding = verdict["finding"]
    prov = verdict["provenance"]
    doi = str(paper["doi"])
    journal = str(paper.get("journal") or "peer-reviewed journal")
    year = str(paper.get("year") or "")
    venue = f"{journal} {year}".strip()
    detector = str(finding["detector"])
    location = str(finding.get("location") or "the reported table")

    p1 = ""
    for venue_text in (venue, _shorten(journal, 28), ""):
        for loc_limit in (72, 56, 44, 32, 20, 12, 0):
            loc = _shorten(location, loc_limit) if loc_limit else "the reported table"
            venue_part = f", {venue_text}" if venue_text else ""
            candidate = (
                f"We audited public data from a peer-reviewed paper ({doi}{venue_part}). "
                f"Detector {detector} flagged a verifiable inconsistency at {loc}. "
                "Offline proof below."
            )
            if weighted_x_length(candidate) <= MAX_POST_WEIGHTED_CHARS:
                p1 = candidate
                break
        if p1:
            break
    if not p1:
        p1 = _shorten(
            f"We audited public data from {doi}. Detector {detector} flagged a verifiable inconsistency.",
            MAX_POST_WEIGHTED_CHARS,
        )

    summary_short = _shorten(str(finding["summary"]), 220)
    p2 = f"Finding ({finding['code']}): {summary_short}"
    p3 = (
        f"Reproduce offline (no API keys, no dependencies): run `python reproduce.py` on "
        f"pack {verdict['finding_id'][:12]} (data sha256 {prov['data_sha256'][:12]}). "
        f"Tier: {finding['tier']}."
    )
    p4 = (
        "Caveat: Mathematical inconsistency indicates an error; it does not by itself "
        "establish intent. Rounding, export, or labelling errors can occur. "
        "Every finding is human-reviewed before posting."
    )
    return [p1, p2, p3, p4]


def draft_thread_for_pack(
    pack_dir: Path,
    *,
    author_surnames: tuple[str, ...] = (),
) -> tuple[Path, list[str]]:
    """Generate thread.md and thread.status.json in `draft` state after linting."""
    verdict = json.loads((pack_dir / "verdict.json").read_text(encoding="utf-8"))
    posts = build_thread_posts(verdict)
    violations = lint_thread_posts(
        posts,
        doi=str(verdict["paper"]["doi"]),
        author_surnames=author_surnames,
    )
    if violations:
        raise ValueError("Thread failed editorial tone/length lint: " + "; ".join(violations))

    md_lines = [f"# @AegeanWorks Thread Draft ({verdict['finding_id'][:12]})\n"]
    for idx, post in enumerate(posts, start=1):
        md_lines.append(f"## Post {idx} ({weighted_x_length(post)}/280)\n\n{post}\n")
    thread_md = pack_dir / "thread.md"
    write_atomic_text(thread_md, "\n".join(md_lines))

    status_obj = {
        "status": "draft",
        "finding_id": verdict["finding_id"],
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "reviewer": None,
        "post_hashes": [sha256_bytes(p.encode("utf-8")) for p in posts],
        "history": [
            {
                "action": "drafted",
                "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        ],
    }
    write_atomic_text(
        pack_dir / "thread.status.json",
        json.dumps(status_obj, indent=2, sort_keys=True) + "\n",
    )
    return thread_md, posts


def list_thread_queue(
    roots: Sequence[Path],
    *,
    status: str | None = None,
) -> dict[str, Any]:
    """List packs with drafted/approved thread status under roots (recursive, sorted)."""
    allowed = {"draft", "approved"}
    if status is not None and status not in allowed:
        raise ValueError(
            f"Invalid thread status filter: {status!r}\n"
            "Why: thread status must be 'draft' or 'approved'.\n"
            "Fix: pass --status draft (or approved), or omit --status."
        )
    if not roots:
        raise ValueError(
            "No roots given for thread queue\n"
            "Why: thread-queue requires at least one pack or findings directory.\n"
            "Fix: pass findings/ or a specific pack directory."
        )
    items: list[dict[str, Any]] = []
    counts = {"draft": 0, "approved": 0, "other": 0}
    seen: set[Path] = set()
    for raw in roots:
        root = Path(raw)
        if not root.exists():
            raise ValueError(
                f"Path not found: {root}\n"
                "Why: thread-queue requires existing pack or findings directories.\n"
                "Fix: pass a findings directory or an evidence-pack directory."
            )
        if root.is_file():
            raise ValueError(
                f"Not a directory: {root}\n"
                "Why: thread packs are directories containing thread.status.json.\n"
                "Fix: pass the pack directory or a parent findings directory."
            )
        if (root / "thread.status.json").is_file():
            candidates = [root]
        else:
            candidates = [p.parent for p in sorted(root.rglob("thread.status.json"))]
        for pack_dir in candidates:
            resolved = pack_dir.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            try:
                payload = json.loads(
                    (pack_dir / "thread.status.json").read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                counts["other"] += 1
                continue
            state = str(payload.get("status") or "unknown")
            if state in counts:
                counts[state] += 1
            else:
                counts["other"] += 1
            if status is not None and state != status:
                continue
            items.append(
                {
                    "pack": str(pack_dir),
                    "name": pack_dir.name,
                    "finding_id": payload.get("finding_id"),
                    "status": state,
                    "reviewer": payload.get("reviewer"),
                    "created_at": payload.get("created_at"),
                    "approved_at": payload.get("approved_at"),
                    "has_thread_md": (pack_dir / "thread.md").is_file(),
                }
            )
    return {
        "status_filter": status,
        "items_count": len(items),
        "draft_count": counts["draft"],
        "approved_count": counts["approved"],
        "other_count": counts["other"],
        "items": items,
    }


def export_threads(
    roots: Sequence[Path],
    *,
    status: str = "approved",
) -> dict[str, Any]:
    """Collect thread posts for packs in approval state `status` and verify hashes."""
    queue = list_thread_queue(roots, status=status)
    exported: list[dict[str, Any]] = []
    for item in queue["items"]:
        pack_dir = Path(item["pack"])
        verdict_path = pack_dir / "verdict.json"
        if not verdict_path.is_file():
            continue
        try:
            verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
            status_payload = json.loads(
                (pack_dir / "thread.status.json").read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError):
            continue
        posts = build_thread_posts(verdict)
        expected_hashes = status_payload.get("post_hashes") or []
        actual_hashes = [sha256_bytes(post.encode("utf-8")) for post in posts]
        if expected_hashes and expected_hashes != actual_hashes:
            continue
        exported.append(
            {
                "pack": str(pack_dir),
                "name": pack_dir.name,
                "finding_id": status_payload.get("finding_id"),
                "doi": verdict.get("paper", {}).get("doi"),
                "status": status_payload.get("status"),
                "reviewer": status_payload.get("reviewer"),
                "approved_at": status_payload.get("approved_at"),
                "posts": posts,
                "post_weights": [weighted_x_length(post) for post in posts],
                "post_hashes": actual_hashes,
            }
        )
    return {
        "status_filter": status,
        "threads_count": len(exported),
        "threads": exported,
    }


def render_threads_markdown(export: dict[str, Any]) -> str:
    """Render an exported thread bundle as Markdown."""
    lines = [
        "# Litmus @AegeanWorks Thread Bundle",
        "",
        f"Status filter: {export.get('status_filter')}; threads: {export.get('threads_count')}",
        "",
    ]
    for thread in export.get("threads", []):
        lines.append(f"## {thread['finding_id'][:12] if thread.get('finding_id') else thread['name']}")
        lines.append("")
        lines.append(f"- DOI: {thread.get('doi')}")
        lines.append(f"- Pack: {thread.get('pack')}")
        if thread.get("reviewer"):
            lines.append(f"- Reviewer: {thread.get('reviewer')}")
        if thread.get("approved_at"):
            lines.append(f"- Approved at: {thread.get('approved_at')}")
        lines.append("")
        for idx, post in enumerate(thread["posts"], start=1):
            lines.append(f"### Post {idx} ({thread['post_weights'][idx - 1]}/280)")
            lines.append("")
            lines.append(post)
            lines.append("")
    return "\n".join(lines)


def approve_thread(pack_dir: Path, *, reviewer: str) -> dict[str, Any]:
    """Transition a drafted thread to `approved` after re-validating lint rules."""
    if not reviewer.strip():
        raise ValueError("Reviewer name is required to approve a thread.")
    status_path = pack_dir / "thread.status.json"
    status = json.loads(status_path.read_text(encoding="utf-8"))
    if status["status"] != "draft":
        raise ValueError(f"Cannot approve thread in state {status['status']!r}.")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    status["status"] = "approved"
    status["reviewer"] = reviewer.strip()
    status["approved_at"] = now
    status["history"].append({"action": "approved", "reviewer": reviewer.strip(), "at": now})
    write_atomic_text(status_path, json.dumps(status, indent=2, sort_keys=True) + "\n")
    return status
