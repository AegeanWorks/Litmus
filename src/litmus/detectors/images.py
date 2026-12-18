"""Conservative duplicate-image and duplicated-block forensics using Pillow."""

from __future__ import annotations

import hashlib
import io

from litmus.models import ConfidenceTier, Finding, PaperImage

IMAGE_BLOCK_SIZE = 32
BLOCK_SCAN_STRIDE = 16
MIN_IMAGE_SIDE = 64
MIN_BLOCK_RANGE = 16
MAX_BLOCK_PAIRS = 8
CROSS_BLOCK_MIN_PAIRS = 3
MAX_BLOCK_SCAN_PIXELS = 16_000_000
MAX_BLOCK_FINGERPRINTS = 60_000
NEAR_DUP_MAX_DISTANCE = 2
_BLOCK_DUPLICATE_MIN_PAIRS = 2
CLONE_GRID_MAX_SIDE = 160
CLONE_TILE = 32
CLONE_TILE_STRIDE = 16
CLONE_MIN_STD = 8.0
CLONE_MIN_NCC = 0.985
CLONE_MAX_GRID_MAE = 5.0
CLONE_PEAK_MARGIN = 0.01
CLONE_PEAK_EXCLUDE = 3
CLONE_WITHIN_MAX_TILES = 20
CLONE_CROSS_MAX_TILES = 20
CLONE_COVERAGE_CELLS = 4
CLONE_PAIR_SCALE_TOLERANCE = 0.02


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


def _scan_block_fingerprints(gray) -> tuple[tuple[str, int, int], ...]:
    """Scan overlapping 32x32 grayscale blocks on a 16px stride and hash distinctive ones."""
    import numpy as np

    width, height = gray.size
    block = IMAGE_BLOCK_SIZE
    if width < MIN_IMAGE_SIDE or height < MIN_IMAGE_SIDE:
        return ()
    if width * height > MAX_BLOCK_SCAN_PIXELS:
        return ()
    arr = np.asarray(gray, dtype=np.uint8)
    fingerprints: list[tuple[str, int, int]] = []
    for y in range(0, height - block + 1, BLOCK_SCAN_STRIDE):
        for x in range(0, width - block + 1, BLOCK_SCAN_STRIDE):
            patch = arr[y : y + block, x : x + block]
            if int(patch.max()) - int(patch.min()) < MIN_BLOCK_RANGE:
                continue
            digest = hashlib.blake2b(patch.tobytes(), digest_size=16).hexdigest()
            fingerprints.append((digest, x, y))
            if len(fingerprints) >= MAX_BLOCK_FINGERPRINTS:
                return tuple(fingerprints)
    return tuple(fingerprints)


def _duplicate_block_pairs(
    fingerprints: tuple[tuple[str, int, int], ...],
) -> tuple[tuple[int, int, int, int], ...]:
    """Find identical block pairs at non-overlapping positions within one image."""
    block = IMAGE_BLOCK_SIZE
    groups: dict[str, list[tuple[int, int]]] = {}
    for digest, x, y in fingerprints:
        groups.setdefault(digest, []).append((x, y))
    pairs: list[tuple[int, int, int, int]] = []
    for positions in groups.values():
        if len(positions) < 2:
            continue
        for i in range(len(positions)):
            for j in range(i + 1, len(positions)):
                x1, y1 = positions[i]
                x2, y2 = positions[j]
                if abs(x1 - x2) < block and abs(y1 - y2) < block:
                    continue
                pairs.append((x1, y1, x2, y2))
                if len(pairs) >= MAX_BLOCK_PAIRS:
                    return tuple(pairs)
    return tuple(pairs)


def _build_clone_grid(gray) -> tuple[bytes, int, int]:
    """Downsample grayscale to a bounded grid used for shift-tolerant clone correlation."""
    from PIL import Image

    width, height = gray.size
    if width < MIN_IMAGE_SIDE or height < MIN_IMAGE_SIDE:
        return b"", 0, 0
    if width * height > MAX_BLOCK_SCAN_PIXELS:
        return b"", 0, 0
    scale = min(1.0, CLONE_GRID_MAX_SIDE / max(width, height))
    if scale < 1.0:
        grid_w = max(1, round(width * scale))
        grid_h = max(1, round(height * scale))
        small = gray.resize((grid_w, grid_h), Image.Resampling.BILINEAR)
    else:
        grid_w, grid_h = width, height
        small = gray
    return small.tobytes(), grid_w, grid_h


def _grid_array(image: PaperImage):
    import numpy as np

    if not image.gray_grid or image.grid_width <= 0 or image.grid_height <= 0:
        return None
    expected = image.grid_width * image.grid_height
    if len(image.gray_grid) != expected:
        return None
    return np.frombuffer(image.gray_grid, dtype=np.uint8).reshape(
        image.grid_height, image.grid_width
    ).astype(np.float32)


def _ncc_map(image, template):
    """Return normalized cross-correlation of a template over every valid position."""
    import numpy as np
    from scipy.signal import fftconvolve

    th, tw = template.shape
    H, W = image.shape
    if th > H or tw > W or th <= 1 or tw <= 1:
        return None
    img = image.astype(np.float64)
    t = template.astype(np.float64)
    t = t - t.mean()
    t_std = float(np.sqrt(np.sum(t * t)))
    if t_std < 1e-6:
        return None
    corr = fftconvolve(img, t[::-1, ::-1], mode="valid")
    n = th * tw
    ii = np.zeros((H + 1, W + 1), dtype=np.float64)
    ii[1:, 1:] = np.cumsum(np.cumsum(img, axis=0), axis=1)
    ii2 = np.zeros((H + 1, W + 1), dtype=np.float64)
    ii2[1:, 1:] = np.cumsum(np.cumsum(img * img, axis=0), axis=1)
    sum_i = ii[th:, tw:] - ii[:-th, tw:] - ii[th:, :-tw] + ii[:-th, :-tw]
    sum_i2 = ii2[th:, tw:] - ii2[:-th, tw:] - ii2[th:, :-tw] + ii2[:-th, :-tw]
    var = np.maximum(sum_i2 - (sum_i * sum_i) / n, 0.0)
    denom = t_std * np.sqrt(var)
    out = np.zeros_like(corr)
    valid = denom > 1e-9
    out[valid] = corr[valid] / denom[valid]
    return out


def _select_clone_tiles(grid, limit: int) -> list[tuple[int, int, float]]:
    """Pick high-variance tiles spread across spatial cells plus the strongest global tiles."""
    th = tw = CLONE_TILE
    H, W = grid.shape
    if H < th or W < tw:
        return []
    candidates: list[tuple[float, int, int]] = []
    for y in range(0, H - th + 1, CLONE_TILE_STRIDE):
        for x in range(0, W - tw + 1, CLONE_TILE_STRIDE):
            tile = grid[y : y + th, x : x + tw]
            std = float(tile.std())
            if std >= CLONE_MIN_STD:
                candidates.append((std, x, y))
    if not candidates:
        return []
    candidates.sort(key=lambda item: (-item[0], item[2], item[1]))
    cells = CLONE_COVERAGE_CELLS
    cell_w = max(1, (W + cells - 1) // cells)
    cell_h = max(1, (H + cells - 1) // cells)
    selected: list[tuple[float, int, int]] = []
    selected_positions: set[tuple[int, int]] = set()
    cell_best: dict[tuple[int, int], tuple[float, int, int]] = {}
    for std, x, y in candidates:
        key = (min(cells - 1, x // cell_w), min(cells - 1, y // cell_h))
        if key not in cell_best:
            cell_best[key] = (std, x, y)
    for item in cell_best.values():
        selected.append(item)
        selected_positions.add((item[1], item[2]))
    for item in candidates:
        if len(selected) >= limit:
            break
        if (item[1], item[2]) not in selected_positions:
            selected.append(item)
            selected_positions.add((item[1], item[2]))
    selected.sort(key=lambda item: (-item[0], item[2], item[1]))
    return [(x, y, std) for std, x, y in selected[:limit]]


def _match_clone_tile(
    search_grid,
    template,
    *,
    source: tuple[int, int] | None,
) -> tuple[int, int, float, float, float] | None:
    """Find best template match; optionally exclude positions overlapping the source tile."""
    import numpy as np

    ncc = _ncc_map(search_grid, template)
    if ncc is None:
        return None
    th, tw = template.shape
    oh, ow = ncc.shape
    candidates = ncc.astype(np.float64)
    if source is not None:
        tx, ty = source
        yy, xx = np.mgrid[0:oh, 0:ow]
        overlap = (np.abs(xx - tx) < tw) & (np.abs(yy - ty) < th)
        candidates = np.where(overlap, -2.0, candidates)
    flat = int(np.argmax(candidates))
    by, bx = divmod(flat, ow)
    best = float(candidates[by, bx])
    if best <= -1.0:
        return None
    second_map = candidates.copy()
    y0 = max(0, by - CLONE_PEAK_EXCLUDE)
    y1 = min(oh, by + CLONE_PEAK_EXCLUDE + 1)
    x0 = max(0, bx - CLONE_PEAK_EXCLUDE)
    x1 = min(ow, bx + CLONE_PEAK_EXCLUDE + 1)
    second_map[y0:y1, x0:x1] = -2.0
    second = float(second_map.max()) if second_map.size else -2.0
    if second <= -1.5:
        second = -1.0
    matched = search_grid[by : by + th, bx : bx + tw]
    mae = float(np.mean(np.abs(matched - template)))
    return bx, by, best, mae, best - second


def _grid_patch_sha(grid, x: int, y: int) -> str:
    import numpy as np

    th = tw = CLONE_TILE
    patch = np.ascontiguousarray(grid[y : y + th, x : x + tw].astype(np.uint8))
    return hashlib.blake2b(patch.tobytes(), digest_size=32).hexdigest()


def _validate_clone_candidate(
    ncc: float, mae: float, margin: float
) -> bool:
    return (
        ncc >= CLONE_MIN_NCC
        and mae <= CLONE_MAX_GRID_MAE
        and margin >= CLONE_PEAK_MARGIN
    )


def _within_shifted_clone(image: PaperImage, grid) -> Finding | None:
    tiles = _select_clone_tiles(grid, CLONE_WITHIN_MAX_TILES)
    best: tuple[float, float, float, int, int, int, int] | None = None
    for tx, ty, _std in tiles:
        template = grid[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
        match = _match_clone_tile(grid, template, source=(tx, ty))
        if match is None:
            continue
        bx, by, ncc, mae, margin = match
        if not _validate_clone_candidate(ncc, mae, margin):
            continue
        candidate = (ncc, -mae, margin, tx, ty, bx, by)
        if best is None or candidate > best:
            best = candidate
    if best is None:
        return None
    ncc, neg_mae, margin, tx, ty, bx, by = best
    mae = -neg_mae
    tile_sha = _grid_patch_sha(grid, tx, ty)
    match_sha = _grid_patch_sha(grid, bx, by)
    return Finding(
        detector="IMAGE_FORENSICS",
        code="IMAGE_SHIFTED_CLONE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Image {image.image_id} contains an offset-shifted match: decoded "
            f"{CLONE_TILE}x{CLONE_TILE} tile at ({tx},{ty}) correlates with ({bx},{by}) "
            f"on the {image.grid_width}x{image.grid_height} analysis grid "
            f"(NCC={ncc:.4f}, grid MAE={mae:.2f}, peak margin={margin:.4f})."
        ),
        location=f"{image.image_id}:shifted",
        log10_fp=None,
        reported_values=(f"({tx},{ty})=({bx},{by})", f"NCC={ncc:.4f}", f"MAE={mae:.2f}"),
        proof={
            "image_sha256": image.source_sha256,
            "pixel_sha256": image.pixel_sha256,
            "grid_width": image.grid_width,
            "grid_height": image.grid_height,
            "grid_max_side": CLONE_GRID_MAX_SIDE,
            "tile_size": CLONE_TILE,
            "tile_x": tx,
            "tile_y": ty,
            "match_x": bx,
            "match_y": by,
            "ncc": round(ncc, 5),
            "grid_mae": round(mae, 4),
            "peak_margin": round(margin, 5),
            "tile_a_sha256": tile_sha,
            "tile_b_sha256": match_sha,
        },
        public_eligible=False,
    )


def _grids_scale_compatible(a: PaperImage, b: PaperImage, grid_a, grid_b) -> bool:
    if grid_a.shape != grid_b.shape:
        return False
    sx_a = a.width / grid_a.shape[1]
    sx_b = b.width / grid_b.shape[1]
    sy_a = a.height / grid_a.shape[0]
    sy_b = b.height / grid_b.shape[0]
    for left, right in ((sx_a, sx_b), (sy_a, sy_b)):
        if abs(left - right) > CLONE_PAIR_SCALE_TOLERANCE * max(left, right):
            return False
    return True


def _cross_shifted_clone(
    a: PaperImage, b: PaperImage, grid_a, grid_b
) -> Finding | None:
    best: tuple[float, float, float, int, int, int, int, bool] | None = None
    for template_image, search_image, template_grid, search_grid, forward in (
        (a, b, grid_a, grid_b, True),
        (b, a, grid_b, grid_a, False),
    ):
        tiles = _select_clone_tiles(template_grid, CLONE_CROSS_MAX_TILES)
        for tx, ty, _std in tiles:
            template = template_grid[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
            match = _match_clone_tile(search_grid, template, source=None)
            if match is None:
                continue
            bx, by, ncc, mae, margin = match
            if not _validate_clone_candidate(ncc, mae, margin):
                continue
            candidate = (ncc, -mae, margin, tx, ty, bx, by, forward)
            if best is None or candidate > best:
                best = candidate
    if best is None:
        return None
    ncc, neg_mae, margin, tx, ty, bx, by, forward = best
    mae = -neg_mae
    if forward:
        tile_sha = _grid_patch_sha(grid_a, tx, ty)
        match_sha = _grid_patch_sha(grid_b, bx, by)
    else:
        tile_sha = _grid_patch_sha(grid_b, tx, ty)
        match_sha = _grid_patch_sha(grid_a, bx, by)
    return _pair_finding(
        a,
        b,
        code="IMAGE_SHIFTED_CLONE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Supplementary images {a.image_id} and {b.image_id} share an offset-shifted match: "
            f"decoded {CLONE_TILE}x{CLONE_TILE} tile at ({tx},{ty}) in "
            f"{a.image_id if forward else b.image_id} correlates with ({bx},{by}) in "
            f"{b.image_id if forward else a.image_id} "
            f"(NCC={ncc:.4f}, grid MAE={mae:.2f}, peak margin={margin:.4f})."
        ),
        proof={
            "image_a_name": a.image_id,
            "image_b_name": b.image_id,
            "image_a_sha256": a.source_sha256,
            "image_b_sha256": b.source_sha256,
            "width": a.width,
            "height": a.height,
            "width_b": b.width,
            "height_b": b.height,
            "grid_width": a.grid_width,
            "grid_height": a.grid_height,
            "grid_max_side": CLONE_GRID_MAX_SIDE,
            "tile_size": CLONE_TILE,
            "tile_x": tx,
            "tile_y": ty,
            "match_x": bx,
            "match_y": by,
            "tile_side": "a" if forward else "b",
            "ncc": round(ncc, 5),
            "grid_mae": round(mae, 4),
            "peak_margin": round(margin, 5),
            "tile_a_sha256": tile_sha,
            "tile_b_sha256": match_sha,
        },
        reported=(f"({tx},{ty})=({bx},{by})", f"NCC={ncc:.4f}", f"MAE={mae:.2f}"),
        location_suffix=":shifted",
    )


def _cross_block_pairs(
    a: PaperImage,
    b: PaperImage,
) -> tuple[tuple[int, int, int, int], ...]:
    """Find identical block fingerprints shared between two different images."""
    if not a.block_fingerprints or not b.block_fingerprints:
        return ()
    lookup: dict[str, list[tuple[int, int]]] = {}
    for digest, x, y in b.block_fingerprints:
        lookup.setdefault(digest, []).append((x, y))
    pairs: list[tuple[int, int, int, int]] = []
    for digest, ax, ay in a.block_fingerprints:
        for bx, by in lookup.get(digest, ()):
            pairs.append((ax, ay, bx, by))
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
    fingerprints = _scan_block_fingerprints(gray)
    grid_bytes, grid_width, grid_height = _build_clone_grid(gray)
    return PaperImage(
        image_id=image_id,
        source_file=source_file,
        source_sha256=source_sha256,
        width=width,
        height=height,
        pixel_sha256=pixel_sha,
        dhash=_dhash(gray),
        block_size=IMAGE_BLOCK_SIZE,
        identical_block_pairs=_duplicate_block_pairs(fingerprints),
        block_fingerprints=fingerprints,
        gray_grid=grid_bytes,
        grid_width=grid_width,
        grid_height=grid_height,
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
    location_suffix: str = "",
) -> Finding:
    return Finding(
        detector="IMAGE_FORENSICS",
        code=code,
        tier=tier,
        summary=summary,
        location=f"{a.image_id} <-> {b.image_id}{location_suffix}",
        log10_fp=None,
        reported_values=reported,
        proof=proof,
        public_eligible=(tier == ConfidenceTier.VERIFIED_ANOMALY),
    )


def detect_image_anomalies(images: tuple[PaperImage, ...]) -> list[Finding]:
    """Flag byte/pixel-identical, perceptually near-duplicate, and block-duplicated images."""
    findings: list[Finding] = []
    handled_pairs: set[tuple[int, int]] = set()
    grids = [_grid_array(image) for image in images]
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
                handled_pairs.add((i, j))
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
                handled_pairs.add((i, j))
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
                handled_pairs.add((i, j))
                continue
            cross_pairs = _cross_block_pairs(a, b)
            if len(cross_pairs) >= CROSS_BLOCK_MIN_PAIRS:
                findings.append(
                    _pair_finding(
                        a,
                        b,
                        code="IMAGE_CROSS_BLOCK_DUPLICATE",
                        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
                        summary=(
                            f"Supplementary images {a.image_id} and {b.image_id} share "
                            f"{len(cross_pairs)} identical {a.block_size}x{a.block_size} grayscale "
                            "block fingerprints (possible shared or copied panel region)."
                        ),
                        proof={
                            **base_proof,
                            "width_b": b.width,
                            "height_b": b.height,
                            "block_size": a.block_size,
                            "scan_stride": BLOCK_SCAN_STRIDE,
                            "block_pairs": [list(pair) for pair in cross_pairs],
                        },
                        reported=tuple(
                            f"({p[0]},{p[1]})=({p[2]},{p[3]})" for p in cross_pairs[:4]
                        ),
                        location_suffix=":blocks",
                    )
                )
                handled_pairs.add((i, j))
                continue
    for i in range(len(images)):
        for j in range(i + 1, len(images)):
            if (i, j) in handled_pairs:
                continue
            a, b = images[i], images[j]
            if a.image_id == b.image_id:
                continue
            if grids[i] is None or grids[j] is None:
                continue
            if not _grids_scale_compatible(a, b, grids[i], grids[j]):
                continue
            shifted = _cross_shifted_clone(a, b, grids[i], grids[j])
            if shifted is not None:
                findings.append(shifted)
    for idx, image in enumerate(images):
        pairs = image.identical_block_pairs
        if len(pairs) >= _BLOCK_DUPLICATE_MIN_PAIRS:
            findings.append(
                Finding(
                    detector="IMAGE_FORENSICS",
                    code="IMAGE_BLOCK_DUPLICATE",
                    tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
                    summary=(
                        f"Image {image.image_id} contains {len(pairs)} identical non-overlapping "
                        f"{image.block_size}x{image.block_size} grayscale block pairs "
                        f"(overlapping-window scan, stride {BLOCK_SCAN_STRIDE}px)."
                    ),
                    location=f"{image.image_id}:blocks",
                    log10_fp=None,
                    reported_values=tuple(f"({p[0]},{p[1]})=({p[2]},{p[3]})" for p in pairs[:4]),
                    proof={
                        "image_sha256": image.source_sha256,
                        "pixel_sha256": image.pixel_sha256,
                        "block_size": image.block_size,
                        "scan_stride": BLOCK_SCAN_STRIDE,
                        "block_pairs": [list(pair) for pair in pairs],
                    },
                    public_eligible=False,
                )
            )
            continue
        grid = grids[idx]
        if grid is None:
            continue
        shifted_within = _within_shifted_clone(image, grid)
        if shifted_within is not None:
            findings.append(shifted_within)
    return findings
