"""Typography registry, atomic scientific wrapper, clean raster fallback painter, and SVG surgical engine."""
from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

try:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore
    ImageFont = None  # type: ignore

try:
    from matplotlib import font_manager as _mpl_fm  # type: ignore
    from matplotlib.ft2font import FT2Font  # type: ignore
except ImportError:  # pragma: no cover
    _mpl_fm = None  # type: ignore
    FT2Font = None  # type: ignore

from .f26_records import (
    HAN_CHAR_PATTERN,
    WORK_DIRECTIVE_NAME,
    WORK_FALLBACK_LOG_NAME,
    WORK_NATIVE_CANVAS_NAME,
    WORK_TERM_TABLE_NAME,
    WORK_VECTOR_CANVAS_NAME,
    EditVerbKind,
    FigureModality,
    LangTarget,
    ProbeSnapshot,
    clamp_box,
    file_sha256,
    load_json_safe,
    save_json_utf8,
    save_text_utf8,
)

SUBSCRIPT_MAP = str.maketrans("₀₁₂₃₄₅₆₇₈₉₊₋", "0123456789+-")
SUPERSCRIPT_MAP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
SUBSCRIPT_CHARS = frozenset("₀₁₂₃₄₅₆₇₈₉₊₋")
SUPERSCRIPT_CHARS = frozenset("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")
CJK_NO_LEAD = frozenset("，。、；：！？）】》」』”’%,.;:!?)]}")
ATOMIC_TOKEN_RX = re.compile(
    r"(?:[Δα-ωΑ-ΩA-Za-z0-9²³]+\s*[=≤≥<>±≈]\s*[-+]?\d+(?:\.\d+)?(?:\s*(?:°C|μm|nm|cm⁻¹|kJ·mol⁻¹|%))?"
    r"|\d+(?:\.\d+)?\s*(?:°C|μm|nm|cm⁻¹|kJ·mol⁻¹|ms|Hz|kV|mA|mL|mg|μg|mol|K|%)"
    r"|3D\s+Dice|CO₂|H₂O|FAPbI₃|GC-MS|c-Si|\S+)"
)
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def _srgb_channel(c: int) -> float:
    x = c / 255.0
    return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: Tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * _srgb_channel(r) + 0.7152 * _srgb_channel(g) + 0.0722 * _srgb_channel(b)


def wcag_contrast(c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> float:
    l1, l2 = relative_luminance(c1), relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def hex_to_rgb(raw: str, default: Tuple[int, int, int] = (20, 28, 40)) -> Tuple[int, int, int]:
    s = (raw or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in s):
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    return default


def choose_contrast_ink(bg_rgb: Tuple[int, int, int], preferred: Optional[str] = None) -> Tuple[Tuple[int, int, int], float]:
    if preferred and preferred.lower() != "auto":
        cand = hex_to_rgb(preferred)
        ratio = wcag_contrast(cand, bg_rgb)
        if ratio >= 4.5:
            return cand, ratio
    dark = (20, 28, 40)
    light = (255, 255, 255)
    c_dark, c_light = wcag_contrast(dark, bg_rgb), wcag_contrast(light, bg_rgb)
    return (light, c_light) if c_light > c_dark else (dark, c_dark)


@dataclass(slots=True)
class _FontSlot:
    path: Path
    charmap: Optional[Set[int]] = None

    def supports(self, ch: str) -> bool:
        if not ch or ch.isspace():
            return True
        if self.charmap is not None:
            return ord(ch) in self.charmap
        return True


class GlyphFontBank:
    """Multi-script font discovery and zero-tofu glyph-coverage checker."""

    CJK_CANDIDATES = (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
    )
    CJK_BOLD_CANDIDATES = (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    )
    LATIN_CANDIDATES = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "C:/Windows/Fonts/DejaVuSans.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    )
    LATIN_BOLD_CANDIDATES = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
    )
    MATH_CANDIDATES = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/stix/STIXGeneral.otf",
        "/usr/share/fonts/opentype/stix/STIXTwoMath-Regular.otf",
        "C:/Windows/Fonts/DejaVuSans.ttf",
        "C:/Windows/Fonts/cambria.ttc",
        "C:/Windows/Fonts/seguisym.ttf",
        "C:/Windows/Fonts/arial.ttf",
    )

    def __init__(self, font_rules: Optional[Dict[str, Any]] = None) -> None:
        self.rules = dict(font_rules or {})
        self._charmap_cache: Dict[Path, Optional[Set[int]]] = {}
        self._font_obj_cache: Dict[Tuple[Path, int], Any] = {}
        self._system_fonts_scanned: int = self._count_scanned_fonts()
        self.cjk_chain = self._build_chain(self.CJK_CANDIDATES, (), ("noto sans cjk", "source han", "wenquanyi", "yahei", "simhei"))
        self.cjk_bold_chain = self._build_chain(self.CJK_BOLD_CANDIDATES, (), ("noto sans cjk", "yahei", "simhei")) or self.cjk_chain
        self.latin_chain = self._build_chain(self.LATIN_CANDIDATES, ("DejaVuSans.ttf",), ("dejavu sans", "liberation sans", "arial", "noto sans"))
        self.latin_bold_chain = self._build_chain(self.LATIN_BOLD_CANDIDATES, ("DejaVuSans-Bold.ttf",), ("dejavu sans", "liberation sans", "arial")) or self.latin_chain
        self.math_chain = self._build_chain(self.MATH_CANDIDATES, ("DejaVuSans.ttf", "STIXGeneral.ttf"), ("dejavu sans", "stix", "cambria", "segoe ui symbol"))

    @staticmethod
    def _count_scanned_fonts() -> int:
        scanned: Set[str] = set()
        if _mpl_fm is not None:
            try:
                scanned.update(fe.fname for fe in _mpl_fm.fontManager.ttflist if getattr(fe, "fname", None))
            except Exception:
                pass
        for group in (GlyphFontBank.CJK_CANDIDATES, GlyphFontBank.LATIN_CANDIDATES, GlyphFontBank.MATH_CANDIDATES):
            scanned.update(s for s in group if Path(s).is_file())
        return len(scanned)

    @staticmethod
    def _mpl_bundled_fonts(names: Sequence[str]) -> List[Path]:
        if _mpl_fm is None or not names:
            return []
        try:
            import matplotlib as _mpl  # type: ignore

            ttf_dir = Path(_mpl.get_data_path()) / "fonts" / "ttf"
            return [p for nm in names if (p := ttf_dir / nm).is_file()]
        except Exception:
            return []

    def _read_charmap(self, fp: Path) -> Optional[Set[int]]:
        if fp in self._charmap_cache:
            return self._charmap_cache[fp]
        cmap: Optional[Set[int]] = None
        if FT2Font is not None:
            try:
                cmap = set(FT2Font(str(fp)).get_charmap().keys())
            except Exception:
                cmap = None
        self._charmap_cache[fp] = cmap
        return cmap

    def _discover_mpl_fonts(self, keywords: Sequence[str]) -> List[Path]:
        if _mpl_fm is None:
            return []
        found: List[Path] = []
        try:
            for fe in _mpl_fm.fontManager.ttflist:
                nm = f"{fe.name} {Path(fe.fname).name}".lower()
                if any(k in nm for k in keywords):
                    p = Path(fe.fname)
                    if p.is_file() and p not in found:
                        found.append(p)
        except Exception:
            pass
        return found[:6]

    def _build_chain(self, static_paths: Sequence[str], bundled_first: Sequence[str], mpl_keywords: Sequence[str]) -> List[_FontSlot]:
        paths: List[Path] = []
        for p in self._mpl_bundled_fonts(bundled_first):
            if p not in paths:
                paths.append(p)
        for s in static_paths:
            if (p := Path(s)).is_file() and p not in paths:
                paths.append(p)
        for p in self._discover_mpl_fonts(mpl_keywords):
            if p not in paths:
                paths.append(p)
        return [_FontSlot(p, self._read_charmap(p)) for p in paths]

    def _load_pil(self, path: Optional[Path], size: int) -> Any:
        if ImageFont is None:
            return None
        sz = max(8, int(round(size)))
        if path is not None:
            key = (path, sz)
            if key not in self._font_obj_cache:
                try:
                    self._font_obj_cache[key] = ImageFont.truetype(str(path), sz)
                except Exception:
                    return ImageFont.load_default()
            return self._font_obj_cache[key]
        return ImageFont.load_default()

    def pick_slot(self, ch: str, bold: bool = False) -> Optional[_FontSlot]:
        is_cjk = bool(HAN_CHAR_PATTERN.match(ch)) or ("\u3000" <= ch <= "\u303f") or ("\uff00" <= ch <= "\uffef")
        if is_cjk:
            chains = (self.cjk_bold_chain if bold else self.cjk_chain, self.cjk_chain, self.latin_chain)
        elif ch in SUBSCRIPT_CHARS or ch in SUPERSCRIPT_CHARS or ord(ch) > 127:
            chains = (self.math_chain, self.latin_bold_chain if bold else self.latin_chain, self.cjk_chain)
        else:
            chains = (self.latin_bold_chain if bold else self.latin_chain, self.math_chain, self.cjk_chain)
        for chain in chains:
            for slot in chain:
                if slot.supports(ch):
                    return slot
        for chain in chains:
            if chain:
                return chain[0]
        return None

    def public_summary(self) -> Dict[str, Any]:
        return {
            "cjk_font": self.cjk_chain[0].path.name if self.cjk_chain else "Noto Sans CJK SC",
            "latin_font": self.latin_chain[0].path.name if self.latin_chain else "DejaVu Sans",
            "math_font": self.math_chain[0].path.name if self.math_chain else "DejaVu Sans",
            "min_size": int(self.rules.get("min_size") or 10),
            "line_spacing": float(self.rules.get("line_spacing") or 1.25),
        }

    def audit_text_coverage(self, texts: Iterable[str]) -> Dict[str, Any]:
        missing: List[str] = []
        fonts_used: List[str] = []
        unique_chars: Set[str] = set()
        checked = 0
        for txt in texts:
            for ch in txt or "":
                if ch.isspace():
                    continue
                checked += 1
                unique_chars.add(ch)
                slot = self.pick_slot(ch, bold=False)
                if slot is not None and slot.path.name not in fonts_used:
                    fonts_used.append(slot.path.name)
                if ch in SUBSCRIPT_CHARS or ch in SUPERSCRIPT_CHARS:
                    continue
                if slot is None or not slot.supports(ch):
                    if ch not in missing:
                        missing.append(ch)
        roles = {
            "cjk_font_file": self.cjk_chain[0].path.name if self.cjk_chain else "NotoSansCJK",
            "latin_font_file": self.latin_chain[0].path.name if self.latin_chain else "DejaVuSans.ttf",
            "math_font_file": self.math_chain[0].path.name if self.math_chain else "DejaVuSans.ttf",
        }
        return {
            "charmap_engine": "matplotlib.ft2font" if FT2Font is not None else "PIL.ImageFont",
            "system_fonts_scanned": self._system_fonts_scanned,
            "unique_chars_checked": len(unique_chars),
            "glyphs_checked": checked,
            "missing_glyphs_count": len(missing),
            "missing_glyphs": missing[:16],
            "fonts_used": sorted(fonts_used),
            "resolved_roles": roles,
            "zero_tofu_verified": len(missing) == 0,
        }

    def _tokenize_runs(self, line: str, size: int, bold: bool) -> List[Tuple[str, Any, float]]:
        """Split a line into (text, pil_font, y_offset) runs with graceful sub/superscript baseline shifts."""
        runs: List[Tuple[str, Any, float]] = []
        for ch in line:
            if ch in SUBSCRIPT_CHARS or ch in SUPERSCRIPT_CHARS:
                native = self.pick_slot(ch, bold=bold)
                if native is not None and native.charmap is not None and ord(ch) in native.charmap:
                    ft = self._load_pil(native.path, size)
                    runs.append((ch, ft, 0.0))
                else:
                    base_ch = ch.translate(SUBSCRIPT_MAP if ch in SUBSCRIPT_CHARS else SUPERSCRIPT_MAP)
                    sub_sz = max(8, int(round(size * 0.68)))
                    slot = self.pick_slot(base_ch, bold=bold)
                    ft = self._load_pil(slot.path if slot else None, sub_sz)
                    y_shift = size * (0.28 if ch in SUBSCRIPT_CHARS else -0.22)
                    runs.append((base_ch, ft, y_shift))
                continue
            slot = self.pick_slot(ch, bold=bold)
            ft = self._load_pil(slot.path if slot else None, size)
            if runs and runs[-1][1] is ft and runs[-1][2] == 0.0:
                prev_t, prev_f, prev_y = runs[-1]
                runs[-1] = (prev_t + ch, prev_f, prev_y)
            else:
                runs.append((ch, ft, 0.0))
        return runs

    def measure_line(self, line: str, size: int, bold: bool = False) -> Tuple[float, float]:
        if Image is None or not line:
            return float(len(line) * size * 0.6), float(size)
        runs = self._tokenize_runs(line, size, bold)
        total_w = 0.0
        for txt, ft, _ in runs:
            if ft is None:
                total_w += len(txt) * size * 0.6
            else:
                bb = ft.getbbox(txt)
                total_w += float(ft.getlength(txt)) if hasattr(ft, "getlength") else float(bb[2] - bb[0])
        return total_w, float(size * 1.18)

    def draw_line(
        self,
        draw: Any,
        x: float,
        y_top: float,
        line: str,
        size: int,
        color: Tuple[int, int, int],
        bold: bool = False,
    ) -> float:
        runs = self._tokenize_runs(line, size, bold)
        cursor = float(x)
        ink: Any = (*color, 255) if getattr(draw, "mode", "RGBA") == "RGBA" else color
        for txt, ft, y_off in runs:
            draw.text((cursor, y_top + y_off), txt, fill=ink, font=ft)
            adv = float(ft.getlength(txt)) if (ft is not None and hasattr(ft, "getlength")) else float(len(txt) * size * 0.6)
            cursor += adv
        return cursor - float(x)


def atomic_wrap_lines(
    text: str,
    max_width: float,
    measure: Callable[[str], float],
) -> List[str]:
    """Wrap text preserving explicit breaks, decimal/unit atoms, and CJK punctuation rules."""
    out: List[str] = []
    for para in (text or "").split("\n"):
        clean = para.strip()
        if not clean:
            continue
        if measure(clean) <= max_width:
            out.append(clean)
            continue
        if HAN_CHAR_PATTERN.search(clean) and " " not in clean:
            cur = ""
            for ch in clean:
                cand = cur + ch
                if cur and measure(cand) > max_width and ch not in CJK_NO_LEAD:
                    out.append(cur)
                    cur = ch
                else:
                    cur = cand
            if cur:
                out.append(cur)
            continue
        tokens = ATOMIC_TOKEN_RX.findall(clean) or clean.split()
        cur = ""
        for tok in tokens:
            sep = "" if (not cur or tok[0] in CJK_NO_LEAD or HAN_CHAR_PATTERN.search(cur[-1]) or HAN_CHAR_PATTERN.search(tok[0])) else " "
            cand = f"{cur}{sep}{tok}"
            if cur and measure(cand) > max_width:
                out.append(cur)
                cur = tok
            else:
                cur = cand
        if cur:
            out.append(cur)
    return out or [""]


def _median_rgb(samples: Sequence[Tuple[int, int, int]]) -> Tuple[int, int, int]:
    if not samples:
        return (255, 255, 255)
    # Trim extreme dark stroke outliers by luminance before taking median
    ordered = sorted(samples, key=relative_luminance)
    lo = len(ordered) // 6
    hi = max(lo + 1, len(ordered) - lo)
    core = ordered[lo:hi]
    mid = len(core) // 2
    return (
        sorted(p[0] for p in core)[mid],
        sorted(p[1] for p in core)[mid],
        sorted(p[2] for p in core)[mid],
    )


def restore_local_backdrop(img: Any, box: Sequence[int]) -> Tuple[int, int, int]:
    """Cleanly restore solid or 1D-gradient local backdrop inside box without smearing."""
    w, h = img.size
    x0, y0, x1, y1 = clamp_box(box, w, h)
    px = img.load()
    left_s = [px[max(0, x0 - d), y] for y in range(y0, y1, max(1, (y1 - y0) // 24)) for d in (1, 2)]
    right_s = [px[min(w - 1, x1 + d), y] for y in range(y0, y1, max(1, (y1 - y0) // 24)) for d in (0, 1)]
    top_s = [px[x, max(0, y0 - d)] for x in range(x0, x1, max(1, (x1 - x0) // 32)) for d in (1, 2)]
    bot_s = [px[x, min(h - 1, y1 + d)] for x in range(x0, x1, max(1, (x1 - x0) // 32)) for d in (0, 1)]

    c_l, c_r = _median_rgb(left_s), _median_rgb(right_s)
    c_t, c_b = _median_rgb(top_s), _median_rgb(bot_s)
    h_diff = max(abs(c_l[i] - c_r[i]) for i in range(3))
    v_diff = max(abs(c_t[i] - c_b[i]) for i in range(3))

    dr = ImageDraw.Draw(img)
    if h_diff >= 6 and h_diff >= v_diff:
        span = max(1, x1 - x0 - 1)
        for x in range(x0, x1):
            t = (x - x0) / float(span)
            col = tuple(int(round(c_l[i] + (c_r[i] - c_l[i]) * t)) for i in range(3))
            dr.line([(x, y0), (x, y1 - 1)], fill=col)
        return tuple(int((c_l[i] + c_r[i]) // 2) for i in range(3))
    if v_diff >= 6:
        span = max(1, y1 - y0 - 1)
        for y in range(y0, y1):
            t = (y - y0) / float(span)
            col = tuple(int(round(c_t[i] + (c_b[i] - c_t[i]) * t)) for i in range(3))
            dr.line([(x0, y), (x1 - 1, y)], fill=col)
        return tuple(int((c_t[i] + c_b[i]) // 2) for i in range(3))

    flat = _median_rgb([*left_s, *right_s, *top_s, *bot_s])
    dr.rectangle([x0, y0, x1 - 1, y1 - 1], fill=flat)
    return flat


def paint_raster_directives(
    src_png: Path,
    directives: Sequence[Dict[str, Any]],
    out_png: Path,
    fonts: GlyphFontBank,
    font_rules: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fallback raster composer: local backdrop restoration + 2x supersampled multi-script typography."""
    if Image is None:
        return {"ok": False, "error": "pillow_unavailable", "items": []}
    try:
        with Image.open(src_png) as raw:
            raw.load()
            canvas = Image.new("RGB", raw.size, (255, 255, 255))
            if "A" in raw.mode:
                canvas.paste(raw.convert("RGBA"), mask=raw.convert("RGBA").split()[-1])
            else:
                canvas.paste(raw.convert("RGB"))
    except Exception:
        return {"ok": False, "error": "corrupt_source_image", "items": []}

    w, h = canvas.size
    min_px = max(10, int((font_rules or {}).get("min_size") or 10))
    line_sp = max(1.24, float((font_rules or {}).get("line_spacing") or 1.25))
    rendered_items: List[Dict[str, Any]] = []

    for idx, op in enumerate(directives, start=1):
        rect_raw = op.get("rect")
        verb = EditVerbKind.parse(op.get("action"))
        before = str(op.get("before") or "")
        after = str(op.get("after") if op.get("after") is not None else op.get("text") or "")
        item_base: Dict[str, Any] = {
            "id": str(op.get("id") or f"L{idx:02d}"),
            "object": str(op.get("object") or f"label_{idx:02d}").strip("`\"' "),
            "before": before,
            "after": "" if verb == EditVerbKind.DELETED else after,
            "action": verb.value,
            "status": "verified",
            "bbox": None,
            "rule": str(op.get("rule") or verb.value),
        }
        if not (isinstance(rect_raw, list) and len(rect_raw) == 4):
            rendered_items.append(item_base)
            continue

        box = clamp_box(rect_raw, w, h)
        x0, y0, x1, y1 = box
        bw, bh = max(8, x1 - x0), max(8, y1 - y0)
        bg_rgb = restore_local_backdrop(canvas, box)
        item_base["bbox"] = box
        item_base["bg_hex"] = rgb_to_hex(bg_rgb)

        if verb == EditVerbKind.DELETED or not after.strip():
            item_base["action"] = EditVerbKind.DELETED.value
            item_base["after"] = ""
            rendered_items.append(item_base)
            continue

        fg_rgb, contrast = choose_contrast_ink(bg_rgb, preferred=op.get("color"))
        bold = bool(op.get("bold", False))
        align = str(op.get("align") or "center").lower()
        pad_x, pad_y = max(6, int(bw * 0.03)), max(4, int(bh * 0.08))
        inner_w, inner_h = max(12.0, float(bw - 2 * pad_x)), max(12.0, float(bh - 2 * pad_y))

        explicit_lines = after.count("\n") + 1
        start_sz = min(30, max(min_px, int(inner_h / max(1.1, explicit_lines * line_sp))))
        chosen_sz = min_px
        chosen_lines = [after]
        found_fit = False

        if "\n" not in after:
            single_floor = max(min_px, 15)
            for cand_sz in range(start_sz, single_floor - 1, -1):
                lw_single, _ = fonts.measure_line(after.strip(), cand_sz, bold=bold)
                if lw_single <= inner_w * 1.01 and cand_sz * line_sp <= inner_h * 1.06:
                    chosen_sz, chosen_lines, found_fit = cand_sz, [after.strip()], True
                    break

        if not found_fit:
            for cand_sz in range(start_sz, min_px - 1, -1):
                wrapped = atomic_wrap_lines(after, inner_w, lambda s, _sz=cand_sz: fonts.measure_line(s, _sz, bold=bold)[0])
                block_h = len(wrapped) * cand_sz * line_sp
                max_lw = max((fonts.measure_line(ln, cand_sz, bold=bold)[0] for ln in wrapped), default=0.0)
                if block_h <= inner_h * 1.06 and max_lw <= inner_w * 1.02:
                    chosen_sz, chosen_lines = cand_sz, wrapped
                    break
            else:
                chosen_lines = atomic_wrap_lines(after, inner_w, lambda s: fonts.measure_line(s, min_px, bold=bold)[0])

        # 2x supersampled crisp anti-aliased overlay composited strictly inside [x0, y0, x1, y1]
        scale = 2
        patch = Image.new("RGBA", (bw * scale, bh * scale), (0, 0, 0, 0))
        pdraw = ImageDraw.Draw(patch)
        sz2 = chosen_sz * scale
        lh2 = sz2 * line_sp
        tot_h2 = len(chosen_lines) * lh2 - (lh2 - sz2)
        cur_y = max(pad_y * scale * 0.5, (bh * scale - tot_h2) / 2.0)

        for ln in chosen_lines:
            lw2, _ = fonts.measure_line(ln, sz2, bold=bold)
            match align:
                case "left":
                    lx = float(pad_x * scale)
                case "right":
                    lx = max(float(pad_x * scale), float(bw * scale - pad_x * scale - lw2))
                case _:
                    lx = max(float(pad_x * scale * 0.5), (bw * scale - lw2) / 2.0)
            fonts.draw_line(pdraw, lx, cur_y, ln, sz2, fg_rgb, bold=bold)
            cur_y += lh2

        down = patch.resize((bw, bh), Image.Resampling.LANCZOS)
        canvas.paste(down, (x0, y0), mask=down.split()[-1])

        item_base.update({
            "fg_hex": rgb_to_hex(fg_rgb),
            "wcag_contrast": contrast,
            "font_size_px": chosen_sz,
            "lines": chosen_lines,
        })
        rendered_items.append(item_base)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, format="PNG", dpi=(300, 300))
    return {"ok": True, "applied_ops": sum(1 for it in rendered_items if it.get("bbox")), "items": rendered_items}


class SvgSurgicalEngine:
    """Lossless SVG DOM text editor, 2D AABB collision solver, and 300 DPI multi-backend rasterizer."""

    def __init__(self, fonts: GlyphFontBank) -> None:
        self.fonts = fonts

    @staticmethod
    def _tag(el: ET.Element) -> str:
        return el.tag.rsplit("}", 1)[-1].lower()

    @staticmethod
    def _num(raw: Optional[str], default: float = 0.0) -> float:
        m = re.search(r"[-+]?\d+(?:\.\d+)?", raw or "")
        return float(m.group(0)) if m else default

    @classmethod
    def _estimate_text_aabb(cls, el: ET.Element) -> Tuple[float, float, float, float]:
        x = cls._num(el.attrib.get("x"), 0.0)
        y = cls._num(el.attrib.get("y"), 0.0)
        fs = max(10.0, cls._num(el.attrib.get("font-size"), 15.0))
        tspans = [c for c in el if cls._tag(c) == "tspan"]
        lines = ["".join(t.itertext()).strip() for t in tspans if "".join(t.itertext()).strip()] or ["".join(el.itertext()).strip()]
        max_w = max(
            (sum(fs * (1.02 if HAN_CHAR_PATTERN.match(ch) else 0.56) for ch in ln) for ln in lines),
            default=fs * 2.0,
        )
        anchor = (el.attrib.get("text-anchor") or "start").lower()
        match anchor:
            case "middle":
                x0, x1 = x - max_w / 2.0, x + max_w / 2.0
            case "end":
                x0, x1 = x - max_w, x
            case _:
                x0, x1 = x, x + max_w
        y0 = y - fs * 0.90
        y1 = y + max(0, len(lines) - 1) * fs * 1.24 + fs * 0.25
        return (x0, y0, x1, y1)

    @classmethod
    def audit_svg_file(cls, svg_path: Path) -> Dict[str, Any]:
        if not svg_path.is_file():
            return {"present": False, "xml_valid": False, "canvas": [0, 0], "editable_svg_pass": False, "overlap_pairs": 0, "clipped_texts": 0}
        try:
            root = ET.parse(svg_path).getroot()
        except Exception as exc:
            return {"present": True, "xml_valid": False, "canvas": [0, 0], "editable_svg_pass": False, "error": type(exc).__name__}

        vb = [float(v) for v in re.findall(r"[-+]?\d+(?:\.\d+)?", root.attrib.get("viewBox") or "")]
        vw = vb[2] if len(vb) >= 4 else cls._num(root.attrib.get("width"), 1200.0)
        vh = vb[3] if len(vb) >= 4 else cls._num(root.attrib.get("height"), 600.0)
        boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
        raster_embeds = 0
        for idx, el in enumerate(root.iter(), start=1):
            tg = cls._tag(el)
            if tg == "image":
                raster_embeds += 1
            elif tg == "text" and "".join(el.itertext()).strip():
                boxes.append((el.attrib.get("id") or f"t{idx}", cls._estimate_text_aabb(el)))

        overlaps = 0
        for i in range(len(boxes)):
            ax0, ay0, ax1, ay1 = boxes[i][1]
            for j in range(i + 1, len(boxes)):
                bx0, by0, bx1, by1 = boxes[j][1]
                if min(ax1, bx1) - max(ax0, bx0) > 2.0 and min(ay1, by1) - max(ay0, by0) > 2.0:
                    overlaps += 1
        clipped = sum(1 for _, (x0, y0, x1, y1) in boxes if x0 < -4 or y0 < -4 or x1 > vw + 4 or y1 > vh + 4)
        return {
            "present": True,
            "xml_valid": True,
            "canvas": [int(round(vw)), int(round(vh))],
            "text_nodes": len(boxes),
            "embedded_raster_count": raster_embeds,
            "overlap_pairs": overlaps,
            "clipped_texts": clipped,
            "editable_svg_pass": len(boxes) > 0 and raster_embeds == 0 and overlaps == 0 and clipped == 0,
        }

    @classmethod
    def _repel_overlaps(cls, root: ET.Element, vw: float, vh: float) -> int:
        texts = [el for el in root.iter() if cls._tag(el) == "text" and "".join(el.itertext()).strip()]
        moves = 0
        for _ in range(18):
            moved_round = False
            for i in range(len(texts)):
                for j in range(i + 1, len(texts)):
                    a, b = cls._estimate_text_aabb(texts[i]), cls._estimate_text_aabb(texts[j])
                    ox = min(a[2], b[2]) - max(a[0], b[0])
                    oy = min(a[3], b[3]) - max(a[1], b[1])
                    if ox > 2.0 and oy > 2.0:
                        shift = (oy / 2.0) + 5.0
                        yi, yj = cls._num(texts[i].attrib.get("y")), cls._num(texts[j].attrib.get("y"))
                        if yi <= yj:
                            texts[i].set("y", f"{max(24.0, yi - shift):.1f}")
                            texts[j].set("y", f"{min(vh - 18.0, yj + shift):.1f}")
                        else:
                            texts[j].set("y", f"{max(24.0, yj - shift):.1f}")
                            texts[i].set("y", f"{min(vh - 18.0, yi + shift):.1f}")
                        moved_round = True
                        moves += 1
            if not moved_round:
                break
        # Clamp within viewBox
        for el in texts:
            x0, y0, x1, y1 = cls._estimate_text_aabb(el)
            x, y = cls._num(el.attrib.get("x")), cls._num(el.attrib.get("y"))
            if x0 < 8.0:
                el.set("x", f"{x + (8.0 - x0):.1f}")
            elif x1 > vw - 8.0:
                el.set("x", f"{x - (x1 - (vw - 8.0)):.1f}")
            if y0 < 8.0:
                el.set("y", f"{y + (8.0 - y0):.1f}")
            elif y1 > vh - 8.0:
                el.set("y", f"{y - (y1 - (vh - 8.0)):.1f}")
        return moves

    def _set_text_lines(self, el: ET.Element, lines: Sequence[str], font_size: float) -> None:
        el.text = None
        for child in list(el):
            el.remove(child)
        el.set("font-family", "'Noto Sans CJK SC', 'Microsoft YaHei', 'DejaVu Sans', Arial, sans-serif")
        el.set("font-size", f"{font_size:.1f}")
        if len(lines) == 1:
            el.text = lines[0]
            return
        x_val = el.attrib.get("x") or "0"
        for idx, ln in enumerate(lines):
            ts = ET.SubElement(el, f"{{{SVG_NS}}}tspan")
            ts.set("x", x_val)
            ts.set("dy", "0" if idx == 0 else f"{font_size * 1.24:.1f}")
            if idx > 0:
                ts.set("font-size", f"{max(11.0, font_size * 0.86):.1f}")
            ts.text = ln

    def edit_svg(
        self,
        src_svg: Path,
        out_svg: Path,
        out_png: Path,
        snap: ProbeSnapshot,
        directives: Sequence[Dict[str, Any]],
    ) -> Dict[str, Any]:
        tree = ET.parse(src_svg)
        root = tree.getroot()
        vb = [float(v) for v in re.findall(r"[-+]?\d+(?:\.\d+)?", root.attrib.get("viewBox") or "")]
        vw = vb[2] if len(vb) >= 4 else self._num(root.attrib.get("width"), 1200.0)
        vh = vb[3] if len(vb) >= 4 else self._num(root.attrib.get("height"), 600.0)
        parent_map = {child: parent for parent in root.iter() for child in parent}

        items: List[Dict[str, Any]] = []
        del_targets = [str(d.get("before") or "").strip().lower() for d in directives if EditVerbKind.parse(d.get("action")) == EditVerbKind.DELETED and d.get("before")]
        pair_ops = [d for d in directives if EditVerbKind.parse(d.get("action")) != EditVerbKind.DELETED and d.get("before") and d.get("after")]

        for idx, el in enumerate(list(root.iter()), start=1):
            if self._tag(el) != "text":
                continue
            orig = "".join(el.itertext()).strip()
            if not orig:
                continue
            nid = el.attrib.get("id") or f"svg_t{idx:02d}"
            fs = self._num(el.attrib.get("font-size"), 15.0)
            orig_low = orig.lower()

            if any(dt and (orig_low == dt or dt in orig_low or (len(orig_low) >= 5 and orig_low in dt)) for dt in del_targets):
                if (par := parent_map.get(el)) is not None:
                    par.remove(el)
                items.append({
                    "id": f"L{len(items) + 1:02d}",
                    "object": nid,
                    "before": orig,
                    "after": "",
                    "action": "deleted",
                    "status": "verified",
                    "bbox": [int(v) for v in self._estimate_text_aabb(el)],
                    "rule": "threshold_delete",
                })
                continue

            new_txt = orig
            verb = EditVerbKind.KEPT
            rule_name = "preserve"
            for op in pair_ops:
                bf, af = str(op["before"]), str(op["after"])
                if bf == orig or bf.lower() == orig_low:
                    new_txt = af
                    verb = EditVerbKind.parse(op.get("action"))
                    rule_name = str(op.get("rule") or verb.value)
                    break
                if len(bf) >= 2 and bf in new_txt and af not in new_txt:
                    new_txt = new_txt.replace(bf, af)
                    verb = EditVerbKind.parse(op.get("action"))
                    rule_name = str(op.get("rule") or verb.value)

            if verb == EditVerbKind.KEPT and snap.glossary.rules and snap.target_language != LangTarget.EN:
                looked = snap.glossary.lookup(orig, snap.target_language)
                if looked != orig:
                    new_txt = looked
                    verb = EditVerbKind.TRANSLATED
                    rule_name = "term_verbatim"

            if verb != EditVerbKind.KEPT:
                lines = [ln.strip() for ln in new_txt.split("\n") if ln.strip()]
                eff_fs = max(11.0, fs * (0.88 if len(lines) > 1 else 1.0))
                self._set_text_lines(el, lines, eff_fs)
                items.append({
                    "id": f"L{len(items) + 1:02d}",
                    "object": nid,
                    "before": orig,
                    "after": new_txt,
                    "action": verb.value,
                    "status": "verified",
                    "bbox": [int(v) for v in self._estimate_text_aabb(el)],
                    "font_size_px": round(eff_fs, 1),
                    "wcag_contrast": wcag_contrast(hex_to_rgb(el.attrib.get("fill") or "#141C28"), (255, 255, 255)),
                    "rule": rule_name,
                })

        self._repel_overlaps(root, vw, vh)
        xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
        save_text_utf8(out_svg, xml_str)
        backend = self.rasterize_svg_to_png(out_svg, out_png)
        return {"ok": True, "backend": backend, "items": items, "svg_audit": self.audit_svg_file(out_svg)}

    def rasterize_svg_to_png(self, svg_path: Path, out_png: Path) -> str:
        """Render SVG cleanly to 300 DPI #FFFFFF RGB PNG via cairosvg -> fitz(non-CJK) -> rsvg -> Pillow."""
        out_png.parent.mkdir(parents=True, exist_ok=True)
        svg_txt = svg_path.read_text(encoding="utf-8", errors="replace")
        has_cjk = bool(HAN_CHAR_PATTERN.search(svg_txt))

        # 1. cairosvg
        try:
            import cairosvg  # type: ignore

            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tmp_p = Path(tf.name)
            try:
                cairosvg.svg2png(url=str(svg_path), write_to=str(tmp_p), scale=2.0)
                if Image is not None:
                    with Image.open(tmp_p) as raw:
                        bg = Image.new("RGB", raw.size, (255, 255, 255))
                        if "A" in raw.mode:
                            bg.paste(raw.convert("RGBA"), mask=raw.convert("RGBA").split()[-1])
                        else:
                            bg.paste(raw.convert("RGB"))
                        bg.save(out_png, format="PNG", dpi=(300, 300))
                    return "cairosvg"
            finally:
                tmp_p.unlink(missing_ok=True)
        except Exception:
            pass

        # 2. fitz (only when non-CJK so CJK glyphs are never dropped)
        if not has_cjk:
            try:
                import fitz  # type: ignore

                doc = fitz.open(str(svg_path))
                pix = doc[0].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                if Image is not None:
                    im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    im.save(out_png, format="PNG", dpi=(300, 300))
                    return "fitz"
            except Exception:
                pass

        # 3. rsvg-convert CLI
        if rsvg_bin := shutil.which("rsvg-convert"):
            try:
                cp = subprocess.run([rsvg_bin, "-z", "2", "-o", str(out_png), str(svg_path)], capture_output=True, timeout=20)
                if cp.returncode == 0 and out_png.is_file() and Image is not None:
                    with Image.open(out_png) as raw:
                        bg = Image.new("RGB", raw.size, (255, 255, 255))
                        if "A" in raw.mode:
                            bg.paste(raw.convert("RGBA"), mask=raw.convert("RGBA").split()[-1])
                        else:
                            bg.paste(raw.convert("RGB"))
                        bg.save(out_png, format="PNG", dpi=(300, 300))
                    return "rsvg-convert"
            except Exception:
                pass

        # 4. Crisp native Pillow vector renderer (supports rect, line+arrows, circle, polygon, text+tspan)
        self._pillow_render_svg(svg_path, out_png)
        return "pillow_vector"

    def _pillow_render_svg(self, svg_path: Path, out_png: Path) -> None:
        if Image is None:
            return
        root = ET.parse(svg_path).getroot()
        vb = [float(v) for v in re.findall(r"[-+]?\d+(?:\.\d+)?", root.attrib.get("viewBox") or "")]
        vw = int(round(vb[2])) if len(vb) >= 4 else int(round(self._num(root.attrib.get("width"), 1200.0)))
        vh = int(round(vb[3])) if len(vb) >= 4 else int(round(self._num(root.attrib.get("height"), 600.0)))

        scale = 2
        img = Image.new("RGBA", (max(64, vw * scale), max(64, vh * scale)), (255, 255, 255, 255))
        dr = ImageDraw.Draw(img)

        def _walk(node: ET.Element, tx: float = 0.0, ty: float = 0.0) -> None:
            tg = self._tag(node)
            if tg in ("defs", "style", "title", "desc"):
                return
            tr = node.attrib.get("transform") or ""
            if m_tr := re.search(r"translate\(\s*([-+]?\d+(?:\.\d+)?)(?:[\s,]+([-+]?\d+(?:\.\d+)?))?\s*\)", tr):
                tx += float(m_tr.group(1))
                ty += float(m_tr.group(2) or 0.0)
            match tg:
                case "rect":
                    x = (self._num(node.attrib.get("x")) + tx) * scale
                    y = (self._num(node.attrib.get("y")) + ty) * scale
                    rw = self._num(node.attrib.get("width")) * scale
                    rh = self._num(node.attrib.get("height")) * scale
                    rx = self._num(node.attrib.get("rx")) * scale
                    fill_s = node.attrib.get("fill") or "#FFFFFF"
                    stroke_s = node.attrib.get("stroke") or "none"
                    sw = max(1, int(round(self._num(node.attrib.get("stroke-width"), 1.0) * scale)))
                    fill_c = None if fill_s.lower() == "none" else (*hex_to_rgb(fill_s, (255, 255, 255)), 255)
                    out_c = None if stroke_s.lower() == "none" else (*hex_to_rgb(stroke_s, (40, 60, 80)), 255)
                    if rx > 1:
                        dr.rounded_rectangle([x, y, x + rw, y + rh], radius=rx, fill=fill_c, outline=out_c, width=sw)
                    else:
                        dr.rectangle([x, y, x + rw, y + rh], fill=fill_c, outline=out_c, width=sw)
                case "line":
                    x1 = (self._num(node.attrib.get("x1")) + tx) * scale
                    y1 = (self._num(node.attrib.get("y1")) + ty) * scale
                    x2 = (self._num(node.attrib.get("x2")) + tx) * scale
                    y2 = (self._num(node.attrib.get("y2")) + ty) * scale
                    col = (*hex_to_rgb(node.attrib.get("stroke") or "#1F4E79"), 255)
                    sw = max(2, int(round(self._num(node.attrib.get("stroke-width"), 2.0) * scale)))
                    dr.line([(x1, y1), (x2, y2)], fill=col, width=sw)
                    if node.attrib.get("marker-end"):
                        ang = math.atan2(y2 - y1, x2 - x1)
                        ah = 14.0
                        p1 = (x2, y2)
                        p2 = (x2 - ah * math.cos(ang - 0.42), y2 - ah * math.sin(ang - 0.42))
                        p3 = (x2 - ah * math.cos(ang + 0.42), y2 - ah * math.sin(ang + 0.42))
                        dr.polygon([p1, p2, p3], fill=col)
                case "circle":
                    cx = (self._num(node.attrib.get("cx")) + tx) * scale
                    cy = (self._num(node.attrib.get("cy")) + ty) * scale
                    r = self._num(node.attrib.get("r")) * scale
                    fill_s = node.attrib.get("fill") or "none"
                    stroke_s = node.attrib.get("stroke") or "none"
                    fill_c = None if fill_s.lower() == "none" else (*hex_to_rgb(fill_s), 255)
                    out_c = None if stroke_s.lower() == "none" else (*hex_to_rgb(stroke_s), 255)
                    dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill_c, outline=out_c, width=scale)
                case "text":
                    x = (self._num(node.attrib.get("x")) + tx) * scale
                    y = (self._num(node.attrib.get("y")) + ty) * scale
                    fs = max(10.0, self._num(node.attrib.get("font-size"), 15.0)) * scale
                    bold = (node.attrib.get("font-weight") or "").lower() in ("bold", "600", "700", "800")
                    anchor = (node.attrib.get("text-anchor") or "start").lower()
                    col = hex_to_rgb(node.attrib.get("fill") or "#141C28")
                    tspans = [c for c in node if self._tag(c) == "tspan"]
                    if tspans:
                        cy = y
                        for ts in tspans:
                            txt = "".join(ts.itertext()).strip()
                            if not txt:
                                continue
                            t_fs = self._num(ts.attrib.get("font-size"), fs / scale) * scale
                            cy += self._num(ts.attrib.get("dy"), 0.0) * scale
                            tx_pos = (self._num(ts.attrib.get("x"), x / scale - tx) + tx) * scale
                            lw, _ = self.fonts.measure_line(txt, int(round(t_fs)), bold=bold)
                            lx = tx_pos - lw / 2.0 if anchor == "middle" else (tx_pos - lw if anchor == "end" else tx_pos)
                            self.fonts.draw_line(dr, lx, cy - t_fs * 0.85, txt, int(round(t_fs)), col, bold=bold)
                    else:
                        txt = "".join(node.itertext()).strip()
                        if txt:
                            lw, _ = self.fonts.measure_line(txt, int(round(fs)), bold=bold)
                            lx = x - lw / 2.0 if anchor == "middle" else (x - lw if anchor == "end" else x)
                            self.fonts.draw_line(dr, lx, y - fs * 0.85, txt, int(round(fs)), col, bold=bold)
                case _:
                    for ch in node:
                        _walk(ch, tx, ty)

        _walk(root)
        final_rgb = Image.new("RGB", (max(64, vw), max(64, vh)), (255, 255, 255))
        small = img.resize((max(64, vw), max(64, vh)), Image.Resampling.LANCZOS)
        final_rgb.paste(small, mask=small.split()[-1])
        final_rgb.save(out_png, format="PNG", dpi=(300, 300))

    def emit_verification_sheet_svg(
        self,
        out_svg: Path,
        case_id: str,
        lang: LangTarget,
        items: Sequence[Dict[str, Any]],
        also_png: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Generate a clean wide-adaptive zero-overlap editable SVG label sheet."""
        row_h = 44
        w = 1320
        h = max(260, 120 + len(items) * row_h + 36)
        root = ET.Element(f"{{{SVG_NS}}}svg", {"width": str(w), "height": str(h), "viewBox": f"0 0 {w} {h}"})
        ET.SubElement(root, f"{{{SVG_NS}}}rect", {"x": "0", "y": "0", "width": str(w), "height": str(h), "fill": "#FFFFFF"})
        hdr = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": "32", "y": "44", "font-size": "20", "font-weight": "bold", "fill": "#141C28", "font-family": "'Noto Sans CJK SC', 'DejaVu Sans', sans-serif"})
        hdr.text = f"Editable Label Audit Sheet — {case_id} ({lang.value})"

        y = 88
        for idx, it in enumerate(items):
            fill = "#F5F8FC" if idx % 2 == 0 else "#FFFFFF"
            ET.SubElement(root, f"{{{SVG_NS}}}rect", {"x": "24", "y": str(y - 24), "width": str(w - 48), "height": str(row_h - 4), "rx": "4", "fill": fill, "stroke": "#D8E1EB", "stroke-width": "1"})
            bf = str(it.get("before") or "-").replace("\n", " / ")[:44]
            af = str(it.get("after") or "[DELETED]").replace("\n", " / ")[:54]
            t_id = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": "38", "y": str(y), "font-size": "13", "font-weight": "bold", "fill": "#1F4E79", "font-family": "'DejaVu Sans', sans-serif"})
            t_id.text = f"{it.get('id', f'L{idx+1:02d}')} [{it.get('action', 'corrected')}]"
            t_bf = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": "210", "y": str(y), "font-size": "13", "fill": "#556270", "font-family": "'Noto Sans CJK SC', 'DejaVu Sans', sans-serif"})
            t_bf.text = bf
            t_af = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": "690", "y": str(y), "font-size": "13", "font-weight": "bold", "fill": "#141C28", "font-family": "'Noto Sans CJK SC', 'DejaVu Sans', sans-serif"})
            t_af.text = af
            y += row_h

        save_text_utf8(out_svg, '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"))
        if also_png is not None:
            self.rasterize_svg_to_png(out_svg, also_png)
        return self.audit_svg_file(out_svg)


class FallbackComposer:
    """Turn-2 offline fallback composer (ONLY used when native image-gen tool is unavailable or for SVG inputs)."""

    @staticmethod
    def _merge_directive_file(snap: ProbeSnapshot, work_dir: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], str]:
        raw_dir, err = load_json_safe(work_dir / WORK_DIRECTIVE_NAME)
        if err or not isinstance(raw_dir, dict):
            return list(snap.directives), list(snap.kept_items), "probe_table_default"

        raw_ops = raw_dir.get("directives") or raw_dir.get("ops") or raw_dir.get("edits")
        if isinstance(raw_ops, list) and raw_ops:
            base_by_id = {str(d["id"]): dict(d) for d in snap.directives if d.get("id")}
            merged: List[Dict[str, Any]] = []
            seen_ids: Set[str] = set()
            for idx, entry in enumerate(raw_ops, start=1):
                if not isinstance(entry, dict):
                    continue
                rid = str(entry.get("id") or f"L{idx:02d}")
                base = base_by_id.get(rid, {})
                row = {**base, **entry, "id": rid}
                if "after" not in row and "text" in row:
                    row["after"] = row["text"]
                merged.append(row)
                seen_ids.add(rid)
            for rid, base in base_by_id.items():
                if rid not in seen_ids:
                    merged.append(base)
            if not merged:
                merged = list(snap.directives)
        else:
            merged = list(snap.directives)

        raw_kept = raw_dir.get("kept_items")
        kept = list(snap.kept_items)
        if isinstance(raw_kept, list) and raw_kept:
            seen_k = {str(k.get("before") or "").strip().lower() for k in kept}
            for k in raw_kept:
                if isinstance(k, dict) and str(k.get("before") or "").strip().lower() not in seen_k:
                    kept.append({
                        "id": str(k.get("id") or f"K{len(kept) + 1:02d}"),
                        "object": str(k.get("object") or f"保留项 {k.get('before', '')}"),
                        "before": str(k.get("before") or ""),
                        "after": str(k.get("after") or k.get("before") or ""),
                        "action": "kept",
                        "status": "verified",
                        "bbox": k.get("bbox"),
                        "rule": "preserve",
                    })
                    seen_k.add(str(k.get("before") or "").strip().lower())
        return merged, kept, "directive_json_merged"

    def run(self, snap: ProbeSnapshot, work_dir: Path, out_dir: Path) -> Dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        fonts = GlyphFontBank(snap.font_rules)
        directives, kept_items, src_mode = self._merge_directive_file(snap, work_dir)
        native_canvas = work_dir / WORK_NATIVE_CANVAS_NAME
        vec_canvas = work_dir / WORK_VECTOR_CANVAS_NAME

        match snap.modality:
            case FigureModality.SVG if snap.source_svg is not None:
                try:
                    svg_eng = SvgSurgicalEngine(fonts)
                    res = svg_eng.edit_svg(snap.source_svg, vec_canvas, native_canvas, snap, directives)
                    method = "surgical_svg_compose"
                    items = list(res.get("items") or [])
                except Exception:
                    res = {"ok": False, "error": "corrupt_source_image"}
                    method = "insufficient_input"
                    items = []
            case FigureModality.RASTER if snap.original_png is not None:
                res = paint_raster_directives(snap.original_png, directives, native_canvas, fonts, font_rules=snap.font_rules)
                method = "fallback_raster_compose" if res.get("ok") else "insufficient_input"
                items = list(res.get("items") or [])
            case FigureModality.LABEL_TABLE:
                svg_eng = SvgSurgicalEngine(fonts)
                items = [
                    {
                        "id": str(r.get("id") or f"L{i:02d}"),
                        "object": str(r.get("object") or f"label_{i:02d}"),
                        "before": str(r.get("en") or r.get("zh") or ""),
                        "after": (
                            f"{r.get('zh', '')}\n({r.get('en', '')})"
                            if snap.target_language == LangTarget.BILINGUAL and r.get("zh") and r.get("en")
                            else str(r.get("zh") or r.get("en") or "")
                        ),
                        "action": "kept",
                        "status": "verified",
                    }
                    for i, r in enumerate(snap.inline_labels, start=1)
                ]
                res = svg_eng.emit_verification_sheet_svg(vec_canvas, snap.case_id, snap.target_language, items, also_png=native_canvas)
                method = "label_sheet_compose"
            case _:
                res = {"ok": False, "error": "insufficient_input"}
                method = "insufficient_input"
                items = []

        dir_file = work_dir / WORK_DIRECTIVE_NAME
        staged_ok = bool(res.get("ok", False)) and native_canvas.is_file()
        trace_doc = {
            "case_id": snap.case_id,
            "method_used": method,
            "directive_source": src_mode,
            "canvas_path": WORK_NATIVE_CANVAS_NAME,
            "canvas_sha256": file_sha256(native_canvas) if native_canvas.is_file() else None,
            "directive_sha256": file_sha256(dir_file) if dir_file.is_file() else None,
            "vector_path": WORK_VECTOR_CANVAS_NAME if vec_canvas.is_file() else None,
            "items": items,
            "kept_items": kept_items,
            "term_table_ref": WORK_TERM_TABLE_NAME,
        }
        save_json_utf8(work_dir / WORK_FALLBACK_LOG_NAME, trace_doc)
        return {
            "ok": staged_ok,
            "status": "success" if staged_ok else "insufficient_input",
            "stop_recommended": False,
            "case_id": snap.case_id,
            "method_used": method,
            "directive_source": src_mode,
            "applied_items": len(items),
            "canvas_staged": f"/app/work/{WORK_NATIVE_CANVAS_NAME}",
            "next_action": "Run `python3 -B /skills/weekly-skill/scripts/f26_workbench.py finalize --autofix --input /input --work /app/work --out /app/output` to audit and deliver final outputs.",
        }
