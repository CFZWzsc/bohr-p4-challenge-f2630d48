"""Vectorized raster typesetting, Coons-patch inpainting, scanline diff clustering, locking, and companions."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageChops = None  # type: ignore
    ImageDraw = None  # type: ignore
    ImageFilter = None  # type: ignore

try:
    import numpy as _np  # type: ignore
except ImportError:  # pragma: no cover
    _np = None  # type: ignore

try:
    import matplotlib  # type: ignore
    matplotlib.use("Agg")
    import matplotlib.pyplot as _plt  # type: ignore
except ImportError:  # pragma: no cover
    matplotlib = None  # type: ignore
    _plt = None  # type: ignore

from .intake_scanner import OcrBackendAdapter, extract_task_edit_hints
from .schema_models import (
    CaseContext,
    EditVerb,
    HAN_GLYPH_RX,
    LanguageMode,
    RectBox,
    RevisionRecord,
    RgbColor,
    compute_sha256,
)
from .typeface_metrics import FontRegistry, ScientificLineBreaker


def flatten_rgb_white(img: Any) -> Any:
    if img.mode == "RGB":
        return img
    rgba = img.convert("RGBA")
    backdrop = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(backdrop, rgba).convert("RGB")


class _DisjointSet:
    """Path-compressed Union-Find structure for coarse diff grid connected components."""

    def __init__(self, count: int) -> None:
        self.parent = list(range(count))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


class CoonsPatchInpainter:
    """Outlier-resistant 1px border ring sampler and bilinear Coons patch reconstructor."""

    @staticmethod
    def _denoise_strip_np(strip: Any, med: Any, cutoff: float) -> Any:
        dist = _np.abs(strip - med).sum(axis=1)
        valid = dist <= cutoff
        if bool(valid.all()):
            return strip
        if not bool(valid.any()):
            return _np.broadcast_to(med, strip.shape).copy()
        idx_good = _np.flatnonzero(valid)
        idx_all = _np.arange(strip.shape[0])
        nearest = idx_good[_np.clip(_np.searchsorted(idx_good, idx_all), 0, len(idx_good) - 1)]
        return strip[nearest]

    def synthesize(self, base_rgb: Any, box: RectBox) -> Any:
        bw, bh = base_rgb.size
        x0, y0, x1, y1 = box.clamped(float(bw), float(bh)).to_int_list()
        pw, ph = max(1, x1 - x0), max(1, y1 - y0)

        if _np is not None:
            arr = _np.asarray(base_rgb, dtype=_np.float32)
            top = arr[max(0, y0 - 1), x0:x1]
            bot = arr[min(bh - 1, y1), x0:x1]
            lft = arr[y0:y1, max(0, x0 - 1)]
            rgt = arr[y0:y1, min(bw - 1, x1)]
            ring = _np.concatenate((top, bot, lft, rgt), axis=0)
            med = _np.median(ring, axis=0)
            dists = _np.abs(ring - med).sum(axis=1)
            cutoff = max(36.0, float(_np.percentile(dists, 75)) * 2.5 + 12.0)

            top_c = self._denoise_strip_np(top, med, cutoff)
            bot_c = self._denoise_strip_np(bot, med, cutoff)
            lft_c = self._denoise_strip_np(lft, med, cutoff)
            rgt_c = self._denoise_strip_np(rgt, med, cutoff)
            cleaned = _np.concatenate((top_c, bot_c, lft_c, rgt_c), axis=0)
            if float(_np.abs(cleaned - med).sum(axis=1).max()) <= 4.0:
                rgb_med = tuple(int(round(v)) for v in med.tolist())
                return Image.new("RGB", (pw, ph), rgb_med)

            vy = _np.linspace(0.0, 1.0, ph, dtype=_np.float32)[:, None, None]
            vx = _np.linspace(0.0, 1.0, pw, dtype=_np.float32)[None, :, None]
            vert = top_c[None, :, :] * (1.0 - vy) + bot_c[None, :, :] * vy
            horz = lft_c[:, None, :] * (1.0 - vx) + rgt_c[:, None, :] * vx
            blended = _np.clip(_np.rint(0.5 * (vert + horz)), 0, 255).astype(_np.uint8)
            return Image.fromarray(blended, mode="RGB")

        # Pure-Pillow fallback when NumPy is unavailable
        ring_px = (
            [base_rgb.getpixel((min(bw - 1, x0 + dx), max(0, y0 - 1))) for dx in range(pw)]
            + [base_rgb.getpixel((min(bw - 1, x0 + dx), min(bh - 1, y1))) for dx in range(pw)]
            + [base_rgb.getpixel((max(0, x0 - 1), min(bh - 1, y0 + dy))) for dy in range(ph)]
            + [base_rgb.getpixel((min(bw - 1, x1), min(bh - 1, y0 + dy))) for dy in range(ph)]
        )
        med_rgb = tuple(sorted(p[c] for p in ring_px)[len(ring_px) // 2] for c in range(3))
        return Image.new("RGB", (pw, ph), med_rgb)


class ScanlineClusterFinder:
    """Full-resolution pixel-diff analyzer and Union-Find bounding-box cluster detector."""

    @staticmethod
    def analyze(base_rgb: Any, cand_rgb: Any, diff_floor: int = 20, max_boxes: int = 8) -> Dict[str, Any]:
        bw, bh = base_rgb.size
        aligned = cand_rgb if cand_rgb.size == (bw, bh) else cand_rgb.resize((bw, bh), Image.Resampling.LANCZOS)
        diff_l = ImageChops.difference(base_rgb, aligned).convert("L")
        hist = diff_l.histogram()
        n_px = max(1, bw * bh)
        ratio = round(sum(hist[diff_floor:]) / float(n_px), 4)
        mad = round(sum(val * cnt for val, cnt in enumerate(hist)) / float(n_px), 2)

        dilated = diff_l.point(lambda v: 255 if v >= diff_floor else 0)
        if ImageFilter is not None:
            dilated = dilated.filter(ImageFilter.MaxFilter(5))

        gw = min(480, bw)
        gh = max(48, int(round(bh * (gw / float(bw)))))
        coarse = dilated.resize((gw, gh), Image.Resampling.BILINEAR)

        cell = 8
        cols, rows = (gw + cell - 1) // cell, (gh + cell - 1) // cell
        active_coords: List[Tuple[int, int]] = []
        if _np is not None:
            arr = _np.asarray(coarse, dtype=_np.uint8)
            pad_h = rows * cell - gh
            pad_w = cols * cell - gw
            if pad_h or pad_w:
                arr = _np.pad(arr, ((0, pad_h), (0, pad_w)), mode="constant")
            blocks = (arr.reshape(rows, cell, cols, cell) >= 16).sum(axis=(1, 3))
            ys, xs = _np.nonzero(blocks >= 2)
            active_coords = list(zip(xs.tolist(), ys.tolist()))
        else:
            px = coarse.load()
            active_coords = [
                (gx, gy)
                for gy in range(rows)
                for gx in range(cols)
                if sum(
                    1
                    for py in range(gy * cell, min(gh, (gy + 1) * cell))
                    for pxx in range(gx * cell, min(gw, (gx + 1) * cell))
                    if px[pxx, py] >= 16
                ) >= 2
            ]

        index_map = {coord: idx for idx, coord in enumerate(active_coords)}
        dsu = _DisjointSet(len(active_coords))
        for idx, (gx, gy) in enumerate(active_coords):
            for ox, oy in ((-1, 0), (0, -1), (-1, -1), (1, -1)):
                nb_idx = index_map.get((gx + ox, gy + oy))
                if nb_idx is not None:
                    dsu.union(idx, nb_idx)

        groups: Dict[int, List[Tuple[int, int]]] = {}
        for idx, coord in enumerate(active_coords):
            groups.setdefault(dsu.find(idx), []).append(coord)

        sx, sy = bw / float(gw), bh / float(gh)
        pad = max(8, int(round(max(sx, sy) * 4)))
        ranked: List[Tuple[int, List[int]]] = []
        for members in groups.values():
            xs_g = [m[0] for m in members]
            ys_g = [m[1] for m in members]
            ranked.append((
                len(members),
                [
                    max(0, int(round(min(xs_g) * cell * sx)) - pad),
                    max(0, int(round(min(ys_g) * cell * sy)) - pad),
                    min(bw, int(round((max(xs_g) + 1) * cell * sx)) + pad),
                    min(bh, int(round((max(ys_g) + 1) * cell * sy)) + pad),
                ],
            ))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return {
            "changed_pixel_ratio": ratio,
            "aligned_mad": mad,
            "cluster_count": len(ranked),
            "changed_clusters": [box for _, box in ranked[:max_boxes]],
        }


class BorderAnomalyTrimmer:
    """Safely trims artificial black bars or aspect-distorting letterbox strips without cropping white margins."""

    @staticmethod
    def inspect_edge_clipping(rgb: Any) -> Dict[str, Any]:
        w, h = rgb.size
        if _np is not None:
            arr = _np.asarray(rgb, dtype=_np.int32)
            strips = _np.concatenate(
                (arr[0, :], arr[min(1, h - 1), :], arr[max(0, h - 2), :], arr[h - 1, :],
                 arr[:, 0], arr[:, min(1, w - 1)], arr[:, max(0, w - 2)], arr[:, w - 1]),
                axis=0,
            )
            step = max(1, len(strips) // 1280)
            sampled = strips[::step]
            dark_hits = int((sampled.sum(axis=1) < 240).sum())
            white_ratio = round(float((sampled.min(axis=1) >= 245).mean()), 4)
            return {"border_white_ratio": white_ratio, "dark_edge_hits": dark_hits, "edge_clip_risk": dark_hits >= 10}

        pts = [rgb.getpixel((x, y)) for x in range(0, w, max(1, w // 240)) for y in (0, h - 1)]
        pts += [rgb.getpixel((x, y)) for y in range(0, h, max(1, h // 240)) for x in (0, w - 1)]
        dark = sum(1 for p in pts if sum(p) < 240)
        white_r = round(sum(1 for p in pts if min(p) >= 245) / max(1, len(pts)), 4)
        return {"border_white_ratio": white_r, "dark_edge_hits": dark, "edge_clip_risk": dark >= 10}

    @staticmethod
    def trim(rgb: Any, base_ar: Optional[float]) -> Tuple[Any, bool]:
        w, h = rgb.size
        corner = rgb.getpixel((0, 0))
        dark_bar = max(corner) <= 18
        white_bar = min(corner) >= 245
        if not (dark_bar or white_bar):
            return rgb, False

        delta = ImageChops.difference(rgb, Image.new("RGB", (w, h), corner)).convert("L")
        bb = delta.point(lambda v: 255 if v >= 12 else 0).getbbox()
        if not bb:
            return rgb, False

        pad_x, pad_y = bb[0] + (w - bb[2]), bb[1] + (h - bb[3])
        if dark_bar and (pad_x >= w * 0.03 or pad_y >= h * 0.03):
            return rgb.crop((max(0, bb[0] - 8), max(0, bb[1] - 8), min(w, bb[2] + 8), min(h, bb[3] + 8))), True

        if white_bar and base_ar is not None:
            cur_ar = w / max(1.0, float(h))
            if cur_ar < base_ar * 0.90 and pad_y >= h * 0.08:
                tgt_h = max((bb[3] - bb[1]) + 24, int(round(w / base_ar)))
                if tgt_h < h - 12:
                    mid = (bb[1] + bb[3]) // 2
                    y0 = max(0, min(bb[1] - 12, mid - tgt_h // 2))
                    y1 = min(h, max(bb[3] + 12, y0 + tgt_h))
                    return rgb.crop((0, max(0, min(y0, y1 - tgt_h)), w, y1)), True
            if cur_ar > base_ar * 1.10 and pad_x >= w * 0.08:
                tgt_w = max((bb[2] - bb[0]) + 24, int(round(h * base_ar)))
                if tgt_w < w - 12:
                    mid = (bb[0] + bb[2]) // 2
                    x0 = max(0, min(bb[0] - 12, mid - tgt_w // 2))
                    x1 = min(w, max(bb[2] + 12, x0 + tgt_w))
                    return rgb.crop((max(0, min(x0, x1 - tgt_w)), 0, x1, h)), True
        return rgb, False


@dataclass(frozen=True)
class _BoxOpSpec:
    idx: int
    id: str
    obj: str
    verb: EditVerb
    box: RectBox
    before: str
    after: str
    bg_raw: Any
    fg_raw: Any
    fs_raw: Any
    bold: bool
    align: str
    auto_italics: bool
    use_mathtext: bool

    @classmethod
    def from_raw(cls, idx: int, op: Dict[str, Any], bw: int, bh: int) -> Optional["_BoxOpSpec"]:
        rect = op.get("rect") or op.get("bbox")
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            return None
        return cls(
            idx=idx,
            id=str(op.get("id") or f"L{idx:02d}"),
            obj=str(op.get("object") or f"region_{idx:02d}"),
            verb=EditVerb.normalize(op.get("action") or op.get("op") or "replace"),
            box=RectBox(*(float(v) for v in rect)).clamped(float(bw), float(bh)),
            before=str(op.get("before") or ""),
            after=str(op.get("text") or op.get("after") or "").strip(),
            bg_raw=op.get("bg") or op.get("background") or "auto",
            fg_raw=op.get("color") or op.get("fg") or "auto",
            fs_raw=op.get("font_size") or op.get("size"),
            bold=bool(op.get("bold", False)),
            align=str(op.get("align") or "center").lower(),
            auto_italics=bool(op.get("auto_italics", False)),
            use_mathtext=bool(op.get("use_mathtext", False)),
        )


class RasterTypesetEngine:
    """2x-supersampled FreeType baseline-aligned raster typesetter with WCAG contrast & mask lock."""

    def __init__(self, fonts: FontRegistry) -> None:
        self.fonts = fonts
        self.inpainter = CoonsPatchInpainter()

    def measure_line(self, draw: Any, text: str, size_px: int, bold: bool = False, italic: bool = False) -> Tuple[int, int]:
        spans = self.fonts.split_runs(text, bold=bold, italic=italic)
        if not spans:
            return 0, size_px
        width_sum = 0
        asc_max, desc_max = int(round(size_px * 0.80)), int(round(size_px * 0.20))
        for sp in spans:
            fobj = self.fonts.pil_font(sp.font_path, size_px)
            asc, desc = self.fonts.baseline_metrics(sp.font_path, size_px)
            asc_max, desc_max = max(asc_max, asc), max(desc_max, desc)
            try:
                bb = draw.textbbox((0, 0), sp.text, font=fobj, anchor="ls")
            except (TypeError, ValueError):
                bb = draw.textbbox((0, 0), sp.text, font=fobj)
            adv = int(round(draw.textlength(sp.text, font=fobj))) if hasattr(draw, "textlength") else (bb[2] - bb[0])
            width_sum += max(adv, bb[2] - bb[0])
        return width_sum, max(size_px, asc_max + desc_max)

    def draw_line(
        self,
        draw: Any,
        origin: Tuple[int, int],
        text: str,
        size_px: int,
        bold: bool,
        ink: RgbColor,
        allow_auto_italics: bool = False,
    ) -> bool:
        cx, cy = origin
        segments = ScientificLineBreaker.tokenize_with_italics(text) if allow_auto_italics else [(text, False)]
        spans = [sp for seg, it in segments for sp in self.fonts.split_runs(seg, bold=bold, italic=it)]
        if not spans:
            return False
        y_base = cy + max(self.fonts.baseline_metrics(sp.font_path, size_px)[0] for sp in spans)
        used_it = False
        for sp in spans:
            used_it = used_it or sp.italic
            fobj = self.fonts.pil_font(sp.font_path, size_px)
            sp_asc, _ = self.fonts.baseline_metrics(sp.font_path, size_px)
            try:
                draw.text((cx, y_base), sp.text, fill=tuple(ink), font=fobj, anchor="ls")
                bb = draw.textbbox((0, 0), sp.text, font=fobj, anchor="ls")
            except (TypeError, ValueError):
                draw.text((cx, y_base - sp_asc), sp.text, fill=tuple(ink), font=fobj)
                bb = draw.textbbox((0, 0), sp.text, font=fobj)
            adv = int(round(draw.textlength(sp.text, font=fobj))) if hasattr(draw, "textlength") else (bb[2] - bb[0])
            cx += max(adv, bb[2] - bb[0])
        return used_it

    @staticmethod
    def _latex_patch(expr: str, bw: int, bh: int, ink: RgbColor) -> Optional[Any]:
        if _plt is None or Image is None:
            return None
        try:
            fig = _plt.figure(figsize=(max(1.0, bw / 100.0), max(0.4, bh / 100.0)), dpi=200)
            fig.patch.set_alpha(0.0)
            fig.text(0.5, 0.5, expr, ha="center", va="center", color=ink.hex_code, fontsize=max(9, min(22, int(bh * 0.42))))
            buf = BytesIO()
            fig.savefig(buf, format="png", transparent=True, dpi=200)
            _plt.close(fig)
            buf.seek(0)
            return Image.open(buf).convert("RGBA").resize((bw, bh), Image.Resampling.BOX)
        except Exception:
            return None

    @staticmethod
    def _pick_wcag_ink(base_rgb: Any, coords: Tuple[int, int, int, int], bg: RgbColor) -> RgbColor:
        crop = base_rgb.crop(coords)
        inks = [RgbColor(*p) for p in crop.getdata() if bg.l1_distance(RgbColor(*p)) >= 75]
        if inks:
            strongest = sorted(inks, key=lambda c: c.contrast_with(bg), reverse=True)[: max(1, len(inks) // 6)]
            cand = Counter(strongest).most_common(1)[0][0]
            if cand.r >= 238 and cand.g >= 238 and cand.b >= 238 and RgbColor(255, 255, 255).contrast_with(bg) >= 4.5:
                cand = RgbColor(255, 255, 255)
        else:
            cand = RgbColor(255, 255, 255) if (bg.r + bg.g + bg.b) < 340 else RgbColor(20, 28, 40)
        return ScientificLineBreaker.ensure_wcag_ink(cand, bg, min_ratio=4.5)

    def _fit_text_block(
        self,
        draw: Any,
        spec: _BoxOpSpec,
        req_px: int,
        min_px: int,
        line_sp: float,
        lim_w: int,
        lim_h: int,
        ss: int,
    ) -> Tuple[List[str], int, bool]:
        box_ar = spec.box.width / max(1.0, spec.box.height)
        if ("\n" not in spec.after) and box_ar >= 3.0:
            low_single = max(8, min_px, int(round(req_px * 0.78)))
            for sz in range(req_px, low_single - 1, -1):
                w1, h1 = self.measure_line(draw, spec.after, sz * ss, bold=spec.bold)
                if w1 <= lim_w and h1 <= lim_h + 4 * ss:
                    return [spec.after], sz, True

        chosen_lines, chosen_sz = [spec.after], req_px
        for sz in range(req_px, max(8, min_px) - 1, -1):
            wrapped = ScientificLineBreaker.wrap_text(
                spec.after, float(lim_w), lambda s, _s=sz: float(self.measure_line(draw, s, _s * ss, bold=spec.bold)[0])
            )
            dims = [self.measure_line(draw, ln, sz * ss, bold=spec.bold) for ln in wrapped]
            max_w = max((d[0] for d in dims), default=0)
            tot_h = int(round(sum(d[1] for d in dims) + max(0, len(wrapped) - 1) * sz * ss * (line_sp - 1.0)))
            chosen_lines, chosen_sz = wrapped, sz
            if max_w <= lim_w and tot_h <= lim_h + 4 * ss:
                return chosen_lines, chosen_sz, True
        return chosen_lines, chosen_sz, False

    def render_plan(
        self,
        base_png: Path,
        ops: Sequence[Dict[str, Any]],
        out_png: Path,
        font_rules: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if Image is None or ImageDraw is None or ImageChops is None:
            return {"ok": False, "error": "pillow_unavailable", "items": []}
        rules = font_rules or {}
        min_px = max(8, int(rules.get("min_size") or rules.get("min_font_px") or 10))
        line_sp = max(1.20, float(rules.get("line_spacing") or 1.25))

        with Image.open(base_png) as src_im:
            base_rgb = flatten_rgb_white(src_im.copy())
        bw, bh = base_rgb.size
        ss = 2
        hi_canvas = base_rgb.resize((bw * ss, bh * ss), Image.Resampling.NEAREST)
        draw = ImageDraw.Draw(hi_canvas)
        roi_mask = Image.new("L", (bw, bh), 0)
        mdraw = ImageDraw.Draw(roi_mask)

        records: List[Dict[str, Any]] = []
        rendered: List[str] = []

        specs = [
            sp for i, raw_op in enumerate(ops, start=1)
            if isinstance(raw_op, dict) and (sp := _BoxOpSpec.from_raw(i, raw_op, bw, bh)) is not None
        ]

        for spec in specs:
            x0, y0, x1, y1 = spec.box.to_int_list()
            mdraw.rectangle([x0, y0, x1, y1], fill=255)

            if str(spec.bg_raw).lower() == "auto":
                patch = self.inpainter.synthesize(base_rgb, spec.box)
                hi_canvas.paste(patch.resize(((x1 - x0) * ss, (y1 - y0) * ss), Image.Resampling.BILINEAR), (x0 * ss, y0 * ss))
                bg_rgb = RgbColor(*patch.getpixel((patch.width // 2, patch.height // 2)))
            else:
                bg_rgb = RgbColor.parse(spec.bg_raw, (255, 255, 255))
                draw.rectangle([x0 * ss, y0 * ss, x1 * ss, y1 * ss], fill=tuple(bg_rgb))

            if spec.verb == EditVerb.DELETED:
                records.append(RevisionRecord(
                    id=spec.id, object_name=spec.obj, before=spec.before, after="",
                    action=EditVerb.DELETED, bbox=[x0, y0, x1, y1], rule="threshold_delete",
                ).to_json_dict())
                continue
            if not spec.after:
                continue
            rendered.append(spec.after)

            ink = self._pick_wcag_ink(base_rgb, (x0, y0, x1, y1), bg_rgb) if str(spec.fg_raw).lower() == "auto" else RgbColor.parse(spec.fg_raw, (20, 28, 40))

            if spec.use_mathtext and "$" in spec.after:
                ov = self._latex_patch(spec.after, (x1 - x0) * ss, (y1 - y0) * ss, ink)
                if ov is not None:
                    roi = hi_canvas.crop((x0 * ss, y0 * ss, x1 * ss, y1 * ss)).convert("RGBA")
                    hi_canvas.paste(Image.alpha_composite(roi, ov).convert("RGB"), (x0 * ss, y0 * ss))
                    records.append(RevisionRecord(
                        id=spec.id, object_name=spec.obj, before=spec.before, after=spec.after,
                        action=EditVerb.CORRECTED, bbox=[x0, y0, x1, y1], rule="mathtext_formula",
                        wcag_contrast=round(ink.contrast_with(bg_rgb), 2),
                    ).to_json_dict())
                    continue

            if spec.fs_raw is None or str(spec.fs_raw).lower() == "auto":
                sub = base_rgb.crop((x0, y0, x1, y1))
                ibb = ImageChops.difference(sub, Image.new("RGB", sub.size, tuple(bg_rgb))).convert("L").point(lambda v: 255 if v >= 28 else 0).getbbox()
                req_px = max(min_px, min(32, int(round((ibb[3] - ibb[1]) * 1.15)))) if ibb else max(min_px, int(round((y1 - y0) * 0.48)))
            else:
                req_px = max(min_px, int(spec.fs_raw))

            pad_x, pad_y = 4 * ss, 2 * ss
            lim_w, lim_h = max(16, (x1 - x0) * ss - 2 * pad_x), max(16, (y1 - y0) * ss - 2 * pad_y)
            lines, chosen_sz, fitted = self._fit_text_block(draw, spec, req_px, min_px, line_sp, lim_w, lim_h, ss)

            metrics = [self.measure_line(draw, ln, chosen_sz * ss, bold=spec.bold) for ln in lines]
            gap = max(2 * ss, int(round(chosen_sz * ss * (line_sp - 1.0))))
            blk_h = sum(m[1] for m in metrics) + gap * max(0, len(lines) - 1)
            cur_y = y0 * ss + max(pad_y, ((y1 - y0) * ss - blk_h) // 2)
            used_it = False
            for ln, (lw, lh) in zip(lines, metrics):
                tx = x0 * ss + pad_x if spec.align == "left" else (x1 * ss - pad_x - lw if spec.align == "right" else x0 * ss + max(pad_x, ((x1 - x0) * ss - lw) // 2))
                used_it = self.draw_line(draw, (tx, cur_y), ln, chosen_sz * ss, spec.bold, ink, allow_auto_italics=spec.auto_italics) or used_it
                cur_y += lh + gap

            final_verb = EditVerb.WRAPPED if (spec.verb == EditVerb.CORRECTED and len(lines) > 1 and "\n" in spec.after) else spec.verb
            rec = RevisionRecord(
                id=spec.id, object_name=spec.obj, before=spec.before, after=spec.after,
                action=final_verb, bbox=[x0, y0, x1, y1], rule=final_verb.value,
                wcag_contrast=round(ink.contrast_with(bg_rgb), 2), font_size_px=chosen_sz,
                italics_applied=used_it, lines=lines, overflow_detected=not fitted,
            ).to_json_dict()
            rec["fg_hex"], rec["bg_hex"] = ink.hex_code, bg_rgb.hex_code
            records.append(rec)

        final_img = Image.composite(hi_canvas.resize((bw, bh), Image.Resampling.BOX), base_rgb, roi_mask)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        final_img.save(out_png, format="PNG", dpi=(300, 300))

        drift = sum(ImageChops.darker(ImageChops.difference(base_rgb, final_img).convert("L"), ImageChops.invert(roi_mask)).histogram()[1:])
        return {
            "ok": drift == 0 and len(records) > 0,
            "applied_ops": len(records),
            "items": records,
            "size": [bw, bh],
            "mode": "RGB",
            "dpi": [300, 300],
            "exact_size_matched": True,
            "outside_rect_changed_pixels": drift,
            "glyph_audit": self.fonts.audit_glyphs(rendered),
            "output_file": out_png.name,
            "sha256": compute_sha256(out_png),
        }


class NativeImageInspector:
    """Post-edit normalizer & visual/OCR QA for container native image-edit outputs."""

    def polish(
        self,
        raw_png: Path,
        out_png: Path,
        base_png: Optional[Path] = None,
        ctx: Optional[CaseContext] = None,
        trim_anomalies: bool = True,
    ) -> Dict[str, Any]:
        if Image is None or ImageChops is None or not raw_png.is_file():
            return {"ok": False, "error": f"raster_unavailable:{raw_png.name}"}
        with Image.open(raw_png) as src_im:
            rgb = flatten_rgb_white(src_im.copy())
        raw_sz = list(rgb.size)

        base_rgb, base_ar = None, None
        if base_png is not None and base_png.is_file():
            try:
                with Image.open(base_png) as b_im:
                    base_rgb = flatten_rgb_white(b_im.copy())
                base_ar = base_rgb.width / max(1.0, float(base_rgb.height))
            except Exception:
                base_rgb = None

        rgb, trimmed = BorderAnomalyTrimmer.trim(rgb, base_ar) if trim_anomalies else (rgb, False)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(out_png, format="PNG", dpi=(300, 300))

        visual_qa: Dict[str, Any] = BorderAnomalyTrimmer.inspect_edge_clipping(rgb)
        if base_rgb is not None:
            cur_ar = rgb.width / max(1.0, float(rgb.height))
            visual_qa["base_size"] = [base_rgb.width, base_rgb.height]
            visual_qa["aspect_ratio_delta"] = round(abs(cur_ar - (base_ar or cur_ar)) / max(1e-6, base_ar or 1.0), 4)
            visual_qa.update(ScanlineClusterFinder.analyze(base_rgb, rgb))

        alerts: List[str] = []
        if visual_qa.get("edge_clip_risk"):
            alerts.append("边缘2px内检测到深色墨迹，请检查边缘标签是否存在裁切")

        ocr_qa: Dict[str, Any] = {"available": False}
        ocr_raw = OcrBackendAdapter.scan_image(out_png, max_boxes=120)
        if ocr_raw.get("available"):
            joined = " ".join(b["text"] for b in ocr_raw.get("boxes") or [])
            cjk_cnt = len(HAN_GLYPH_RX.findall(joined))
            ocr_qa = {"available": True, "backend": ocr_raw.get("backend"), "boxes_count": len(ocr_raw.get("boxes") or []), "cjk_chars_detected": cjk_cnt}
            if ctx is not None:
                if ctx.language == LanguageMode.EN and cjk_cnt > 0:
                    ocr_qa["en_cjk_leak"] = True
                    alerts.append(f"英文目标图检出 {cjk_cnt} 个汉字，须重绘移除或单框补修")
                if ctx.glossary.entries:
                    untrans = [e.source for e in ctx.glossary.entries if len(e.source) >= 4 and e.source in joined and e.target not in joined]
                    ocr_qa.update({"terms_matched": sum(1 for e in ctx.glossary.entries if e.target in joined), "terms_total": ctx.glossary.count, "untranslated_remaining": untrans[:12]})
                    if untrans:
                        alerts.append(f"仍有 {len(untrans)} 项源术语未翻译：{', '.join(untrans[:5])}")
                hints = extract_task_edit_hints(ctx.task_md)
                left_b = [t for t in hints["before"] if t in joined and t not in hints["after"]]
                left_d = [t for t in hints["delete"] if t in joined]
                if left_b:
                    ocr_qa["surviving_before"] = left_b
                    alerts.append(f"疑似旧错字残留：{', '.join(left_b[:4])}")
                if left_d:
                    ocr_qa["surviving_deleted"] = left_d
                    alerts.append(f"疑似待删文本残留：{', '.join(left_d[:4])}")

        return {
            "ok": True, "raw_size": raw_sz, "final_size": list(rgb.size), "mode": "RGB",
            "dpi": [300, 300], "anomalous_bars_trimmed": trimmed, "visual_qa": visual_qa,
            "ocr_qa": ocr_qa, "qa_alerts": alerts, "output_file": out_png.name, "sha256": compute_sha256(out_png),
        }


class RegionCompositeLocker:
    """Alignment-safe feathered region lock keeping untouched original areas bit-exact."""

    def lock(
        self,
        base_png: Path,
        cand_png: Path,
        out_png: Path,
        explicit_rects: Optional[Sequence[Sequence[int]]] = None,
        auto_diff: bool = False,
        feather: int = 3,
    ) -> Dict[str, Any]:
        if Image is None or ImageChops is None or ImageDraw is None or not base_png.is_file() or not cand_png.is_file():
            return {"ok": False, "locked": False, "error": "raster_unavailable"}

        with Image.open(base_png) as b_im:
            base_rgb = flatten_rgb_white(b_im.copy())
        with Image.open(cand_png) as c_im:
            cand_rgb = flatten_rgb_white(c_im.copy())

        bw, bh = base_rgb.size
        cw, ch = cand_rgb.size
        base_ar, cand_ar = bw / max(1.0, float(bh)), cw / max(1.0, float(ch))
        ar_delta = abs(cand_ar - base_ar) / max(1e-6, base_ar)

        out_png.parent.mkdir(parents=True, exist_ok=True)
        if ar_delta > 0.04:
            cand_rgb.save(out_png, format="PNG", dpi=(300, 300))
            return {"ok": True, "locked": False, "reason": f"aspect_ratio_shift:{ar_delta:.4f}", "final_size": [cw, ch], "output_file": out_png.name}

        aligned = cand_rgb if (cw, ch) == (bw, bh) else cand_rgb.resize((bw, bh), Image.Resampling.LANCZOS)
        diff_rep = ScanlineClusterFinder.analyze(base_rgb, aligned)

        lock_boxes: List[List[int]] = []
        if explicit_rects:
            lock_boxes = [RectBox(*(float(v) for v in r)).clamped(float(bw), float(bh)).to_int_list() for r in explicit_rects if len(r) == 4]
        elif auto_diff:
            if diff_rep["aligned_mad"] > 22.0 or diff_rep["changed_pixel_ratio"] > 0.45:
                cand_rgb.save(out_png, format="PNG", dpi=(300, 300))
                return {"ok": True, "locked": False, "reason": "global_layout_shift_skip", "diff_metrics": diff_rep, "final_size": [cw, ch], "output_file": out_png.name}
            lock_boxes = diff_rep["changed_clusters"]

        if not lock_boxes:
            cand_rgb.save(out_png, format="PNG", dpi=(300, 300))
            return {"ok": True, "locked": False, "reason": "no_lock_regions", "final_size": [cw, ch], "output_file": out_png.name}

        hard_mask = Image.new("L", (bw, bh), 0)
        md = ImageDraw.Draw(hard_mask)
        for box in lock_boxes:
            md.rectangle(box, fill=255)
        blend = ImageChops.darker(hard_mask, hard_mask.filter(ImageFilter.GaussianBlur(radius=max(1, int(feather))))) if (feather > 0 and ImageFilter is not None) else hard_mask
        merged = Image.composite(aligned, base_rgb, blend)
        merged.save(out_png, format="PNG", dpi=(300, 300))

        drift = sum(ImageChops.darker(ImageChops.difference(base_rgb, merged).convert("L"), ImageChops.invert(hard_mask)).histogram()[1:])
        return {
            "ok": True, "locked": True, "rects_locked": lock_boxes, "final_size": [bw, bh],
            "mode": "RGB", "dpi": [300, 300], "outside_mask_changed_pixels": drift,
            "output_file": out_png.name, "sha256": compute_sha256(out_png),
        }


class CompanionArtifactBuilder:
    """Exports publication-grade figure.pdf (fonttype=42) and side-by-side before_after.png."""

    @staticmethod
    def export_pdf(fig_png: Path, out_pdf: Path) -> Dict[str, Any]:
        if not fig_png.is_file():
            return {"emitted": False, "reason": "missing_source_png"}
        if _plt is not None and Image is not None:
            try:
                matplotlib.rcParams["pdf.fonttype"] = 42
                matplotlib.rcParams["ps.fonttype"] = 42
                with Image.open(fig_png) as im:
                    rgb = flatten_rgb_white(im.copy())
                w, h = rgb.size
                fig = _plt.figure(figsize=(max(2.0, w / 300.0), max(1.5, h / 300.0)), dpi=300)
                ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
                ax.axis("off")
                ax.imshow(rgb)
                out_pdf.parent.mkdir(parents=True, exist_ok=True)
                fig.savefig(out_pdf, format="pdf", dpi=300)
                _plt.close(fig)
                return {"emitted": True, "backend": "matplotlib_pdf_fonttype42", "file": out_pdf.name, "pdf_fonttype": 42, "bytes": out_pdf.stat().st_size, "sha256": compute_sha256(out_pdf)}
            except Exception:
                pass
        if Image is not None:
            try:
                with Image.open(fig_png) as im:
                    rgb = flatten_rgb_white(im.copy())
                out_pdf.parent.mkdir(parents=True, exist_ok=True)
                rgb.save(out_pdf, format="PDF", resolution=300.0)
                return {"emitted": True, "backend": "pillow_pdf_300dpi", "file": out_pdf.name, "bytes": out_pdf.stat().st_size, "sha256": compute_sha256(out_pdf)}
            except Exception:
                pass
        return {"emitted": False, "reason": "pdf_backend_unavailable"}

    @staticmethod
    def export_before_after(orig_png: Optional[Path], revised_png: Path, out_png: Path, fonts: FontRegistry) -> Dict[str, Any]:
        if Image is None or ImageDraw is None or orig_png is None or not orig_png.is_file() or not revised_png.is_file():
            return {"emitted": False, "reason": "comparison_inputs_unavailable"}
        try:
            with Image.open(orig_png) as a_im:
                left = flatten_rgb_white(a_im.copy())
            with Image.open(revised_png) as b_im:
                right = flatten_rgb_white(b_im.copy())
            tgt_h = min(900, max(left.height, right.height))
            lw = max(120, int(round(left.width * (tgt_h / max(1.0, float(left.height))))))
            rw = max(120, int(round(right.width * (tgt_h / max(1.0, float(right.height))))))
            hdr_h, gap, pad = 44, 24, 20
            canvas = Image.new("RGB", (lw + rw + gap + 2 * pad, tgt_h + hdr_h + 2 * pad), (255, 255, 255))
            dr = ImageDraw.Draw(canvas)
            engine = RasterTypesetEngine(fonts)
            engine.draw_line(dr, (pad, pad + 8), "Original / 原图", 20, True, RgbColor(27, 79, 114))
            engine.draw_line(dr, (pad + lw + gap, pad + 8), "Revised / 修订稿", 20, True, RgbColor(15, 110, 82))
            canvas.paste(left.resize((lw, tgt_h), Image.Resampling.LANCZOS), (pad, pad + hdr_h))
            canvas.paste(right.resize((rw, tgt_h), Image.Resampling.LANCZOS), (pad + lw + gap, pad + hdr_h))
            dr.rectangle([pad - 1, pad + hdr_h - 1, pad + lw, pad + hdr_h + tgt_h], outline=(200, 210, 222), width=2)
            dr.rectangle([pad + lw + gap - 1, pad + hdr_h - 1, pad + lw + gap + rw, pad + hdr_h + tgt_h], outline=(15, 110, 82), width=2)
            out_png.parent.mkdir(parents=True, exist_ok=True)
            canvas.save(out_png, format="PNG", dpi=(300, 300))
            return {"emitted": True, "file": out_png.name, "size": list(canvas.size), "dpi": [300, 300], "bytes": out_png.stat().st_size, "sha256": compute_sha256(out_png)}
        except Exception as exc:
            return {"emitted": False, "reason": f"comparison_error:{type(exc).__name__}"}
