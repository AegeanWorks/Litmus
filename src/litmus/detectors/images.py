"""Conservative duplicate-image and duplicated-block forensics using Pillow."""

from __future__ import annotations

import hashlib
import io

from litmus.models import ConfidenceTier, Finding, PaperImage

IMAGE_BLOCK_SIZE = 32
MIN_IMAGE_SIDE = 64
MIN_BLOCK_RANGE = 16
MAX_BLOCK_PAIRS = 8
NEAR_DUP_MAX_DISTANCE = 2
_BLOCK_DUPLICATE_MIN_PAIRS = 2


def _decode_image(data: bytes):
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            rgb = img.convert("RGB")
            gray = img.convert("L")
            return rgb, gray
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as exc:
        raise ValueError(f"Unsupported image: {exc}") from exc


def _dhash(gray) -> str:
    from PIL import Image

    small = gray.resize((9, 8), Image.Resampling.BILINEAR)
    pixels = small.tobytes()
    value = 0
    for row in range(8):
        for col in range(8):
            left = pixels[row * 9 + col]
            right = pixels[row * 9 + col + 1]
            value = (value << 1) | (1 if left > right else 0)
    return f"{value:016x}"


def _dhash_distance(a_hex: str, b_hex: str) -> int:
    try:
        return (int(a_hex, 16) ^ int(b_hex, 16)).bit_count()
    except (ValueError, AttributeError):
        return 64


def _duplicate_block_pairs(gray) -> tuple[tuple[int, int, int, int], ...]:
    """Find exact identical non-overlapping grayscale block pairs within one image."""
    width, height = gray.size
    block = IMAGE_BLOCK_SIZE
    if width < MIN_IMAGE_SIDE or height < MIN_IMAGE_SIDE:
        return ()
    data = gray.tobytes()
    groups: dict[bytes, list[tuple[int, int]]] = {}
    for y in range(0, height - block + 1, block):
        for x in range(0, width - block + 1, block):
            rows = [data[(y + dy) * width + x : (y + dy) * width + x + block] for dy in range(block)]
            pixels = b"".join(rows)
            if max(pixels) - min(pixels) < MIN_BLOCK_RANGE:
                continue
            groups.setdefault(pixels, []).append((x, y))
    pairs: list[tuple[int, int, int, int]] = []
    for positions in groups.values():
        if len(positions) < 2:
            continue
        for i in range(len(positions)):
            for j in range(i + 1, len(positions)):
                x1, y1 = positions[i]
                x2, y2 = positions[j]
                pairs.append((x1, y1, x2, y2))
                if len(pairs) >= MAX_BLOCK_PAIRS:
                    return tuple(pairs)
    return tuple(pairs)


def build_paper_image(
    *,
    image_id: str,
    source_file: str,
    source_sha256: str,
    data: bytes,
) -> PaperImage:
    """Decode image bytes into a deterministic fingerprint record."""
    rgb, gray = _decode_image(data)
    width, height = rgb.size
    pixel_sha = hashlib.sha256(
        f"{width}x{height}:".encode("ascii") + rgb.tobytes()
    ).hexdigest()
    return PaperImage(
        image_id=image_id,
        source_file=source_file,
        source_sha256=source_sha256,
        width=width,
        height=height,
        pixel_sha256=pixel_sha,
        dhash=_dhash(gray),
        block_size=IMAGE_BLOCK_SIZE,
        identical_block_pairs=_duplicate_block_pairs(gray),
    )


def _pair_finding(
    a: PaperImage,
    b: PaperImage,
    *,
    code: str,
    tier: ConfidenceTier,
    summary: str,
    proof: dict[str, object],
    reported: tuple[str, ...],
) -> Finding:
    return Finding(
        detector="IMAGE_FORENSICS",
        code=code,
        tier=tier,
        summary=summary,
        location=f"{a.image_id} <-> {b.image_id}",
        log10_fp=None,
        reported_values=reported,
        proof=proof,
        public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
    )


def detect_image_anomalies(images: tuple[PaperImage, ...]) -> list[Finding]:
    """Flag byte/pixel-identical, perceptually near-duplicate, and block-duplicated images."""
    findings: list[Finding] = []
    for i in range(len(images)):
        for j in range(i + 1, len(images)):
            a, b = images[i], images[j]
            if a.image_id == b.image_id:
                continue
            base_proof: dict[str, object] = {
                "image_a_name": a.image_id,
                "image_b_name": b.image_id,
                "image_a_sha256": a.source_sha256,
                "image_b_sha256": b.source_sha256,
                "width": a.width,
                "height": a.height,
            }
            if a.source_sha256 == b.source_sha256:
                findings.append(
                    _pair_finding(
                        a,
                        b,
                        code="IMAGE_IDENTICAL_BYTES",
                        tier=ConfidenceTier.VERIFIED_ANOMALY,
                        summary=(
                            f"Supplementary images {a.image_id} and {b.image_id} are byte-identical "
                            f"(sha256={a.source_sha256[:16]})."
                        ),
                        proof=base_proof,
                        reported=(a.source_sha256[:16], b.source_sha256[:16]),
                    )
                )
                continue
            if (
                a.pixel_sha256 == b.pixel_sha256
                and a.width == b.width
                and a.height == b.height
            ):
                findings.append(
                    _pair_finding(
                        a,
                        b,
                        code="IMAGE_IDENTICAL_PIXELS",
                        tier=ConfidenceTier.VERIFIED_ANOMALY,
                        summary=(
                            f"Supplementary images {a.image_id} and {b.image_id} decode to identical "
                            f"{a.width}x{a.height} RGB pixels despite different files."
                        ),
                        proof={**base_proof, "pixel_sha256": a.pixel_sha256},
                        reported=(a.source_sha256[:16], b.source_sha256[:16]),
                    )
                )
                continue
            distance = _dhash_distance(a.dhash, b.dhash)
            if distance <= NEAR_DUP_MAX_DISTANCE:
                findings.append(
                    _pair_finding(
                        a,
                        b,
                        code="IMAGE_NEAR_DUPLICATE",
                        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
                        summary=(
                            f"Supplementary images {a.image_id} and {b.image_id} have dHash distance "
                            f"{distance}/64 (possible re-saved or re-scaled duplicate)."
                        ),
                        proof={
                            **base_proof,
                            "dhash_a": a.dhash,
                            "dhash_b": b.dhash,
                            "hamming_distance": distance,
                            "max_distance": NEAR_DUP_MAX_DISTANCE,
                        },
                        reported=(a.dhash, b.dhash),
                    )
                )
    for image in images:
        pairs = image.identical_block_pairs
        if len(pairs) < _BLOCK_DUPLICATE_MIN_PAIRS:
            continue
        findings.append(
            Finding(
                detector="IMAGE_FORENSICS",
                code="IMAGE_BLOCK_DUPLICATE",
                tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
                summary=(
                    f"Image {image.image_id} contains {len(pairs)} identical non-overlapping "
                    f"{image.block_size}x{image.block_size} grayscale block pairs."
                ),
                location=f"{image.image_id}:blocks",
                log10_fp=None,
                reported_values=tuple(f"({p[0]},{p[1]})=({p[2]},{p[3]})" for p in pairs[:4]),
                proof={
                    "image_sha256": image.source_sha256,
                    "pixel_sha256": image.pixel_sha256,
                    "block_size": image.block_size,
                    "block_pairs": [list(pair) for pair in pairs],
                },
                public_eligible=False,
            )
        )
    return findings
