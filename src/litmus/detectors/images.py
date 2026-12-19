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
CLONE_GRID_MAX_SIDE = 256
CLONE_TILE = 32
CLONE_TILE_STRIDE = 16
CLONE_MIN_STD = 8.0
CLONE_MIN_NCC = 0.985
CLONE_MAX_GRID_MAE = 5.0
CLONE_PEAK_MARGIN = 0.01
CLONE_PEAK_EXCLUDE = 3
CLONE_WITHIN_MAX_TILES = 36
CLONE_CROSS_MAX_TILES = 36
CLONE_COVERAGE_CELLS = 6
CLONE_PAIR_SCALE_TOLERANCE = 0.02
CLONE_NORMALIZED_MIN_NCC = 0.96
CLONE_NORMALIZED_MAX_MAE = 8.0
CLONE_NORMALIZED_PEAK_MARGIN = 0.08
CLONE_RESCALE_SCALES = (0.67, 0.75, 0.85, 1.2, 1.33, 1.5)
CLONE_RESCALE_MIN_NCC = 0.97
CLONE_RESCALE_MAX_MAE = 8.0
CLONE_RESCALE_PEAK_MARGIN = 0.05
CLONE_RESCALE_TILE_LIMIT = 64
CLONE_ORIENTATION_TILE_LIMIT = 64
CLONE_ORIENTATION_COVERAGE_CELLS = 8
CLONE_ORIENTATION_MIN_NCC = 0.985
CLONE_ORIENTATION_MAX_MAE = 5.0
CLONE_ORIENTATION_PEAK_MARGIN = 0.02
CLONE_ORIENTATION_TRANSFORMS = (
    "fliplr",
    "flipud",
    "rot90",
    "rot180",
    "rot270",
    "transpose",
    "antitranspose",
)
CLONE_CROSS_ORIENTATION_TILES = 16
CLONE_CROSS_ORIENTATION_MIN_NCC = 0.96
CLONE_CROSS_ORIENTATION_MAX_MAE = 8.0
CLONE_CROSS_ORIENTATION_PEAK_MARGIN = 0.05
CLONE_AFFINE_ANGLES = (-10, -5, 5, 10)
CLONE_AFFINE_INNER = 26
CLONE_AFFINE_TILE_LIMIT = 64
CLONE_AFFINE_MIN_NCC = 0.95
CLONE_AFFINE_MAX_MAE = 8.0
CLONE_AFFINE_PEAK_MARGIN = 0.05
CLONE_CROSS_AFFINE_TILES = 48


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


class _NccEngine:
    """Reusable normalized cross-correlation engine for one search grid."""

    def __init__(self, image) -> None:
        import numpy as np
        from scipy import fft as sfft

        self.image = image.astype(np.float64)
        self.H, self.W = image.shape
        fft_shape = (
            sfft.next_fast_len(self.H + 64, real=True),
            sfft.next_fast_len(self.W + 64, real=True),
        )
        self.fft_shape = fft_shape
        self.image_fft = sfft.rfft2(self.image, s=self.fft_shape)
        self.ii = np.zeros((self.H + 1, self.W + 1), dtype=np.float64)
        self.ii[1:, 1:] = np.cumsum(np.cumsum(self.image, axis=0), axis=1)
        self.ii2 = np.zeros((self.H + 1, self.W + 1), dtype=np.float64)
        self.ii2[1:, 1:] = np.cumsum(np.cumsum(self.image * self.image, axis=0), axis=1)

    def map(self, template):
        import numpy as np
        from scipy import fft as sfft

        th, tw = template.shape
        if th > self.H or tw > self.W or th <= 1 or tw <= 1:
            return None
        t = template.astype(np.float64)
        t = t - t.mean()
        t_std = float(np.sqrt(np.sum(t * t)))
        if t_std < 1e-6:
            return None
        tf = sfft.rfft2(t[::-1, ::-1], s=self.fft_shape)
        corr = sfft.irfft2(self.image_fft * tf, s=self.fft_shape)
        corr = corr[th - 1 : self.H, tw - 1 : self.W]
        n = th * tw
        sum_i = self.ii[th:, tw:] - self.ii[:-th, tw:] - self.ii[th:, :-tw] + self.ii[:-th, :-tw]
        sum_i2 = self.ii2[th:, tw:] - self.ii2[:-th, tw:] - self.ii2[th:, :-tw] + self.ii2[:-th, :-tw]
        var = np.maximum(sum_i2 - (sum_i * sum_i) / n, 0.0)
        denom = t_std * np.sqrt(var)
        out = np.zeros_like(corr)
        valid = denom > 1e-9
        out[valid] = corr[valid] / denom[valid]
        return out


def _ncc_map(image, template):
    """Return normalized cross-correlation of a template over every valid position."""
    return _NccEngine(image).map(template)


def _select_clone_tiles(
    grid,
    limit: int,
    *,
    cells: int = CLONE_COVERAGE_CELLS,
) -> list[tuple[int, int, float]]:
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
    return [(x, y, std) for std, x, y in selected]


def _tiled_clone_tiles(grid, limit: int) -> list[tuple[int, int, float]]:
    """Non-overlapping 32px tiling covering the whole grid; guarantees full image coverage."""
    th = tw = CLONE_TILE
    H, W = grid.shape
    if H < th or W < tw:
        return []
    tiles: list[tuple[float, int, int]] = []
    for y in range(0, H - th + 1, th):
        for x in range(0, W - tw + 1, tw):
            std = float(grid[y : y + th, x : x + tw].std())
            if std >= CLONE_MIN_STD:
                tiles.append((std, x, y))
    tiles.sort(key=lambda item: (-item[0], item[2], item[1]))
    return [(x, y, std) for std, x, y in tiles[:limit]]


def _resize_grid_patch(template, width: int, height: int):
    import numpy as np
    from PIL import Image

    img = Image.fromarray(template.clip(0, 255).astype("uint8"), mode="L")
    resized = img.resize((width, height), Image.Resampling.BILINEAR)
    return np.asarray(resized, dtype=np.float32)


def _match_clone_tile(
    search_grid,
    template,
    *,
    source: tuple[int, int] | None,
    source_size: tuple[int, int] | None = None,
    engine: _NccEngine | None = None,
) -> tuple[int, int, float, float, float] | None:
    """Find best template match; optionally exclude positions overlapping the source tile."""
    import numpy as np

    candidates = engine.map(template) if engine is not None else _ncc_map(search_grid, template)
    if candidates is None:
        return None
    th, tw = template.shape
    oh, ow = candidates.shape
    if source is not None:
        tx, ty = source
        stw, sth = source_size if source_size is not None else (tw, th)
        y0 = max(0, ty - sth + 1)
        y1 = min(oh, ty + sth)
        x0 = max(0, tx - stw + 1)
        x1 = min(ow, tx + stw)
        if y0 < y1 and x0 < x1:
            candidates[y0:y1, x0:x1] = -2.0
    flat = int(np.argmax(candidates))
    by, bx = divmod(flat, ow)
    best = float(candidates[by, bx])
    if best <= -1.0:
        return None
    ey = min(oh, by + CLONE_PEAK_EXCLUDE + 1)
    bx0 = max(0, bx - CLONE_PEAK_EXCLUDE)
    bx1 = min(ow, bx + CLONE_PEAK_EXCLUDE + 1)
    by0 = max(0, by - CLONE_PEAK_EXCLUDE)
    second = -2.0
    if by0 > 0:
        second = max(second, float(candidates[:by0, :].max()))
    if ey < oh:
        second = max(second, float(candidates[ey:, :].max()))
    if bx0 > 0:
        second = max(second, float(candidates[by0:ey, :bx0].max()))
    if bx1 < ow:
        second = max(second, float(candidates[by0:ey, bx1:].max()))
    if second <= -1.5:
        second = -1.0
    matched = search_grid[by : by + th, bx : bx + tw]
    mae = float(np.mean(np.abs(matched - template)))
    return bx, by, best, mae, best - second


def _grid_patch_sha(grid, x: int, y: int, width: int = CLONE_TILE, height: int = CLONE_TILE) -> str:
    import numpy as np

    patch = np.ascontiguousarray(grid[y : y + height, x : x + width].astype(np.uint8))
    return hashlib.blake2b(patch.tobytes(), digest_size=32).hexdigest()


def _validate_clone_candidate(
    ncc: float, mae: float, margin: float
) -> bool:
    return (
        ncc >= CLONE_MIN_NCC
        and mae <= CLONE_MAX_GRID_MAE
        and margin >= CLONE_PEAK_MARGIN
    )


def _orientation_variants(tile):
    """Yield the seven non-identity dihedral orientations of a square tile."""
    import numpy as np

    yield "fliplr", np.ascontiguousarray(np.fliplr(tile))
    yield "flipud", np.ascontiguousarray(np.flipud(tile))
    yield "rot90", np.ascontiguousarray(np.rot90(tile, 1))
    yield "rot180", np.ascontiguousarray(np.rot90(tile, 2))
    yield "rot270", np.ascontiguousarray(np.rot90(tile, 3))
    yield "transpose", np.ascontiguousarray(tile.T)
    yield "antitranspose", np.ascontiguousarray(np.flipud(np.rot90(tile, 1)))


def _within_orientation_clone(image: PaperImage, grid) -> Finding | None:
    tiles = _select_clone_tiles(
        grid,
        CLONE_ORIENTATION_TILE_LIMIT,
        cells=CLONE_ORIENTATION_COVERAGE_CELLS,
    )
    engine = _NccEngine(grid)
    best: tuple[float, float, float, str, int, int, int, int] | None = None
    for tx, ty, _std in tiles:
        tile = grid[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
        for name, variant in _orientation_variants(tile):
            match = _match_clone_tile(
                grid,
                variant,
                source=(tx, ty),
                source_size=(CLONE_TILE, CLONE_TILE),
                engine=engine,
            )
            if match is None:
                continue
            bx, by, ncc, mae, margin = match
            if _rects_overlap(tx, ty, CLONE_TILE, CLONE_TILE, bx, by, CLONE_TILE, CLONE_TILE):
                continue
            if (
                ncc < CLONE_ORIENTATION_MIN_NCC
                or mae > CLONE_ORIENTATION_MAX_MAE
                or margin < CLONE_ORIENTATION_PEAK_MARGIN
            ):
                continue
            candidate = (ncc, -mae, margin, name, tx, ty, bx, by)
            if best is None or candidate > best:
                best = candidate
    if best is None:
        return None
    ncc, neg_mae, margin, name, tx, ty, bx, by = best
    mae = -neg_mae
    tile_sha = _grid_patch_sha(grid, tx, ty)
    match_sha = _grid_patch_sha(grid, bx, by)
    return Finding(
        detector="IMAGE_FORENSICS",
        code="IMAGE_ORIENTATION_CLONE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Image {image.image_id} contains an orientation-cloned region: "
            f"{CLONE_TILE}x{CLONE_TILE} tile at ({tx},{ty}) transformed by {name} correlates "
            f"with ({bx},{by}) on the {image.grid_width}x{image.grid_height} analysis grid "
            f"(NCC={ncc:.4f}, grid MAE={mae:.2f}, peak margin={margin:.4f})."
        ),
        location=f"{image.image_id}:oriented",
        log10_fp=None,
        reported_values=(f"({tx},{ty})=({bx},{by})", f"transform={name}", f"NCC={ncc:.4f}"),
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
            "transform": name,
            "ncc": round(ncc, 5),
            "grid_mae": round(mae, 4),
            "peak_margin": round(margin, 5),
            "tile_a_sha256": tile_sha,
            "tile_b_sha256": match_sha,
        },
        public_eligible=False,
    )


def _cross_orientation_clone(
    a: PaperImage, b: PaperImage, grid_a, grid_b
) -> Finding | None:
    tiles = _select_clone_tiles(grid_a, CLONE_CROSS_ORIENTATION_TILES)
    engine_b = _NccEngine(grid_b)
    best: tuple[float, float, float, str, int, int, int, int] | None = None
    for tx, ty, _std in tiles:
        tile = grid_a[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
        for name, variant in _orientation_variants(tile):
            match = _match_clone_tile(grid_b, variant, source=None, engine=engine_b)
            if match is None:
                continue
            bx, by, ncc, mae, margin = match
            if (
                ncc < CLONE_CROSS_ORIENTATION_MIN_NCC
                or mae > CLONE_CROSS_ORIENTATION_MAX_MAE
                or margin < CLONE_CROSS_ORIENTATION_PEAK_MARGIN
            ):
                continue
            candidate = (ncc, -mae, margin, name, tx, ty, bx, by)
            if best is None or candidate > best:
                best = candidate
    if best is None:
        return None
    ncc, neg_mae, margin, name, tx, ty, bx, by = best
    mae = -neg_mae
    tile_sha = _grid_patch_sha(grid_a, tx, ty)
    match_sha = _grid_patch_sha(grid_b, bx, by)
    return _pair_finding(
        a,
        b,
        code="IMAGE_ORIENTATION_CLONE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Supplementary images {a.image_id} and {b.image_id} share an orientation-cloned "
            f"region: {CLONE_TILE}x{CLONE_TILE} tile at ({tx},{ty}) in {a.image_id} transformed "
            f"by {name} correlates with ({bx},{by}) in {b.image_id} "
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
            "grid_a_width": a.grid_width,
            "grid_a_height": a.grid_height,
            "grid_b_width": b.grid_width,
            "grid_b_height": b.grid_height,
            "grid_max_side": CLONE_GRID_MAX_SIDE,
            "tile_size": CLONE_TILE,
            "tile_x": tx,
            "tile_y": ty,
            "match_x": bx,
            "match_y": by,
            "transform": name,
            "ncc": round(ncc, 5),
            "grid_mae": round(mae, 4),
            "peak_margin": round(margin, 5),
            "tile_a_sha256": tile_sha,
            "tile_b_sha256": match_sha,
        },
        reported=(f"({tx},{ty})=({bx},{by})", f"transform={name}", f"NCC={ncc:.4f}"),
        location_suffix=":oriented",
    )


def _affine_variants(tile):
    """Yield small-angle rotations of the central crop of a square tile."""
    import numpy as np
    from PIL import Image

    img = Image.fromarray(tile.clip(0, 255).astype("uint8"), mode="L")
    off = (CLONE_TILE - CLONE_AFFINE_INNER) // 2
    for angle in CLONE_AFFINE_ANGLES:
        rotated = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)
        arr = np.asarray(rotated, dtype=np.float32)
        yield (
            f"rot{angle:+d}deg",
            angle,
            np.ascontiguousarray(arr[off : off + CLONE_AFFINE_INNER, off : off + CLONE_AFFINE_INNER]),
        )


def _within_affine_clone(image: PaperImage, grid) -> Finding | None:
    tiles = _tiled_clone_tiles(grid, CLONE_AFFINE_TILE_LIMIT)
    engine = _NccEngine(grid)
    inner = CLONE_AFFINE_INNER
    best: tuple[float, float, float, str, int, int, int, int] | None = None
    for tx, ty, _std in tiles:
        tile = grid[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
        for name, _angle, variant in _affine_variants(tile):
            match = _match_clone_tile(
                grid,
                variant,
                source=(tx, ty),
                source_size=(CLONE_TILE, CLONE_TILE),
                engine=engine,
            )
            if match is None:
                continue
            bx, by, ncc, mae, margin = match
            if _rects_overlap(tx, ty, CLONE_TILE, CLONE_TILE, bx, by, inner, inner):
                continue
            if (
                ncc < CLONE_AFFINE_MIN_NCC
                or mae > CLONE_AFFINE_MAX_MAE
                or margin < CLONE_AFFINE_PEAK_MARGIN
            ):
                continue
            candidate = (ncc, -mae, margin, name, tx, ty, bx, by)
            if best is None or candidate > best:
                best = candidate
    if best is None:
        return None
    ncc, neg_mae, margin, name, tx, ty, bx, by = best
    mae = -neg_mae
    tile_sha = _grid_patch_sha(grid, tx, ty)
    match_sha = _grid_patch_sha(grid, bx, by, width=inner, height=inner)
    return Finding(
        detector="IMAGE_FORENSICS",
        code="IMAGE_AFFINE_CLONE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Image {image.image_id} contains a small-angle rotated clone: "
            f"{CLONE_TILE}x{CLONE_TILE} tile at ({tx},{ty}) rotated by {name} correlates "
            f"with ({bx},{by}) on the {image.grid_width}x{image.grid_height} analysis grid "
            f"(NCC={ncc:.4f}, grid MAE={mae:.2f}, peak margin={margin:.4f})."
        ),
        location=f"{image.image_id}:affine",
        log10_fp=None,
        reported_values=(f"({tx},{ty})=({bx},{by})", f"transform={name}", f"NCC={ncc:.4f}"),
        proof={
            "image_sha256": image.source_sha256,
            "pixel_sha256": image.pixel_sha256,
            "grid_width": image.grid_width,
            "grid_height": image.grid_height,
            "grid_max_side": CLONE_GRID_MAX_SIDE,
            "tile_size": CLONE_TILE,
            "template_size": inner,
            "tile_x": tx,
            "tile_y": ty,
            "match_x": bx,
            "match_y": by,
            "transform": name,
            "ncc": round(ncc, 5),
            "grid_mae": round(mae, 4),
            "peak_margin": round(margin, 5),
            "tile_a_sha256": tile_sha,
            "tile_b_sha256": match_sha,
        },
        public_eligible=False,
    )


def _cross_affine_clone(
    a: PaperImage, b: PaperImage, grid_a, grid_b
) -> Finding | None:
    tiles = _tiled_clone_tiles(grid_a, CLONE_CROSS_AFFINE_TILES)
    engine_b = _NccEngine(grid_b)
    inner = CLONE_AFFINE_INNER
    best: tuple[float, float, float, str, int, int, int, int] | None = None
    for tx, ty, _std in tiles:
        tile = grid_a[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
        for name, _angle, variant in _affine_variants(tile):
            match = _match_clone_tile(grid_b, variant, source=None, engine=engine_b)
            if match is None:
                continue
            bx, by, ncc, mae, margin = match
            if (
                ncc < CLONE_AFFINE_MIN_NCC
                or mae > CLONE_AFFINE_MAX_MAE
                or margin < CLONE_AFFINE_PEAK_MARGIN
            ):
                continue
            candidate = (ncc, -mae, margin, name, tx, ty, bx, by)
            if best is None or candidate > best:
                best = candidate
    if best is None:
        return None
    ncc, neg_mae, margin, name, tx, ty, bx, by = best
    mae = -neg_mae
    tile_sha = _grid_patch_sha(grid_a, tx, ty)
    match_sha = _grid_patch_sha(grid_b, bx, by, width=inner, height=inner)
    return _pair_finding(
        a,
        b,
        code="IMAGE_AFFINE_CLONE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Supplementary images {a.image_id} and {b.image_id} share a small-angle rotated "
            f"clone: {CLONE_TILE}x{CLONE_TILE} tile at ({tx},{ty}) in {a.image_id} rotated by "
            f"{name} correlates with ({bx},{by}) in {b.image_id} "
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
            "grid_a_width": a.grid_width,
            "grid_a_height": a.grid_height,
            "grid_b_width": b.grid_width,
            "grid_b_height": b.grid_height,
            "grid_max_side": CLONE_GRID_MAX_SIDE,
            "tile_size": CLONE_TILE,
            "template_size": inner,
            "tile_x": tx,
            "tile_y": ty,
            "match_x": bx,
            "match_y": by,
            "transform": name,
            "ncc": round(ncc, 5),
            "grid_mae": round(mae, 4),
            "peak_margin": round(margin, 5),
            "tile_a_sha256": tile_sha,
            "tile_b_sha256": match_sha,
        },
        reported=(f"({tx},{ty})=({bx},{by})", f"transform={name}", f"NCC={ncc:.4f}"),
        location_suffix=":affine",
    )


def _rects_overlap(
    ax: int, ay: int, aw: int, ah: int, bx: int, by: int, bw: int, bh: int
) -> bool:
    return not (ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay)


def _within_rescaled_clone(image: PaperImage, grid) -> Finding | None:
    tiles = _tiled_clone_tiles(grid, CLONE_RESCALE_TILE_LIMIT)
    engine = _NccEngine(grid)
    best: tuple[float, float, float, int, int, int, int, int] | None = None
    for scale in CLONE_RESCALE_SCALES:
        match_side = max(8, round(CLONE_TILE * scale))
        if match_side > grid.shape[0] or match_side > grid.shape[1]:
            continue
        for tx, ty, _std in tiles:
            tile = grid[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
            resized = _resize_grid_patch(tile, match_side, match_side)
            match = _match_clone_tile(
                grid,
                resized,
                source=(tx, ty),
                source_size=(CLONE_TILE, CLONE_TILE),
                engine=engine,
            )
            if match is None:
                continue
            bx, by, ncc, mae, margin = match
            if _rects_overlap(tx, ty, CLONE_TILE, CLONE_TILE, bx, by, match_side, match_side):
                continue
            if (
                ncc < CLONE_RESCALE_MIN_NCC
                or mae > CLONE_RESCALE_MAX_MAE
                or margin < CLONE_RESCALE_PEAK_MARGIN
            ):
                continue
            candidate = (ncc, -mae, margin, match_side, tx, ty, bx, by)
            if best is None or candidate > best:
                best = candidate
    if best is None:
        return None
    ncc, neg_mae, margin, match_side, tx, ty, bx, by = best
    mae = -neg_mae
    tile_sha = _grid_patch_sha(grid, tx, ty)
    match_sha = _grid_patch_sha(grid, bx, by, match_side, match_side)
    return Finding(
        detector="IMAGE_FORENSICS",
        code="IMAGE_RESCALED_CLONE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Image {image.image_id} contains a rescaled match: {CLONE_TILE}x{CLONE_TILE} tile at "
            f"({tx},{ty}) resized to {match_side}x{match_side} correlates with ({bx},{by}) "
            f"on the {image.grid_width}x{image.grid_height} analysis grid "
            f"(NCC={ncc:.4f}, grid MAE={mae:.2f}, peak margin={margin:.4f})."
        ),
        location=f"{image.image_id}:rescaled",
        log10_fp=None,
        reported_values=(
            f"({tx},{ty})->({bx},{by})",
            f"scale={match_side / CLONE_TILE:.2f}",
            f"NCC={ncc:.4f}",
        ),
        proof={
            "image_sha256": image.source_sha256,
            "pixel_sha256": image.pixel_sha256,
            "grid_width": image.grid_width,
            "grid_height": image.grid_height,
            "grid_max_side": CLONE_GRID_MAX_SIDE,
            "tile_size": CLONE_TILE,
            "match_size": match_side,
            "scale": round(match_side / CLONE_TILE, 4),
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


def _within_shifted_clone(image: PaperImage, grid) -> Finding | None:
    tiles = _select_clone_tiles(grid, CLONE_WITHIN_MAX_TILES)
    engine = _NccEngine(grid)
    best: tuple[float, float, float, int, int, int, int] | None = None
    for tx, ty, _std in tiles:
        template = grid[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
        match = _match_clone_tile(grid, template, source=(tx, ty), engine=engine)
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


def _grid_spacing(image: PaperImage, grid) -> tuple[float, float]:
    return image.width / grid.shape[1], image.height / grid.shape[0]


def _grids_scale_compatible(a: PaperImage, b: PaperImage, grid_a, grid_b) -> bool:
    sx_a, sy_a = _grid_spacing(a, grid_a)
    sx_b, sy_b = _grid_spacing(b, grid_b)
    for left, right in ((sx_a, sx_b), (sy_a, sy_b)):
        if abs(left - right) > CLONE_PAIR_SCALE_TOLERANCE * max(left, right):
            return False
    return True


def _resample_grid_to_spacing(
    grid,
    image: PaperImage,
    spacing_x: float,
    spacing_y: float,
):
    import numpy as np
    from PIL import Image

    target_w = max(1, round(image.width / spacing_x))
    target_h = max(1, round(image.height / spacing_y))
    if grid.shape == (target_h, target_w):
        return grid
    img = Image.fromarray(np.clip(grid, 0, 255).astype(np.uint8), mode="L")
    out = img.resize((target_w, target_h), Image.Resampling.BILINEAR)
    return np.asarray(out, dtype=np.float32)


def _cross_shifted_clone(
    a: PaperImage,
    b: PaperImage,
    grid_a,
    grid_b,
    *,
    scale_normalized: bool = False,
    spacing_info: dict[str, float] | None = None,
) -> Finding | None:
    def _valid(ncc: float, mae: float, margin: float) -> bool:
        if scale_normalized:
            return (
                ncc >= CLONE_NORMALIZED_MIN_NCC
                and mae <= CLONE_NORMALIZED_MAX_MAE
                and margin >= CLONE_NORMALIZED_PEAK_MARGIN
            )
        return _validate_clone_candidate(ncc, mae, margin)

    best: tuple[float, float, float, int, int, int, int, bool] | None = None
    engine_a = _NccEngine(grid_a)
    engine_b = _NccEngine(grid_b)
    for template_grid, search_grid, search_engine, forward in (
        (grid_a, grid_b, engine_b, True),
        (grid_b, grid_a, engine_a, False),
    ):
        tiles = _select_clone_tiles(template_grid, CLONE_CROSS_MAX_TILES)
        for tx, ty, _std in tiles:
            template = template_grid[ty : ty + CLONE_TILE, tx : tx + CLONE_TILE]
            match = _match_clone_tile(
                search_grid, template, source=None, engine=search_engine
            )
            if match is None:
                continue
            bx, by, ncc, mae, margin = match
            if not _valid(ncc, mae, margin):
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
    grid_a_w, grid_a_h = grid_a.shape[1], grid_a.shape[0]
    grid_b_w, grid_b_h = grid_b.shape[1], grid_b.shape[0]
    proof: dict[str, object] = {
        "image_a_name": a.image_id,
        "image_b_name": b.image_id,
        "image_a_sha256": a.source_sha256,
        "image_b_sha256": b.source_sha256,
        "width": a.width,
        "height": a.height,
        "width_b": b.width,
        "height_b": b.height,
        "grid_width": grid_a_w,
        "grid_height": grid_a_h,
        "grid_a_width": grid_a_w,
        "grid_a_height": grid_a_h,
        "grid_b_width": grid_b_w,
        "grid_b_height": grid_b_h,
        "grid_max_side": CLONE_GRID_MAX_SIDE,
        "tile_size": CLONE_TILE,
        "tile_x": tx,
        "tile_y": ty,
        "match_x": bx,
        "match_y": by,
        "tile_side": "a" if forward else "b",
        "scale_normalized": scale_normalized,
        "ncc": round(ncc, 5),
        "grid_mae": round(mae, 4),
        "peak_margin": round(margin, 5),
        "tile_a_sha256": tile_sha,
        "tile_b_sha256": match_sha,
    }
    if scale_normalized and spacing_info:
        proof.update(spacing_info)
    scale_note = " after canvas pixel-scale normalization" if scale_normalized else ""
    return _pair_finding(
        a,
        b,
        code="IMAGE_SHIFTED_CLONE",
        tier=ConfidenceTier.NEEDS_HUMAN_REVIEW,
        summary=(
            f"Supplementary images {a.image_id} and {b.image_id} share an offset-shifted match"
            f"{scale_note}: decoded {CLONE_TILE}x{CLONE_TILE} tile at ({tx},{ty}) in "
            f"{a.image_id if forward else b.image_id} correlates with ({bx},{by}) in "
            f"{b.image_id if forward else a.image_id} "
            f"(NCC={ncc:.4f}, grid MAE={mae:.2f}, peak margin={margin:.4f})."
        ),
        proof=proof,
        reported=(f"({tx},{ty})=({bx},{by})", f"NCC={ncc:.4f}", f"MAE={mae:.2f}"),
        location_suffix=":normalized" if scale_normalized else ":shifted",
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
            grid_i, grid_j = grids[i], grids[j]
            if grid_i is None or grid_j is None:
                continue
            if _grids_scale_compatible(a, b, grid_i, grid_j):
                shifted = _cross_shifted_clone(a, b, grid_i, grid_j)
                if shifted is not None:
                    findings.append(shifted)
                else:
                    oriented = _cross_orientation_clone(a, b, grid_i, grid_j)
                    if oriented is not None:
                        findings.append(oriented)
                    else:
                        rotated = _cross_affine_clone(a, b, grid_i, grid_j)
                        if rotated is not None:
                            findings.append(rotated)
                continue
            sx_a, sy_a = _grid_spacing(a, grid_i)
            sx_b, sy_b = _grid_spacing(b, grid_j)
            target_sx = max(sx_a, sx_b)
            target_sy = max(sy_a, sy_b)
            grid_a_norm = _resample_grid_to_spacing(grid_i, a, target_sx, target_sy)
            grid_b_norm = _resample_grid_to_spacing(grid_j, b, target_sx, target_sy)
            if min(
                grid_a_norm.shape[0],
                grid_a_norm.shape[1],
                grid_b_norm.shape[0],
                grid_b_norm.shape[1],
            ) < CLONE_TILE:
                continue
            shifted = _cross_shifted_clone(
                a,
                b,
                grid_a_norm,
                grid_b_norm,
                scale_normalized=True,
                spacing_info={
                    "grid_spacing_a": round(max(sx_a, sy_a), 4),
                    "grid_spacing_b": round(max(sx_b, sy_b), 4),
                    "grid_spacing_target": round(max(target_sx, target_sy), 4),
                },
            )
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
            continue
        rescaled_within = _within_rescaled_clone(image, grid)
        if rescaled_within is not None:
            findings.append(rescaled_within)
            continue
        oriented_within = _within_orientation_clone(image, grid)
        if oriented_within is not None:
            findings.append(oriented_within)
            continue
        affine_within = _within_affine_clone(image, grid)
        if affine_within is not None:
            findings.append(affine_within)
    return findings
