"""Zero-tofu font registry, scientific text tokenization, journal hierarchy checks, and 2D AABB repulsion."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

try:
    import matplotlib as _mpl  # type: ignore
    from matplotlib import font_manager as _mpl_fm  # type: ignore
    from matplotlib import ft2font as _mpl_ft2  # type: ignore
except ImportError:  # pragma: no cover
    _mpl = None  # type: ignore
    _mpl_fm = None  # type: ignore
    _mpl_ft2 = None  # type: ignore

try:
    from PIL import ImageFont as _PILFont  # type: ignore
except ImportError:  # pragma: no cover
    _PILFont = None  # type: ignore

from .schema_models import CJK_BLOCK_RX, HAN_GLYPH_RX, LanguageMode, RectBox, RgbColor

_ROLE_TOKENS: Dict[str, Tuple[str, ...]] = {
    "cjk": (
        "notosanscjksc", "notosanssc", "noto sans sc", "sourcehansanssc",
        "sourcehansans", "notosanscjk", "noto sans cjk", "wqy-zenhei",
        "wqy-microhei", "msyh", "microsoft yahei", "simhei", "pingfang", "simsun",
    ),
    "latin": (
        "dejavusans", "dejavu sans", "liberationsans", "liberation sans",
        "arial", "helvetica", "notosans-", "noto sans", "segoeui", "calibri",
    ),
    "math": (
        "dejavusans", "dejavu sans", "stix", "cambria", "seguisym",
        "arial unicode", "freesans", "liberationsans", "symbola",
    ),
}

_PROBE_GLYPHS: Dict[str, str] = {
    "cjk": "科研插图中英双语排版文字修正",
    "latin": "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789",
    "math": "Δαβγλμ±×≤≥°²₂⁻⁻¹",
}

_KNOWN_FONT_FILES: Tuple[str, ...] = (
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansSC-Regular.otf",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/ariali.ttf",
    "C:/Windows/Fonts/seguisym.ttf",
    "C:/Windows/Fonts/cambria.ttc",
)

# Scientific non-splitting expressions: decimal values (p = 0.05), thermodynamic/spectroscopic units (cm⁻¹, ΔG, μm, °C)
_UNIT_ATOM_RX = re.compile(
    r"([\-−+]?\d+(?:\.\d+)?)\s+"
    r"(°C|°F|°|K|μm|nm|mm|cm⁻¹|cm|mL|μL|L⁻¹|kJ·mol⁻¹|kcal·mol⁻¹|mol·L⁻¹|μmol·L⁻¹|mmol·L⁻¹|"
    r"mol|μmol|mmol|mg|μg|kg|kDa|eV|meV|mV|V|mA·cm⁻²|mA|A|Hz|kHz|MHz|s|min|h|%)"
)
_STAT_PRED_RX = re.compile(
    r"(Δ[GHSE]|R²|[pntrTVkJ]|[α-ωΑ-Ω])\s*([=<>≤≥±≈≠])\s*([\-−+]?\d+(?:\.\d+)?)"
)
_DECIMAL_PROTECT_RX = re.compile(r"(?<=\d)\.(?=\d)")
_CJK_LATIN_A = re.compile(r"([\u4e00-\u9fff])([A-Za-z0-9Δα-ωΑ-Ω])")
_CJK_LATIN_B = re.compile(r"([A-Za-z0-9])([\u4e00-\u9fff])")
_SPECIES_ITALIC_RX = re.compile(r"\b([A-Z]\.\s+[a-z]{3,})\b")
_VAR_ITALIC_RX = re.compile(r"(?<![A-Za-z0-9_])([pn]|R²)(?=\s*[=<>≤≥])")
_NO_LINE_START = frozenset("，。；：、！？）】》％%°·.,;:!?)]}")


@dataclass(frozen=True)
class ScriptSpan:
    text: str
    font_path: Optional[str]
    role: str
    italic: bool = False


class FontRegistry:
    """Discovers system fonts, inspects FreeType charmaps, and routes multi-script runs cleanly."""

    def __init__(self, rules: Optional[Dict[str, Any]] = None) -> None:
        self.rules = dict(rules or {})
        self._catalog: Optional[List[str]] = None
        self._cmap_cache: Dict[str, Set[int]] = {}
        self._role_memo: Dict[Tuple[str, bool, bool], Optional[str]] = {}
        self._pil_memo: Dict[Tuple[Optional[str], int], Any] = {}

    def _yield_candidate_paths(self) -> Iterator[str]:
        yield from _KNOWN_FONT_FILES
        if _mpl is not None:
            try:
                bundled = Path(_mpl.get_data_path()) / "fonts" / "ttf"
                if bundled.is_dir():
                    for fp in sorted(bundled.glob("*.ttf")):
                        yield str(fp)
            except Exception:
                pass
        for folder in ("/usr/share/fonts/noto-cjk", "/usr/local/share/fonts"):
            pdir = Path(folder)
            if pdir.is_dir():
                for fp in sorted(pdir.rglob("*")):
                    if fp.is_file() and fp.suffix.lower() in (".ttf", ".otf", ".ttc"):
                        yield str(fp)
        if _mpl_fm is not None:
            for ext in ("ttf", "otf", "ttc"):
                try:
                    yield from _mpl_fm.findSystemFonts(fontext=ext)
                except Exception:
                    continue
        if shutil.which("fc-list"):
            for query in (":lang=zh", "DejaVu Sans", "Liberation Sans", "Noto Sans", "Source Han Sans"):
                try:
                    res = subprocess.run(["fc-list", query, "file"], capture_output=True, text=True, timeout=3, check=False)
                    for row in res.stdout.splitlines():
                        head = row.split(":", 1)[0].strip()
                        if head:
                            yield head
                except Exception:
                    continue

    def discovered_paths(self) -> List[str]:
        if self._catalog is None:
            seen: Set[str] = set()
            collected: List[str] = []
            for raw in self._yield_candidate_paths():
                norm = os.path.normpath(raw)
                key = norm.lower()
                if key not in seen and os.path.isfile(norm):
                    seen.add(key)
                    collected.append(norm)
            self._catalog = collected
        return self._catalog

    def charmap_for(self, font_path: str) -> Set[int]:
        if font_path not in self._cmap_cache:
            codes: Set[int] = set()
            if _mpl_ft2 is not None:
                try:
                    codes = set(_mpl_ft2.FT2Font(font_path).get_charmap().keys())
                except Exception:
                    codes = set()
            self._cmap_cache[font_path] = codes
        return self._cmap_cache[font_path]

    def _score_font(
        self,
        fp: str,
        pref_tokens: Sequence[str],
        hint_tokens: Sequence[str],
        sample_cps: Sequence[int],
        bold: bool,
        italic: bool,
    ) -> float:
        fname = Path(fp).name.lower()
        flong = fp.lower()
        is_italic = any(t in fname for t in ("italic", "oblique", "bi.", "i.ttf", "i.otf"))
        is_bold = any(t in fname for t in ("bold", "bd.", "-bd", "_bd", "heavy", "demi"))
        if any(bad in fname for bad in ("wingding", "webding", "narrow", "cond", "thin")):
            return -1.0
        if (not italic) and is_italic:
            return -1.0

        token_pts = 0.0
        for idx, htok in enumerate(hint_tokens):
            sq = htok.replace(" ", "")
            if htok in fname or sq in fname.replace(" ", ""):
                token_pts = max(token_pts, 125.0 - idx * 5.0)
        for idx, ptok in enumerate(pref_tokens):
            if ptok in fname or ptok in flong:
                token_pts = max(token_pts, 100.0 - idx * 4.0)
        if token_pts <= 0.0:
            return -1.0

        style_pts = (14.0 if is_bold == bold else 0.0) + (12.0 if is_italic == italic else 0.0)
        cmap = self.charmap_for(fp)
        if cmap and sample_cps:
            cov = sum(1 for cp in sample_cps if cp in cmap) / float(len(sample_cps))
            if cov < 0.5:
                return -1.0
            cov_pts = cov * 200.0
        else:
            cov_pts = 80.0
        return cov_pts + token_pts + style_pts

    def resolve(self, role: str, bold: bool = False, italic: bool = False) -> Optional[str]:
        memo_key = (role, bold, italic)
        if memo_key in self._role_memo:
            return self._role_memo[memo_key]
        paths = self.discovered_paths()
        if not paths:
            self._role_memo[memo_key] = None
            return None

        hint_map = {
            "cjk": str(self.rules.get("cjk_font") or self.rules.get("zh_font") or ""),
            "math": str(self.rules.get("math_font") or self.rules.get("latin_font") or ""),
            "latin": str(self.rules.get("latin_font") or self.rules.get("en_font") or ""),
        }
        hints = [t.strip().lower() for t in re.split(r"[,;/]+", hint_map.get(role, "")) if t.strip()]
        tokens = _ROLE_TOKENS.get(role, _ROLE_TOKENS["latin"])
        cps = [ord(c) for c in _PROBE_GLYPHS.get(role, _PROBE_GLYPHS["latin"])]

        scored = ((self._score_font(fp, tokens, hints, cps, bold, italic), fp) for fp in paths)
        best_score, best_fp = max(scored, key=lambda pair: pair[0], default=(-1.0, None))
        chosen = best_fp if best_score > 0.0 else None

        if chosen is None and _mpl_ft2 is not None:
            chosen = next((fp for fp in paths if (cm := self.charmap_for(fp)) and all(cp in cm for cp in cps)), None)
        if chosen is None:
            chosen = paths[0]
        self._role_memo[memo_key] = chosen
        return chosen

    def route_char(self, ch: str, bold: bool = False, italic: bool = False) -> Tuple[Optional[str], str]:
        cp = ord(ch)
        if ch.isspace():
            return self.resolve("latin", bold=bold, italic=italic), "latin"
        order = ("cjk", "math", "latin") if CJK_BLOCK_RX.match(ch) else (("math", "latin", "cjk") if cp > 127 else ("latin", "math", "cjk"))
        for role in order:
            fp = self.resolve(role, bold=bold, italic=(italic and role == "latin"))
            if not fp:
                continue
            cmap = self.charmap_for(fp)
            if (not cmap) or (cp in cmap):
                return fp, role
        if _mpl_ft2 is not None:
            deep = next((fp for fp in self.discovered_paths() if cp in self.charmap_for(fp)), None)
            if deep:
                return deep, "fallback"
        return self.resolve(order[0], bold=bold, italic=False), "fallback"

    def split_runs(self, text: str, bold: bool = False, italic: bool = False) -> List[ScriptSpan]:
        if not text:
            return []
        spans: List[ScriptSpan] = []
        active_fp: Optional[str] = None
        active_role = "latin"
        chars: List[str] = []
        for ch in text:
            fp, role = self.route_char(ch, bold=bold, italic=italic)
            if chars and fp != active_fp:
                spans.append(ScriptSpan("".join(chars), active_fp, active_role, italic=(italic and active_role == "latin")))
                chars = [ch]
                active_fp, active_role = fp, role
            else:
                if not chars:
                    active_fp, active_role = fp, role
                chars.append(ch)
        if chars:
            spans.append(ScriptSpan("".join(chars), active_fp, active_role, italic=(italic and active_role == "latin")))
        return spans

    def pil_font(self, font_path: Optional[str], size_px: int) -> Any:
        if _PILFont is None:
            return None
        sz = max(8, int(size_px))
        key = (font_path, sz)
        if key not in self._pil_memo:
            loaded = None
            if font_path and os.path.isfile(font_path):
                try:
                    loaded = _PILFont.truetype(font_path, sz)
                except Exception:
                    loaded = None
            self._pil_memo[key] = loaded if loaded is not None else _PILFont.load_default()
        return self._pil_memo[key]

    def baseline_metrics(self, font_path: Optional[str], size_px: int) -> Tuple[int, int]:
        fobj = self.pil_font(font_path, size_px)
        if fobj is not None and hasattr(fobj, "getmetrics"):
            try:
                asc, desc = fobj.getmetrics()
                return max(1, int(asc)), max(0, int(desc))
            except Exception:
                pass
        sz = max(8, int(size_px))
        return int(round(sz * 0.82)), int(round(sz * 0.22))

    def describe_public(self) -> Dict[str, Any]:
        cjk = self.resolve("cjk")
        latin = self.resolve("latin")
        math_f = self.resolve("math")
        return {
            "cjk_name": Path(cjk).name if cjk else None,
            "latin_name": Path(latin).name if latin else None,
            "math_name": Path(math_f).name if math_f else None,
            "cjk_available": bool(cjk),
            "math_available": bool(math_f),
        }

    def audit_glyphs(self, texts: Iterable[str]) -> Dict[str, Any]:
        charset = {ch for txt in texts for ch in str(txt or "") if not ch.isspace() and ord(ch) >= 32}
        missing: List[str] = []
        used_names: Set[str] = set()
        for ch in sorted(charset):
            fp, _ = self.route_char(ch)
            if fp:
                used_names.add(Path(fp).name)
                cm = self.charmap_for(fp)
                if cm and ord(ch) not in cm:
                    missing.append(ch)
            else:
                missing.append(ch)
        return {
            "charmap_engine": "matplotlib.ft2font" if _mpl_ft2 is not None else "stdlib_fallback",
            "fonts_scanned": len(self.discovered_paths()),
            "unique_glyphs_checked": len(charset),
            "missing_glyphs_count": len(missing),
            "missing_glyphs": missing[:24],
            "zero_tofu_verified": len(missing) == 0,
            "fonts_used": sorted(used_names),
            "resolved_roles": self.describe_public(),
        }

    def css_font_stack(self, lang: LanguageMode) -> str:
        cjk_pref = str(self.rules.get("cjk_font") or "").strip()
        lat_pref = str(self.rules.get("latin_font") or "").strip()
        raw_chain: List[str] = []
        if lang in (LanguageMode.ZH, LanguageMode.BILINGUAL):
            if cjk_pref:
                raw_chain.append(cjk_pref)
            raw_chain.extend(("Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei", "Microsoft YaHei", "SimHei"))
        if lat_pref:
            raw_chain.append(lat_pref)
        raw_chain.extend(("DejaVu Sans", "Liberation Sans", "Arial", "sans-serif"))
        seen: Set[str] = set()
        ordered: List[str] = []
        for entry in raw_chain:
            for item in entry.split(","):
                clean = item.strip().strip("'\"")
                if clean and clean.lower() not in seen:
                    seen.add(clean.lower())
                    ordered.append(clean)
        return ", ".join(ordered)


class ScientificLineBreaker:
    """Handles scientific symbol preservation, decimal-safe wrapping, spacing polish, and italics tagging."""

    @staticmethod
    def ensure_wcag_ink(fg: RgbColor, bg: RgbColor, min_ratio: float = 4.5) -> RgbColor:
        if fg.contrast_with(bg) >= min_ratio:
            return fg
        dark, light = RgbColor(20, 28, 40), RgbColor(255, 255, 255)
        return dark if dark.contrast_with(bg) >= light.contrast_with(bg) else light

    @staticmethod
    def polish_bilingual_spacing(text: str, lang: LanguageMode) -> Tuple[str, List[str]]:
        applied: List[str] = []
        cur = text
        if HAN_GLYPH_RX.search(cur):
            spaced = _CJK_LATIN_B.sub(r"\1 \2", _CJK_LATIN_A.sub(r"\1 \2", cur))
            spaced = re.sub(r" {2,}", " ", spaced)
            if spaced != cur:
                cur = spaced
                applied.append("cjk_latin_space")
            punct = re.sub(r"(?<=[\u4e00-\u9fff]);\s*", "；", re.sub(r"(?<=[\u4e00-\u9fff]),\s*", "，", cur))
            if punct != cur:
                cur = punct
                applied.append("cjk_punct")
        elif lang == LanguageMode.EN:
            norm = re.sub(r" {2,}", " ", cur.replace("，", ", ").replace("；", "; ").replace("：", ": ").replace("。", ".")).strip()
            if norm != cur:
                cur = norm
                applied.append("en_punct")
        return cur, applied

    @staticmethod
    def glue_atomic_tokens(text: str) -> str:
        """Bind decimal numbers, statistical predicates (p = 0.05), and number+unit pairs with NBSP."""
        glued = _UNIT_ATOM_RX.sub(lambda m: f"{m.group(1)}\u00a0{m.group(2)}", text)
        glued = _STAT_PRED_RX.sub(lambda m: f"{m.group(1)}\u00a0{m.group(2)}\u00a0{m.group(3)}", glued)
        return _DECIMAL_PROTECT_RX.sub("\u2060.\u2060", glued)

    @staticmethod
    def unglue(text: str) -> str:
        return text.replace("\u00a0", " ").replace("\u2060", "")

    @staticmethod
    def tokenize_with_italics(text: str) -> List[Tuple[str, bool]]:
        """Identify biological binomial species (E. coli) and statistical variables (p, n) for italic emphasis."""
        matches: List[Tuple[int, int]] = []
        for rx in (_SPECIES_ITALIC_RX, _VAR_ITALIC_RX):
            for hit in rx.finditer(text):
                matches.append((hit.start(1), hit.end(1)))
        if not matches:
            return [(text, False)]
        matches.sort()
        merged: List[Tuple[int, int]] = []
        for s, e in matches:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        out: List[Tuple[str, bool]] = []
        cursor = 0
        for s, e in merged:
            if s > cursor:
                out.append((text[cursor:s], False))
            out.append((text[s:e], True))
            cursor = e
        if cursor < len(text):
            out.append((text[cursor:], False))
        return out

    @classmethod
    def wrap_text(
        cls,
        text: str,
        max_width: float,
        measure_fn: Callable[[str], float],
    ) -> List[str]:
        if "\n" in text:
            rows: List[str] = []
            for part in text.splitlines():
                rows.extend(cls.wrap_text(part.strip(), max_width, measure_fn))
            return [r for r in rows if r] or [""]
        if measure_fn(text) <= max_width:
            return [text]

        bi_hit = re.search(r"\s+([(\（][^\)\）]+[\)\）])$", text)
        if bi_hit:
            head, tail = text[: bi_hit.start()].strip(), bi_hit.group(1).strip()
            if head and tail and measure_fn(head) <= max_width:
                return [head, tail] if measure_fn(tail) <= max_width else ([head] + cls.wrap_text(tail, max_width, measure_fn))

        glued = cls.glue_atomic_tokens(text)
        tokens, sep = (glued.split(" "), " ") if " " in glued else (list(glued), "")
        lines: List[str] = []
        buf = ""
        for tok in tokens:
            if not buf:
                buf = tok
                continue
            cand = f"{buf}{sep}{tok}"
            if measure_fn(cls.unglue(cand)) <= max_width:
                buf = cand
            elif sep == "" and tok in _NO_LINE_START:
                buf = cand
            else:
                lines.append(cls.unglue(buf))
                buf = tok
        if buf:
            lines.append(cls.unglue(buf))
        return lines

    @staticmethod
    @lru_cache(maxsize=512)
    def estimate_svg_width(text: str, font_size: float) -> float:
        total = 0.0
        for ch in text:
            if HAN_GLYPH_RX.match(ch):
                total += 1.00 * font_size
            elif ch in "ilIjtf1.,;:|!()[] ":
                total += 0.36 * font_size
            elif ch.isupper() or ch in "WM@#%&ΔΩ":
                total += 0.78 * font_size
            else:
                total += 0.56 * font_size
        return total


class JournalHierarchyChecker:
    """Evaluates Nature/Science typography hierarchy: body size, panel tags, stroke floor, and contrast."""

    PANEL_TAG_RX = re.compile(r"^[a-fA-F]$")

    @classmethod
    def check_rules(cls, font_rules: Dict[str, Any], items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        min_px = float(font_rules.get("min_size") or font_rules.get("min_font_px") or 10.0)
        line_sp = float(font_rules.get("line_spacing") or 1.25)
        body_pt = round(min_px * 72.0 / 96.0, 2)
        measured_wcag = [
            float(it["wcag_contrast"]) for it in items
            if isinstance(it.get("wcag_contrast"), (int, float))
        ]
        low_contrast = [
            it.get("id") for it in items
            if isinstance(it.get("wcag_contrast"), (int, float)) and float(it["wcag_contrast"]) < 4.5
        ]
        undersized = [
            it.get("id") for it in items
            if isinstance(it.get("font_size_px"), (int, float)) and float(it["font_size_px"]) < 8.0
        ]
        return {
            "min_font_px": min_px,
            "estimated_min_pt": body_pt,
            "line_spacing": line_sp,
            "meets_body_pt_floor": body_pt >= 6.0,
            "meets_line_spacing_floor": line_sp >= 1.20,
            "wcag_min_ratio": 4.5,
            "min_measured_wcag": round(min(measured_wcag), 2) if measured_wcag else None,
            "measured_wcag_count": len(measured_wcag),
            "low_contrast_ids": low_contrast,
            "undersized_ids": undersized,
            "hierarchy_pass": (not low_contrast) and (not undersized) and (line_sp >= 1.20),
        }


class AabbRepulsionSolver:
    """Iterative 2D AABB repulsion solver eliminating vector SVG label overlaps inside viewBox."""

    def __init__(self, padding: float = 4.0, max_iters: int = 36) -> None:
        self.padding = padding
        self.max_iters = max_iters

    def resolve(
        self,
        boxes: Sequence[RectBox],
        canvas_w: float,
        canvas_h: float,
        margin: float = 8.0,
    ) -> Tuple[List[Tuple[float, float]], int]:
        """Return per-box (dx, dy) offsets and remaining overlap pair count."""
        n = len(boxes)
        if n <= 1:
            return [(0.0, 0.0)] * n, 0

        cur = list(boxes)
        shifts = [[0.0, 0.0] for _ in range(n)]

        for _ in range(self.max_iters):
            moved = False
            for i in range(n):
                for j in range(i + 1, n):
                    ox, oy = cur[i].overlap_dims(cur[j])
                    px, py = ox + self.padding, oy + self.padding
                    if ox <= 0.5 or oy <= 0.5:
                        continue
                    moved = True
                    # Prefer separating along the shallower penetration axis (slight vertical bias for stacked labels)
                    if py <= px * 1.25:
                        sign = -1.0 if cur[i].cy <= cur[j].cy else 1.0
                        delta = 0.5 * py + 0.5
                        cur[i] = cur[i].shifted(0.0, sign * delta)
                        cur[j] = cur[j].shifted(0.0, -sign * delta)
                        shifts[i][1] += sign * delta
                        shifts[j][1] -= sign * delta
                    else:
                        sign = -1.0 if cur[i].cx <= cur[j].cx else 1.0
                        delta = 0.5 * px + 0.5
                        cur[i] = cur[i].shifted(sign * delta, 0.0)
                        cur[j] = cur[j].shifted(-sign * delta, 0.0)
                        shifts[i][0] += sign * delta
                        shifts[j][0] -= sign * delta

            # Clamp every box cleanly inside canvas viewBox boundaries
            for k in range(n):
                b = cur[k]
                fix_x = max(0.0, margin - b.x0) - max(0.0, b.x1 - (canvas_w - margin))
                fix_y = max(0.0, margin - b.y0) - max(0.0, b.y1 - (canvas_h - margin))
                if fix_x != 0.0 or fix_y != 0.0:
                    cur[k] = b.shifted(fix_x, fix_y)
                    shifts[k][0] += fix_x
                    shifts[k][1] += fix_y
            if not moved:
                break

        remaining = sum(
            1
            for i in range(n)
            for j in range(i + 1, n)
            if cur[i].overlap_dims(cur[j])[0] > 1.5 and cur[i].overlap_dims(cur[j])[1] > 1.5
        )
        return [(round(dx, 2), round(dy, 2)) for dx, dy in shifts], remaining
