"""Surgical vector SVG editor with strategy-dispatched renderer, 2D AABB repulsion, and table sheets."""
from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

try:
    from PIL import Image, ImageDraw  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore

try:
    import cairosvg as _cairosvg  # type: ignore
except ImportError:  # pragma: no cover
    _cairosvg = None  # type: ignore

try:
    import fitz as _fitz  # type: ignore
except ImportError:  # pragma: no cover
    _fitz = None  # type: ignore

from .figure_pipeline import RasterTypesetEngine, flatten_rgb_white
from .schema_models import (
    CaseContext,
    EditVerb,
    HAN_GLYPH_RX,
    LanguageMode,
    RectBox,
    RevisionRecord,
    RgbColor,
    compute_sha256,
    write_utf8_text,
)
from .typeface_metrics import AabbRepulsionSolver, FontRegistry, ScientificLineBreaker

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
_TRANS_RX = re.compile(r"translate\(\s*(-?\d+(?:\.\d+)?)(?:[\s,]+(-?\d+(?:\.\d+)?))?\s*\)")
_SKIP_TAGS = frozenset({"defs", "style", "metadata", "title", "desc"})


def _flt(raw: Optional[str], default: float = 0.0) -> float:
    if raw is None:
        return default
    hit = re.search(r"-?\d+(?:\.\d+)?", str(raw))
    return float(hit.group(0)) if hit else default


def _svg_canvas(root: ET.Element) -> Tuple[float, float]:
    vb = root.attrib.get("viewBox")
    if vb:
        nums = [float(p) for p in re.split(r"[\s,]+", vb.strip()) if p]
        if len(nums) == 4:
            return nums[2], nums[3]
    return _flt(root.attrib.get("width"), 1200.0), _flt(root.attrib.get("height"), 720.0)


def _iter_transformed(node: ET.Element, ox: float = 0.0, oy: float = 0.0) -> Iterator[Tuple[ET.Element, str, float, float]]:
    tag = node.tag.split("}")[-1]
    if tag in _SKIP_TAGS:
        return
    tr = _TRANS_RX.search(node.attrib.get("transform") or "")
    nx = ox + (float(tr.group(1)) if tr else 0.0)
    ny = oy + (float(tr.group(2)) if (tr and tr.group(2) is not None) else 0.0)
    yield node, tag, nx, ny
    if tag != "text":
        for child in node:
            yield from _iter_transformed(child, nx, ny)


def _extract_text_lines(node: ET.Element) -> List[str]:
    tspans = [c for c in node if c.tag.split("}")[-1] == "tspan"]
    if not tspans:
        return [ln.strip() for ln in "".join(node.itertext()).splitlines() if ln.strip()]
    grouped: List[str] = []
    for ts in tspans:
        chunk = "".join(ts.itertext())
        new_row = (not grouped) or (ts.attrib.get("x") is not None and ts.attrib.get("dy") not in (None, "0", "0em"))
        if new_row:
            grouped.append(chunk)
        else:
            grouped[-1] += chunk
    return [ln.strip() for ln in grouped if ln.strip()]


def _estimate_text_box(node: ET.Element, ox: float, oy: float) -> Optional[RectBox]:
    lines = _extract_text_lines(node)
    if not lines:
        return None
    x, y = _flt(node.attrib.get("x")) + ox, _flt(node.attrib.get("y")) + oy
    fs = max(8.0, _flt(node.attrib.get("font-size"), 14.0))
    anc = str(node.attrib.get("text-anchor") or "start").lower()
    w_est = max(ScientificLineBreaker.estimate_svg_width(ln, fs) for ln in lines)
    h_est = fs * (1.28 + 1.25 * max(0, len(lines) - 1))
    x0 = x - 0.5 * w_est if anc == "middle" else (x - w_est if anc == "end" else x)
    y0 = y - fs * 0.90
    return RectBox(x0, y0, x0 + w_est, y0 + h_est)


class SvgElementPainter:
    """Strategy-dispatched Pillow vector painter supporting standard SVG primitives and text."""

    def __init__(self, raster: RasterTypesetEngine) -> None:
        self.raster = raster
        self._handlers: Dict[str, Callable[[ET.Element, Any, float, float, int], None]] = {
            "rect": self._paint_rect,
            "circle": self._paint_oval,
            "ellipse": self._paint_oval,
            "line": self._paint_line,
            "polygon": self._paint_poly,
            "polyline": self._paint_poly,
            "path": self._paint_path,
            "text": self._paint_text,
        }

    @staticmethod
    def _style_tuple(el: ET.Element, ss: int) -> Tuple[Optional[Tuple[int, int, int]], Optional[Tuple[int, int, int]], int]:
        f_raw, s_raw = el.attrib.get("fill"), el.attrib.get("stroke")
        fill_c = None if (not f_raw or f_raw == "none") else tuple(RgbColor.parse(f_raw, (245, 248, 252)))
        stroke_c = None if (not s_raw or s_raw == "none") else tuple(RgbColor.parse(s_raw, (30, 50, 80)))
        sw = max(1, int(round(_flt(el.attrib.get("stroke-width"), 1.5) * ss)))
        return fill_c, stroke_c, sw

    def _paint_rect(self, el: ET.Element, draw: Any, ox: float, oy: float, ss: int) -> None:
        x, y = (_flt(el.attrib.get("x")) + ox) * ss, (_flt(el.attrib.get("y")) + oy) * ss
        rw, rh = _flt(el.attrib.get("width")) * ss, _flt(el.attrib.get("height")) * ss
        if rw <= 0 or rh <= 0:
            return
        fill_c, stroke_c, sw = self._style_tuple(el, ss)
        rx = _flt(el.attrib.get("rx")) * ss
        if rx > 0 and hasattr(draw, "rounded_rectangle"):
            draw.rounded_rectangle([x, y, x + rw, y + rh], radius=rx, fill=fill_c, outline=stroke_c, width=sw)
        else:
            draw.rectangle([x, y, x + rw, y + rh], fill=fill_c, outline=stroke_c, width=sw)

    def _paint_oval(self, el: ET.Element, draw: Any, ox: float, oy: float, ss: int) -> None:
        tag = el.tag.split("}")[-1]
        cx, cy = (_flt(el.attrib.get("cx")) + ox) * ss, (_flt(el.attrib.get("cy")) + oy) * ss
        rx = _flt(el.attrib.get("r" if tag == "circle" else "rx")) * ss
        ry = _flt(el.attrib.get("r" if tag == "circle" else "ry")) * ss
        if rx > 0 and ry > 0:
            fill_c, stroke_c, sw = self._style_tuple(el, ss)
            draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=fill_c, outline=stroke_c, width=sw)

    def _paint_line(self, el: ET.Element, draw: Any, ox: float, oy: float, ss: int) -> None:
        x1, y1 = (_flt(el.attrib.get("x1")) + ox) * ss, (_flt(el.attrib.get("y1")) + oy) * ss
        x2, y2 = (_flt(el.attrib.get("x2")) + ox) * ss, (_flt(el.attrib.get("y2")) + oy) * ss
        _, stroke_c, sw = self._style_tuple(el, ss)
        col = stroke_c or (40, 50, 65)
        draw.line([(x1, y1), (x2, y2)], fill=col, width=sw)
        if "marker-end" in el.attrib:
            dx, dy = x2 - x1, y2 - y1
            d = max(1e-6, math.hypot(dx, dy))
            ux, uy, hl = dx / d, dy / d, 10.0 * ss
            bx, by = x2 - ux * hl, y2 - uy * hl
            draw.polygon([(x2, y2), (bx - uy * hl * 0.45, by + ux * hl * 0.45), (bx + uy * hl * 0.45, by - ux * hl * 0.45)], fill=col)

    def _paint_poly(self, el: ET.Element, draw: Any, ox: float, oy: float, ss: int) -> None:
        nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", el.attrib.get("points") or "")]
        pts = [((nums[i] + ox) * ss, (nums[i + 1] + oy) * ss) for i in range(0, len(nums) - 1, 2)]
        if len(pts) < 2:
            return
        fill_c, stroke_c, sw = self._style_tuple(el, ss)
        if el.tag.split("}")[-1] == "polygon" and len(pts) >= 3:
            draw.polygon(pts, fill=fill_c, outline=stroke_c)
        else:
            draw.line(pts, fill=stroke_c or (40, 50, 65), width=sw)

    def _paint_path(self, el: ET.Element, draw: Any, ox: float, oy: float, ss: int) -> None:
        toks = iter(re.findall(r"[MLHVZmlhvz]|-?\d+(?:\.\d+)?", el.attrib.get("d") or ""))
        pts: List[Tuple[float, float]] = []
        cx, cy, cmd = 0.0, 0.0, ""
        for tok in toks:
            if tok.isalpha():
                cmd = tok
                continue
            val = float(tok)
            if cmd in ("M", "L"):
                cx, cy = val, float(next(toks, "0"))
            elif cmd in ("m", "l"):
                cx, cy = cx + val, cy + float(next(toks, "0"))
            elif cmd == "H":
                cx = val
            elif cmd == "V":
                cy = val
            else:
                continue
            pts.append(((cx + ox) * ss, (cy + oy) * ss))
        if len(pts) >= 2:
            _, stroke_c, sw = self._style_tuple(el, ss)
            draw.line(pts, fill=stroke_c or (40, 50, 65), width=sw)

    def _paint_text(self, el: ET.Element, draw: Any, ox: float, oy: float, ss: int) -> None:
        x, y = int(round((_flt(el.attrib.get("x")) + ox) * ss)), int(round((_flt(el.attrib.get("y")) + oy) * ss))
        fs = max(10, int(round(_flt(el.attrib.get("font-size"), 16.0)))) * ss
        bold = str(el.attrib.get("font-weight") or "").lower() in ("bold", "600", "700")
        anc = str(el.attrib.get("text-anchor") or "start").lower()
        ink = RgbColor.parse(el.attrib.get("fill"), (20, 28, 40))
        cur_y = y - int(round(fs * 0.85))
        step_y = int(round(fs * 1.25))
        for ln in _extract_text_lines(el):
            lw, _ = self.raster.measure_line(draw, ln, fs, bold=bold)
            tx = x - lw // 2 if anc == "middle" else (x - lw if anc == "end" else x)
            self.raster.draw_line(draw, (tx, cur_y), ln, fs, bold, ink)
            cur_y += step_y

    def paint_tree(self, root: ET.Element, draw: Any, ss: int) -> None:
        for node, tag, ox, oy in _iter_transformed(root):
            fn = self._handlers.get(tag)
            if fn is not None:
                fn(node, draw, ox, oy, ss)


@dataclass(frozen=True)
class _ColumnDef:
    suffix: str
    x_pos: int
    max_px: float
    color: str
    weight: str
    max_lines: int


class SvgTableSheetBuilder:
    """Declarative width-adaptive zero-overlap editable <text> SVG audit sheet builder."""

    COLUMNS: Tuple[_ColumnDef, ...] = (
        _ColumnDef("id", 36, 68.0, "#1B4F72", "bold", 1),
        _ColumnDef("obj", 118, 174.0, "#2C3E50", "normal", 2),
        _ColumnDef("after", 308, 452.0, "#111827", "bold", 2),
        _ColumnDef("before", 780, 342.0, "#5A6B7C", "normal", 2),
        _ColumnDef("act", 1140, 108.0, "#0F6E52", "bold", 1),
    )

    @staticmethod
    def _fit_cell(text: str, col: _ColumnDef, fs: float) -> List[str]:
        clean = str(text or "").strip() or "-"
        if ScientificLineBreaker.estimate_svg_width(clean, fs) <= col.max_px:
            return [clean]
        out: List[str] = []
        buf, bw = "", 0.0
        for ch in clean:
            cw = ScientificLineBreaker.estimate_svg_width(ch, fs)
            if buf and bw + cw > col.max_px:
                out.append(buf.rstrip())
                if len(out) >= col.max_lines:
                    break
                buf, bw = ch.lstrip(), ScientificLineBreaker.estimate_svg_width(ch.lstrip(), fs)
            else:
                buf += ch
                bw += cw
        else:
            if buf.strip():
                out.append(buf.strip())
        out = out[: col.max_lines] or ["-"]
        if sum(len(s) for s in out) < len(clean.replace(" ", "")):
            last = out[-1]
            while last and ScientificLineBreaker.estimate_svg_width(last + "...", fs) > col.max_px:
                last = last[:-1]
            out[-1] = (last.rstrip() + "...") if last else "..."
        return out

    def build(self, case_id: str, lang: LanguageMode, font_stack: str, items: Sequence[Dict[str, Any]]) -> ET.Element:
        rows = list(items) or [{"id": "L01", "object": "status", "before": "", "after": f"{case_id} ({lang.value})", "action": "kept"}]
        width, fs, y_cur = 1280, 13.0, 104
        prepared: List[Tuple[int, int, List[Tuple[_ColumnDef, List[str]]]]] = []

        for idx, row in enumerate(rows):
            af = str(row.get("after") or "").replace("\n", " / ")
            bf = str(row.get("before") or "").replace("\n", " / ")
            vals = (
                str(row.get("id") or f"L{idx + 1:02d}"),
                str(row.get("object") or f"item_{idx + 1:02d}"),
                af if af else f"[DELETED] {bf}",
                bf or "-",
                str(row.get("action") or "verified"),
            )
            cells = [(col, self._fit_cell(v, col, fs)) for col, v in zip(self.COLUMNS, vals)]
            rh = 46 if max(len(lns) for _, lns in cells) == 1 else 64
            prepared.append((y_cur, rh, cells))
            y_cur += rh + 8

        height = max(280, y_cur + 44)
        svg = ET.Element(f"{{{SVG_NS}}}svg", {"width": str(width), "height": str(height), "viewBox": f"0 0 {width} {height}", "version": "1.1"})
        ET.SubElement(svg, f"{{{SVG_NS}}}rect", {"x": "0", "y": "0", "width": str(width), "height": str(height), "fill": "#FFFFFF"})
        ET.SubElement(svg, f"{{{SVG_NS}}}rect", {"x": "24", "y": "18", "width": str(width - 48), "height": "66", "rx": "8", "fill": "#F2F6FA", "stroke": "#1B4F72", "stroke-width": "1.5"})
        ET.SubElement(svg, f"{{{SVG_NS}}}text", {"id": "sheet_title", "x": "44", "y": "50", "font-family": font_stack, "font-size": "20", "font-weight": "bold", "fill": "#141C28"}).text = f"Editable Label Audit Sheet | {case_id} ({lang.value})"
        ET.SubElement(svg, f"{{{SVG_NS}}}text", {"id": "sheet_sub", "x": "44", "y": "73", "font-family": font_stack, "font-size": "12", "fill": "#3B4A5A"}).text = f"Font stack: {font_stack[:96]}"

        for ridx, (ry, rh, cells) in enumerate(prepared, start=1):
            ET.SubElement(svg, f"{{{SVG_NS}}}rect", {"x": "24", "y": str(ry), "width": str(width - 48), "height": str(rh), "rx": "4", "fill": "#F8FAFC" if ridx % 2 else "#FFFFFF", "stroke": "#D5DEE8", "stroke-width": "1"})
            for col, lns in cells:
                el = ET.SubElement(svg, f"{{{SVG_NS}}}text", {"id": f"r{ridx:02d}_{col.suffix}", "x": str(col.x_pos), "y": str(ry + (27 if len(lns) == 1 else 24)), "font-family": font_stack, "font-size": str(int(fs)), "font-weight": col.weight, "fill": col.color})
                if len(lns) == 1:
                    el.text = lns[0]
                else:
                    for li, line in enumerate(lns):
                        ts = ET.SubElement(el, f"{{{SVG_NS}}}tspan", {"x": str(col.x_pos), "dy": "0" if li == 0 else "17"})
                        ts.text = line
        return svg


class VectorSvgTypesetter:
    """Surgical vector SVG editor with 2D AABB repulsion, italic spans, and 4-tier raster export."""

    def __init__(self, fonts: FontRegistry) -> None:
        self.fonts = fonts
        self.painter = SvgElementPainter(RasterTypesetEngine(fonts))
        self.repulsor = AabbRepulsionSolver(padding=8.0, max_iters=48)
        self.sheet_builder = SvgTableSheetBuilder()

    @classmethod
    def inspect_svg_geometry(cls, svg_path: Path) -> Dict[str, Any]:
        if not svg_path.is_file():
            return {"exists": False, "xml_valid": False, "text_count": 0, "has_raster_image": False, "overlap_pairs": 0, "clipped_texts": 0, "editable_svg_pass": False}
        try:
            root = ET.fromstring(svg_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            return {"exists": True, "xml_valid": False, "error": str(exc), "text_count": 0, "has_raster_image": False, "overlap_pairs": 0, "clipped_texts": 0, "editable_svg_pass": False}

        cw, ch = _svg_canvas(root)
        has_img, clipped, thin = False, 0, 0
        boxes: List[RectBox] = []
        for node, tag, ox, oy in _iter_transformed(root):
            sw_raw = node.attrib.get("stroke-width")
            if sw_raw is not None and _flt(sw_raw, 1.0) < 0.5:
                thin += 1
            if tag == "image":
                has_img = True
            elif tag == "text":
                box = _estimate_text_box(node, ox, oy)
                if box is not None:
                    if box.x0 < -4.0 or box.y0 < -4.0 or box.x1 > cw + 6.0 or box.y1 > ch + 6.0:
                        clipped += 1
                    boxes.append(box)

        overlaps = sum(
            1 for i in range(len(boxes)) for j in range(i + 1, len(boxes))
            if boxes[i].overlap_dims(boxes[j])[0] > 2.0 and boxes[i].overlap_dims(boxes[j])[1] > 2.0
        )
        return {
            "exists": True, "xml_valid": True, "canvas": [round(cw, 1), round(ch, 1)],
            "text_count": len(boxes), "has_raster_image": has_img, "overlap_pairs": overlaps,
            "clipped_texts": clipped, "thin_stroke_warnings": thin,
            "editable_svg_pass": len(boxes) > 0 and (not has_img) and overlaps == 0 and clipped == 0,
        }

    def _apply_repulsion(self, root: ET.Element) -> Tuple[int, int]:
        cw, ch = _svg_canvas(root)
        paired = [(node, box) for node, tag, ox, oy in _iter_transformed(root) if tag == "text" and (box := _estimate_text_box(node, ox, oy)) is not None]
        nodes = [p[0] for p in paired]
        boxes = [p[1] for p in paired]
        offsets, rem = self.repulsor.resolve(boxes, cw, ch, margin=8.0)
        moved = 0
        for el, (dx, dy) in zip(nodes, offsets):
            if abs(dx) < 0.05 and abs(dy) < 0.05:
                continue
            moved += 1
            nx, ny = round(_flt(el.attrib.get("x")) + dx, 1), round(_flt(el.attrib.get("y")) + dy, 1)
            el.set("x", str(nx))
            el.set("y", str(ny))
            for ch_el in el:
                if ch_el.tag.split("}")[-1] == "tspan" and "x" in ch_el.attrib:
                    ch_el.set("x", str(nx))
        return moved, rem

    @staticmethod
    def _populate_text(el: ET.Element, text: str, italicize: bool) -> bool:
        for ch_el in list(el):
            el.remove(ch_el)
        lines = text.splitlines() if "\n" in text else [text]
        if len(lines) == 1 and not italicize:
            el.text = lines[0]
            return False
        el.text = None
        x_val = el.attrib.get("x", "0")
        did_it = False
        for li, line in enumerate(lines):
            segs = ScientificLineBreaker.tokenize_with_italics(line) if italicize else [(line, False)]
            for si, (seg_txt, is_it) in enumerate(segs):
                attrs: Dict[str, str] = {}
                if si == 0:
                    attrs["x"], attrs["dy"] = x_val, ("0" if li == 0 else "1.25em")
                if is_it:
                    attrs["font-style"] = "italic"
                    did_it = True
                ET.SubElement(el, f"{{{SVG_NS}}}tspan", attrs).text = seg_txt
        return did_it

    def edit_svg(
        self,
        src_svg: Path,
        out_svg: Path,
        out_png: Optional[Path],
        ctx: CaseContext,
        plan_ops: Optional[Sequence[Dict[str, Any]]] = None,
        resolve_overlaps: bool = True,
    ) -> Dict[str, Any]:
        root = ET.fromstring(src_svg.read_text(encoding="utf-8-sig", errors="replace"))
        font_stack = self.fonts.css_font_stack(ctx.language)

        replace_map: Dict[str, Tuple[str, EditVerb]] = {}
        del_ids, del_txts = set(), set()
        for op in plan_ops or []:
            if not isinstance(op, dict):
                continue
            vb = EditVerb.normalize(op.get("action") or "replace")
            if vb == EditVerb.DELETED:
                if op.get("id"):
                    del_ids.add(str(op["id"]))
                if op.get("before"):
                    del_txts.add(str(op["before"]).strip())
            else:
                bf, af = str(op.get("before") or "").strip(), str(op.get("text") or op.get("after") or "").strip()
                if bf and af:
                    replace_map[bf] = (af, vb)

        terms_sorted = ctx.glossary.sorted_longest_first()
        parents = {c: p for p in root.iter() for c in p}
        drop_list: List[Tuple[ET.Element, ET.Element]] = []
        records: List[Dict[str, Any]] = []

        for idx, el in enumerate((e for e in list(root.iter()) if e.tag.split("}")[-1] == "text"), start=1):
            eid = el.attrib.get("id") or f"T{idx:02d}"
            orig = "".join(el.itertext()).strip()
            if not orig:
                continue
            if eid in del_ids or orig in del_txts:
                if parents.get(el) is not None:
                    drop_list.append((parents[el], el))
                records.append(RevisionRecord(id=eid, object_name=eid, before=orig, after="", action=EditVerb.DELETED, rule="threshold_delete").to_json_dict())
                continue

            cur, vb, rule = orig, EditVerb.KEPT, "preserve"
            if cur in replace_map:
                cur, vb, rule = replace_map[cur][0], replace_map[cur][1], "explicit_plan_edit"
            else:
                for bf, (af, op_v) in replace_map.items():
                    if bf in cur:
                        cur, vb, rule = cur.replace(bf, af), op_v, "substring_plan_edit"
                if ctx.language in (LanguageMode.ZH, LanguageMode.BILINGUAL):
                    for term in terms_sorted:
                        if term.source in cur:
                            cur = f"{term.target}\n({term.source})" if (ctx.language == LanguageMode.BILINGUAL and cur == term.source) else cur.replace(term.source, term.target)
                            vb, rule = EditVerb.TRANSLATED, "term_verbatim"

            polished, prules = ScientificLineBreaker.polish_bilingual_spacing(cur, ctx.language)
            if polished != cur:
                cur = polished
                if vb == EditVerb.KEPT:
                    vb, rule = EditVerb.CORRECTED, ",".join(prules)

            el.set("font-family", font_stack)
            wants_it = len(ScientificLineBreaker.tokenize_with_italics(cur)) > 1
            did_it = self._populate_text(el, cur, italicize=wants_it) if (cur != orig or wants_it) else False
            records.append(RevisionRecord(
                id=eid, object_name=eid, before=orig, after=cur, action=vb,
                status="needs_review" if cur.endswith(("...", "…")) else "verified",
                rule=rule, italics_applied=did_it,
            ).to_json_dict())

        for par, node in drop_list:
            par.remove(node)

        repelled, rem_ov = self._apply_repulsion(root) if resolve_overlaps else (0, 0)
        xml_out = ET.tostring(root, encoding="unicode")
        if not xml_out.startswith("<?xml"):
            xml_out = '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_out
        write_utf8_text(out_svg, xml_out)

        png_rep = self.rasterize_svg_root(root, out_png) if out_png is not None else {"ok": True, "skipped": True}
        return {
            "ok": True, "mode": "surgical_svg_typeset", "svg_file": out_svg.name,
            "png_file": out_png.name if out_png else None, "repelled_labels": repelled,
            "remaining_overlaps": rem_ov, "items": records, "png_report": png_rep,
            "glyph_audit": self.fonts.audit_glyphs(r["after"] for r in records if r.get("after")),
        }

    def _try_external_rasterizers(self, xml_str: str, out_png: Path, has_cjk: bool) -> Optional[Dict[str, Any]]:
        if Image is None:
            return None
        raw_bytes = xml_str.encode("utf-8")
        if _cairosvg is not None:
            try:
                png_b = _cairosvg.svg2png(bytestring=raw_bytes, dpi=300)
                if png_b:
                    im = flatten_rgb_white(Image.open(BytesIO(png_b)))
                    out_png.parent.mkdir(parents=True, exist_ok=True)
                    im.save(out_png, format="PNG", dpi=(300, 300))
                    return {"ok": True, "backend": "cairosvg", "size": list(im.size), "dpi": [300, 300], "mode": "RGB", "sha256": compute_sha256(out_png)}
            except Exception:
                pass
        if _fitz is not None and not has_cjk:
            try:
                doc = _fitz.open(stream=raw_bytes, filetype="svg")
                if len(doc) > 0:
                    pg = doc[0]
                    sc = max(1.5, min(300.0 / 72.0, 3200.0 / max(1.0, max(pg.rect.width, pg.rect.height))))
                    pix = pg.get_pixmap(matrix=_fitz.Matrix(sc, sc), alpha=False)
                    im = flatten_rgb_white(Image.frombytes("RGB", [pix.width, pix.height], pix.samples))
                    doc.close()
                    out_png.parent.mkdir(parents=True, exist_ok=True)
                    im.save(out_png, format="PNG", dpi=(300, 300))
                    return {"ok": True, "backend": "fitz", "size": list(im.size), "dpi": [300, 300], "mode": "RGB", "sha256": compute_sha256(out_png)}
                doc.close()
            except Exception:
                pass
        rsvg = shutil.which("rsvg-convert")
        if rsvg:
            try:
                with tempfile.TemporaryDirectory(prefix="figtype_rsvg_") as td:
                    s_p, p_p = Path(td) / "in.svg", Path(td) / "out.png"
                    s_p.write_bytes(raw_bytes)
                    proc = subprocess.run([rsvg, "-d", "300", "-p", "300", "-b", "white", "-o", str(p_p), str(s_p)], capture_output=True, timeout=15, check=False)
                    if proc.returncode == 0 and p_p.is_file():
                        with Image.open(p_p) as tmp:
                            im = flatten_rgb_white(tmp.copy())
                        out_png.parent.mkdir(parents=True, exist_ok=True)
                        im.save(out_png, format="PNG", dpi=(300, 300))
                        return {"ok": True, "backend": "rsvg-convert", "size": list(im.size), "dpi": [300, 300], "mode": "RGB", "sha256": compute_sha256(out_png)}
            except Exception:
                pass
        return None

    def rasterize_svg_root(self, root: ET.Element, out_png: Path) -> Dict[str, Any]:
        if Image is None or ImageDraw is None:
            return {"ok": False, "backend": "stdlib_no_pillow", "skipped": True}
        xml_str = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
        ext = self._try_external_rasterizers(xml_str, out_png, has_cjk=bool(HAN_GLYPH_RX.search(xml_str)))
        if ext is not None:
            return ext
        cw, ch = _svg_canvas(root)
        w, h = max(320, min(3200, int(round(cw)))), max(200, min(2400, int(round(ch))))
        ss = 2
        img = Image.new("RGB", (w * ss, h * ss), (255, 255, 255))
        self.painter.paint_tree(root, ImageDraw.Draw(img), ss)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        img.resize((w, h), Image.Resampling.BOX).save(out_png, format="PNG", dpi=(300, 300))
        return {"ok": True, "backend": "pillow_vector_renderer", "size": [w, h], "dpi": [300, 300], "mode": "RGB", "sha256": compute_sha256(out_png)}

    def emit_label_sheet_svg(
        self,
        out_svg: Path,
        case_id: str,
        lang: LanguageMode,
        items: Sequence[Dict[str, Any]],
        also_png: Optional[Path] = None,
    ) -> Dict[str, Any]:
        svg_root = self.sheet_builder.build(case_id, lang, self.fonts.css_font_stack(lang), items)
        write_utf8_text(out_svg, '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(svg_root, encoding="unicode"))
        png_rep = self.rasterize_svg_root(svg_root, also_png) if also_png is not None else None
        return {"ok": True, "svg_file": out_svg.name, "rows": len(items) or 1, "png_report": png_rep}
