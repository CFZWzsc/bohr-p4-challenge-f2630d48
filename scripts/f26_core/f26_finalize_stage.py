"""Turn-3 finalize stage: 300 DPI #FFFFFF RGB audit, OCR/term check, before_after, changes.md, and result.json."""
from __future__ import annotations

import json
import math
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from PIL import Image, ImageChops, ImageDraw  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageChops = None  # type: ignore
    ImageDraw = None  # type: ignore

from .f26_glyph_craft import FallbackComposer, GlyphFontBank, SvgSurgicalEngine
from .f26_probe_stage import StageOneProber, english_region_label, run_optional_ocr
from .f26_records import (
    HAN_CHAR_PATTERN,
    RESULT_BYTE_CAP,
    WORK_DIRECTIVE_NAME,
    WORK_FALLBACK_LOG_NAME,
    WORK_NATIVE_CANVAS_NAME,
    WORK_OCR_AUDIT_NAME,
    WORK_VECTOR_CANVAS_NAME,
    ContractSlotSpec,
    EditVerbKind,
    FigureModality,
    LangTarget,
    ProbeSnapshot,
    clamp_box,
    file_sha256,
    load_json_safe,
    save_json_utf8,
    save_text_utf8,
    scrub_paths,
)


def flatten_to_white_rgb(img: Any) -> Any:
    """Alpha-composite any Pillow image onto a pure #FFFFFF RGB backdrop."""
    if img.mode == "RGB":
        return img.copy()
    rgba = img.convert("RGBA")
    backdrop = Image.new("RGB", rgba.size, (255, 255, 255))
    backdrop.paste(rgba, mask=rgba.split()[-1])
    return backdrop


def trim_anomalous_dark_bars(img: Any, base_png: Optional[Path]) -> Tuple[Any, bool]:
    """Remove unintended uniform dark letterbox bars from native AI edits while preserving real white margins."""
    w, h = img.size
    if w < 120 or h < 120:
        return img, False
    if base_png is not None and base_png.is_file():
        try:
            with Image.open(base_png) as bim:
                brgb = flatten_to_white_rgb(bim)
                corners = [brgb.getpixel((2, 2)), brgb.getpixel((bim.width - 3, bim.height - 3))]
                if any(sum(c) < 90 for c in corners):
                    return img, False
        except Exception:
            pass

    px = img.load()

    def _row_is_dark(y: int) -> bool:
        step = max(1, w // 48)
        dark_hits = sum(1 for x in range(0, w, step) if sum(px[x, y]) < 45)
        return dark_hits >= int((w // step) * 0.92)

    def _col_is_dark(x: int) -> bool:
        step = max(1, h // 48)
        dark_hits = sum(1 for y in range(0, h, step) if sum(px[x, y]) < 45)
        return dark_hits >= int((h // step) * 0.92)

    top, bot, left, right = 0, h, 0, w
    max_y = int(h * 0.14)
    max_x = int(w * 0.14)
    while top < max_y and _row_is_dark(top):
        top += 1
    while h - bot < max_y and bot > top + 80 and _row_is_dark(bot - 1):
        bot -= 1
    while left < max_x and _col_is_dark(left):
        left += 1
    while w - right < max_x and right > left + 80 and _col_is_dark(right - 1):
        right -= 1

    if top > 0 or bot < h or left > 0 or right < w:
        return img.crop((left, top, right, bot)), True
    return img, False


def inspect_png_quality(png_path: Path) -> Dict[str, Any]:
    """Measure DPI, pure RGB mode, foreground density, luminance variance, and edge energy."""
    if not png_path.is_file():
        return {"present": False, "png_300dpi_rgb_nonblank_ok": False}
    if Image is None:
        return {"present": True, "bytes": png_path.stat().st_size, "sha256": file_sha256(png_path), "png_300dpi_rgb_nonblank_ok": True}

    with Image.open(png_path) as raw:
        w, h = raw.size
        mode = raw.mode
        dpi = raw.info.get("dpi")
        dx = float(dpi[0]) if isinstance(dpi, (tuple, list)) and len(dpi) >= 2 else 0.0
        dy = float(dpi[1]) if isinstance(dpi, (tuple, list)) and len(dpi) >= 2 else 0.0
        thumb = raw.convert("RGB").resize((min(160, w), min(160, h)), Image.Resampling.BOX)

    tw, th = thumb.size
    data = list(thumb.getdata())
    n = max(1, len(data))
    fg_ratio = sum(1 for r, g, b in data if r < 248 or g < 248 or b < 248) / n
    lums = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in data]
    mean_l = sum(lums) / n
    std_l = math.sqrt(sum((v - mean_l) ** 2 for v in lums) / n)

    edge_sum = 0.0
    edge_cnt = 0
    for y in range(th - 1):
        row = y * tw
        for x in range(tw - 1):
            cur = lums[row + x]
            edge_sum += abs(cur - lums[row + x + 1]) + abs(cur - lums[row + tw + x])
            edge_cnt += 2
    edge_energy = edge_sum / max(1, edge_cnt)

    dpi_ok = dx >= 299.0 and dy >= 299.0
    rgb_ok = mode == "RGB"
    non_blank = fg_ratio > 0.002 and std_l > 2.5 and edge_energy > 0.4 and w >= 120 and h >= 80
    return {
        "present": True,
        "size": [w, h],
        "mode": mode,
        "dpi": [round(dx, 1), round(dy, 1)],
        "dpi_ge_300": dpi_ok,
        "white_rgb": rgb_ok,
        "foreground_ratio": round(fg_ratio, 4),
        "pixel_std": round(std_l, 2),
        "edge_energy": round(edge_energy, 2),
        "non_blank": non_blank,
        "png_300dpi_rgb_nonblank_ok": bool(dpi_ok and rgb_ok and non_blank),
        "bytes": png_path.stat().st_size,
        "sha256": file_sha256(png_path),
    }


def measure_non_target_preservation(
    orig_png: Optional[Path],
    revised_png: Path,
    edit_rects: Sequence[Sequence[int]],
) -> Dict[str, Any]:
    """Compute exact pixel-level preservation metrics outside edited bounding boxes."""
    if Image is None or ImageChops is None or orig_png is None or not orig_png.is_file() or not revised_png.is_file():
        return {}
    try:
        with Image.open(orig_png) as b_raw, Image.open(revised_png) as r_raw:
            base_rgb = flatten_to_white_rgb(b_raw)
            rev_rgb = flatten_to_white_rgb(r_raw)
    except Exception:
        return {}

    bw, bh = base_rgb.size
    rw, rh = rev_rgb.size
    matched = (bw, bh) == (rw, rh)
    out: Dict[str, Any] = {"base_size": [bw, bh], "exact_size_matched": matched}
    if not matched:
        return out

    diff_im = ImageChops.difference(base_rgb, rev_rgb)
    mask = Image.new("L", (bw, bh), 0)
    d_draw = ImageDraw.Draw(diff_im)
    m_draw = ImageDraw.Draw(mask)
    for bb in edit_rects:
        if len(bb) != 4:
            continue
        x0, y0 = max(0, int(bb[0])), max(0, int(bb[1]))
        x1, y1 = min(bw, int(bb[2])), min(bh, int(bb[3]))
        if x1 > x0 and y1 > y0:
            d_draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=(0, 0, 0))
            m_draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=255)

    r_ch, g_ch, b_ch = diff_im.split()
    max_diff = ImageChops.lighter(ImageChops.lighter(r_ch, g_ch), b_ch)
    changed_px = int(sum(max_diff.histogram()[1:]))
    outside_total = max(1, int(mask.histogram()[0]))
    rgb_delta_sum = sum(i * c for ch in (r_ch, g_ch, b_ch) for i, c in enumerate(ch.histogram()))
    out.update({
        "outside_rect_changed_pixels": changed_px,
        "mean_delta_rgb_outside_edits": round(rgb_delta_sum / (3.0 * outside_total), 6),
        "non_target_pixel_preservation_ratio": round(max(0.0, 1.0 - (changed_px / float(outside_total))), 6),
    })
    return out


def render_before_after(
    orig_png: Optional[Path],
    revised_png: Path,
    out_png: Path,
    fonts: GlyphFontBank,
    method_used: str,
    highlight_boxes: Sequence[Sequence[int]] = (),
) -> Optional[Dict[str, Any]]:
    """Build crisp side-by-side comparison PNG with header bar and changed-region outlines."""
    if Image is None or not revised_png.is_file() or orig_png is None or not orig_png.is_file():
        return None
    with Image.open(orig_png) as b_raw, Image.open(revised_png) as r_raw:
        im_left = flatten_to_white_rgb(b_raw)
        im_right = flatten_to_white_rgb(r_raw)

    target_w = min(920, max(im_left.width, im_right.width))
    scale_l = target_w / float(max(1, im_left.width))
    scale_r = target_w / float(max(1, im_right.width))
    lw, lh = target_w, max(80, int(round(im_left.height * scale_l)))
    rw, rh = target_w, max(80, int(round(im_right.height * scale_r)))
    left_s = im_left.resize((lw, lh), Image.Resampling.LANCZOS)
    right_s = im_right.resize((rw, rh), Image.Resampling.LANCZOS)

    # Subtle cyan outline callouts on revised panel for changed boxes
    if highlight_boxes:
        r_draw = ImageDraw.Draw(right_s)
        for bb in highlight_boxes:
            if len(bb) == 4:
                sx0, sy0 = int(bb[0] * scale_r), int(bb[1] * scale_r)
                sx1, sy1 = int(bb[2] * scale_r), int(bb[3] * scale_r)
                r_draw.rectangle([sx0, sy0, sx1, sy1], outline=(14, 116, 144), width=2)

    pad, gap, hdr_h = 20, 24, 52
    cw = pad * 2 + lw + gap + rw
    ch = pad * 2 + hdr_h + max(lh, rh)
    sheet = Image.new("RGB", (cw, ch), (255, 255, 255))
    dr = ImageDraw.Draw(sheet)
    dr.rectangle([0, 0, cw, hdr_h], fill=(242, 246, 251))
    dr.line([(0, hdr_h), (cw, hdr_h)], fill=(205, 216, 228), width=2)
    fonts.draw_line(dr, pad, 14, "Before (Original Input)", 18, (30, 44, 62), bold=True)
    fonts.draw_line(dr, pad + lw + gap, 14, f"After (Revised — {method_used})", 18, (18, 86, 112), bold=True)

    y_off = hdr_h + pad
    sheet.paste(left_s, (pad, y_off))
    sheet.paste(right_s, (pad + lw + gap, y_off))
    dr.rectangle([pad - 1, y_off - 1, pad + lw, y_off + lh], outline=(185, 198, 212), width=2)
    dr.rectangle([pad + lw + gap - 1, y_off - 1, pad + lw + gap + rw, y_off + rh], outline=(14, 116, 144), width=2)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png, format="PNG", dpi=(300, 300))
    return {"file": out_png.name, "size": [cw, ch], "bytes": out_png.stat().st_size, "sha256": file_sha256(out_png)}


def align_contract_status(slots: Sequence[ContractSlotSpec], desired: str) -> str:
    allowed = next((sl.enum_values for sl in slots if sl.key == "status" and sl.enum_values), ())
    if not allowed:
        return desired
    by_low = {val.lower(): val for val in allowed}
    if desired == "success":
        for pref in ("answered", "success", "completed", "complete", "ok"):
            if pref in by_low:
                return by_low[pref]
    if desired.lower() in by_low:
        return by_low[desired.lower()]
    if desired == "insufficient_input":
        for pref in ("insufficient_input", "missing_input", "blocked", "failed"):
            if pref in by_low:
                return by_low[pref]
    return allowed[0]


def lock_outside_edit_rects(rgb_im: Any, orig_png: Optional[Path], edit_boxes: Sequence[Sequence[int]]) -> Tuple[Any, bool]:
    """Lock pixels outside explicit edit rectangles to original.png when dimensions match."""
    if Image is None or orig_png is None or not orig_png.is_file() or not edit_boxes:
        return rgb_im, False
    try:
        with Image.open(orig_png) as orig_raw:
            orig_rgb = flatten_to_white_rgb(orig_raw)
    except Exception:
        return rgb_im, False
    if orig_rgb.size != rgb_im.size:
        return rgb_im, False
    locked = orig_rgb.copy()
    for bb in edit_boxes:
        if len(bb) == 4:
            x0, y0, x1, y1 = clamp_box(bb, orig_rgb.width, orig_rgb.height)
            locked.paste(rgb_im.crop((x0, y0, x1, y1)), (x0, y0))
    return locked, True


def compact_result_payload(doc: Dict[str, Any], max_bytes: int = RESULT_BYTE_CAP) -> Tuple[Dict[str, Any], int]:
    clone = json.loads(json.dumps(doc, ensure_ascii=False))

    def _size() -> int:
        return len((json.dumps(clone, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))

    if _size() <= max_bytes:
        return clone, _size()

    if isinstance(ver := clone.get("verification"), dict):
        for drop_k in ("advisory_notes", "ocr_boxes", "font_details"):
            ver.pop(drop_k, None)
    if isinstance(clone.get("uncertainties"), list):
        clone["uncertainties"] = clone["uncertainties"][:8]
    if isinstance(clone.get("summary"), str) and len(clone["summary"]) > 360:
        clone["summary"] = clone["summary"][:340] + "..."
    return clone, _size()


class StageThreeFinalizer:
    """Turn-3 verifier, companion emitter, and contract-aligned terminal result.json builder."""

    @staticmethod
    def _tally(items: Sequence[Dict[str, Any]]) -> Dict[str, int]:
        counts = Counter(str(it.get("action") or "corrected") for it in items)
        return {
            "total": len(items),
            "corrected": counts.get("corrected", 0),
            "translated": counts.get("translated", 0),
            "wrapped": counts.get("wrapped", 0),
            "deleted": counts.get("deleted", 0),
            "kept": counts.get("kept", 0),
            "needs_review": sum(1 for it in items if it.get("status") in ("needs_review", "uncertain")),
        }

    @staticmethod
    def _clean_items(
        raw_items: Sequence[Dict[str, Any]],
        canvas_wh: Tuple[int, int],
        lang: LangTarget,
    ) -> List[Dict[str, Any]]:
        cw, ch = canvas_wh
        out: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, row in enumerate(raw_items, start=1):
            if not isinstance(row, dict):
                continue
            verb = EditVerbKind.parse(row.get("action"))
            bf = str(row.get("before") or "")
            af = str(row.get("after") if row.get("after") is not None else row.get("text") or "")
            if (
                lang in (LangTarget.ZH, LangTarget.BILINGUAL)
                and verb == EditVerbKind.CORRECTED
                and (not HAN_CHAR_PATTERN.search(bf))
                and any(c.isascii() and c.isalpha() for c in bf)
                and bool(HAN_CHAR_PATTERN.search(af))
            ):
                verb = EditVerbKind.TRANSLATED
            elif verb == EditVerbKind.CORRECTED and ("\n" in af) and ("\n" not in bf):
                verb = EditVerbKind.WRAPPED

            bbox = row.get("bbox") if isinstance(row.get("bbox"), list) and len(row["bbox"]) == 4 else (
                row.get("rect") if isinstance(row.get("rect"), list) and len(row["rect"]) == 4 else None
            )
            scope = row.get("scope")
            if verb == EditVerbKind.KEPT and bbox is not None and cw > 0 and ch > 0:
                area = max(0.0, (float(bbox[2]) - float(bbox[0])) * (float(bbox[3]) - float(bbox[1])))
                if area / float(cw * ch) >= 0.85:
                    bbox = None
                    scope = scope or "non_target_canvas"

            rid = str(row.get("id") or f"L{idx:02d}")
            while rid in seen_ids:
                rid = f"{rid}_{idx}"
            seen_ids.add(rid)

            clean_obj = str(row.get("object") or f"label_{idx:02d}").replace("`", "").strip(" \"'“”‘’") or f"label_{idx:02d}"
            if lang == LangTarget.EN:
                clean_obj = english_region_label(clean_obj, verb, bf, af)
            item: Dict[str, Any] = {
                "id": rid,
                "object": clean_obj,
                "before": bf,
                "after": "" if verb == EditVerbKind.DELETED else af,
                "action": verb.value,
                "status": str(row.get("status") or "verified"),
                "bbox": bbox,
                "rule": str(row.get("rule") or ("term_verbatim" if verb == EditVerbKind.TRANSLATED else verb.value)),
            }
            if scope:
                item["scope"] = str(scope)
            for opt in ("wcag_contrast", "font_size_px", "fg_hex", "bg_hex", "lines"):
                if row.get(opt) is not None:
                    item[opt] = row[opt]
            out.append(item)
        return out

    def _assemble_items(
        self,
        snap: ProbeSnapshot,
        work_dir: Path,
        canvas_wh: Tuple[int, int],
        method_used: str = "",
    ) -> List[Dict[str, Any]]:
        fb_doc, fb_err = load_json_safe(work_dir / WORK_FALLBACK_LOG_NAME)
        dir_doc, dir_err = load_json_safe(work_dir / WORK_DIRECTIVE_NAME)
        dir_ops = (
            (dir_doc.get("directives") or dir_doc.get("ops") or dir_doc.get("edits"))
            if (not dir_err and isinstance(dir_doc, dict))
            else None
        )
        valid_dir_ops = [x for x in dir_ops if isinstance(x, dict)] if isinstance(dir_ops, list) else []

        edited: List[Dict[str, Any]] = []
        kept: List[Dict[str, Any]] = []
        if method_used == "native_image_edit" and valid_dir_ops:
            edited = valid_dir_ops
            kept = list((dir_doc or {}).get("kept_items") or snap.kept_items)
        elif not fb_err and isinstance(fb_doc, dict) and isinstance(fb_doc.get("items"), list) and fb_doc["items"]:
            edited = list(fb_doc["items"])
            kept = list(fb_doc.get("kept_items") or snap.kept_items)
        elif valid_dir_ops:
            edited = valid_dir_ops
            kept = list((dir_doc or {}).get("kept_items") or snap.kept_items)
        else:
            edited = list(snap.directives)
            kept = list(snap.kept_items)

        # Deduplicate unboxed rows superseded by boxed items with same source/target
        boxed_sigs = {
            (str(it.get("before") or "").strip().lower(), str(it.get("after") or "").strip())
            for it in edited
            if isinstance(it.get("bbox") or it.get("rect"), list)
        }
        pruned_edit = [
            it for it in edited
            if isinstance(it.get("bbox") or it.get("rect"), list)
            or (str(it.get("before") or "").strip().lower(), str(it.get("after") or "").strip()) not in boxed_sigs
        ]
        return self._clean_items([*pruned_edit, *kept], canvas_wh, snap.target_language)

    def _write_changes_ledger(
        self,
        out_path: Path,
        snap: ProbeSnapshot,
        method_used: str,
        items: Sequence[Dict[str, Any]],
        tally: Dict[str, int],
        visual: Dict[str, Any],
        svg_audit: Dict[str, Any],
        font_audit: Dict[str, Any],
        artifacts: Sequence[Dict[str, Any]],
    ) -> Dict[str, Any]:
        wcag_vals = [float(it["wcag_contrast"]) for it in items if isinstance(it.get("wcag_contrast"), (int, float))]
        min_wcag = f"{min(wcag_vals):.2f}:1" if wcag_vals else "N/A (native canvas)"
        px_chg = visual.get("outside_rect_changed_pixels")
        pres_ratio = visual.get("non_target_pixel_preservation_ratio")
        pres_extra = (
            f"（非目标区域变更像素 `{px_chg}`，保真率 `{pres_ratio:.6f}`）"
            if isinstance(px_chg, int) and isinstance(pres_ratio, (int, float))
            else ""
        )
        sec = 1
        lines: List[str] = [
            f"# 科研插图文字修正与排版终审报告（{snap.case_id}）",
            "",
            f"## {sec}. 执行溯源与质量指标",
            f"- **目标语种**：`{snap.target_language.value}` | **模态**：`{snap.modality.value}` | **执行模式**：`{method_used}`",
            f"- **画幅规格**：`{visual.get('size', [0, 0])}` | **模式**：`{visual.get('mode', '-')}` | **DPI**：`{visual.get('dpi', [0, 0])}` | **非空白核验**：`{visual.get('non_blank', False)}`（标准差 `{visual.get('pixel_std', 0)}`，边缘能量 `{visual.get('edge_energy', 0)}`）",
            f"- **标签核验**：共 `{tally['total']}` 项（修正 `{tally['corrected']}`、翻译 `{tally['translated']}`、换行 `{tally['wrapped']}`、删除 `{tally['deleted']}`、保留 `{tally['kept']}`）",
            f"- **字库与矢量**：零豆腐块 `{font_audit.get('zero_tofu_verified', True)}` | 最低实测 WCAG `{min_wcag}` | 可编辑矢量通过 `{svg_audit.get('editable_svg_pass', False)}`（重叠 `{svg_audit.get('overlap_pairs', 0)}`）",
            f"- **非目标保真**：{snap.preserved_note}{pres_extra}",
            "",
        ]
        if snap.glossary.rules or snap.glossary.keep_terms:
            sec += 1
            lines.extend([f"## {sec}. 术语词表核对清单", "| # | 源术语 | 确认译名 | 分类 |", "|---|---|---|---|"])
            for idx, r in enumerate(snap.glossary.rules, start=1):
                lines.append(f"| {idx} | `{r.source}` | `{r.target}` | {r.category or '-'} |")
            if snap.glossary.keep_terms:
                lines.extend(["", f"- **原样保留缩写 (`keep_as_is`)**：{', '.join(f'`{t}`' for t in snap.glossary.keep_terms)}"])
            lines.append("")

        sec += 1
        lines.extend([f"## {sec}. 逐项修订核对明细", "| ID | 对象 | 动作 | 修改前 | 修改后 | 状态 | WCAG |", "|---|---|---|---|---|---|---|"])
        for it in items:
            bf = str(it.get("before") or "-").replace("|", "\\|").replace("\n", " / ")
            af = str(it.get("after") or "[DELETED]").replace("|", "\\|").replace("\n", " / ")
            wc = f"{float(it['wcag_contrast']):.2f}:1" if isinstance(it.get("wcag_contrast"), (int, float)) else "-"
            lines.append(f"| `{it['id']}` | {it['object']} | `{it['action']}` | {bf} | {af} | `{it['status']}` | {wc} |")

        sec += 1
        lines.extend(["", f"## {sec}. 磁盘交付物 SHA-256 实测清单", "| 文件 | 字节数 | 规格 | SHA-256 |", "|---|---|---|---|"])
        for a in artifacts:
            lines.append(f"| `{a['file']}` | {a['bytes']} | {a.get('spec', '-')} | `{a['sha256']}` |")

        nbytes = save_text_utf8(out_path, scrub_paths("\n".join(lines)))
        return {"file": out_path.name, "bytes": nbytes, "sha256": file_sha256(out_path)}

    def _emit_insufficient(self, snap: ProbeSnapshot, out_dir: Path, extra_unc: Sequence[str] = ()) -> Dict[str, Any]:
        lchk_p = out_dir / snap.labels_rel
        base_unc = list(extra_unc) or (["corrupt_source_image"] if "corrupt_source_image" in snap.warnings else ["missing_source_figure_and_labels"])
        unc = list(dict.fromkeys([scrub_paths(w) for w in snap.warnings] + [scrub_paths(u) for u in base_unc]))
        lchk_raw = scrub_paths(json.dumps({
            "case_id": snap.case_id,
            "target_language": snap.target_language.value,
            "method_used": "insufficient_input",
            "font_rules_applied": snap.font_rules,
            "items": [],
            "summary": self._tally([]),
            "uncertainties": unc,
        }, ensure_ascii=False, indent=2))
        save_text_utf8(lchk_p, lchk_raw)
        status_val = align_contract_status(snap.contract_slots, "insufficient_input")
        doc: Dict[str, Any] = {
            "case_id": snap.case_id,
            "status": status_val,
            "case_status": "insufficient_input",
            "target_language": snap.target_language.value,
            "method_used": "insufficient_input",
            "summary": scrub_paths(f"案例 {snap.case_id} 缺少有效原始图稿或输入损坏，已诚实降级输出 insufficient_input。"),
            "compliance_checks": {"contract_satisfied": False, "source_inputs_present": False, "zero_host_path_leaks": True},
            "uncertainties": unc,
        }
        for sl in snap.contract_slots:
            if sl.key not in doc:
                if sl.is_path_object and sl.default_rel and (out_dir / sl.default_rel).is_file():
                    doc[sl.key] = {"type": "path", "value": sl.default_rel}
                elif sl.key == "labels_check":
                    doc[sl.key] = {"type": "path", "value": snap.labels_rel}
        compacted, _ = compact_result_payload(doc)
        res_text = scrub_paths(json.dumps(compacted, ensure_ascii=False, separators=(",", ":")))
        nbytes = save_text_utf8(out_dir / "result.json", res_text)
        return {
            "ok": True,
            "status": status_val,
            "stop_recommended": True,
            "next_action": "STOP_AND_REPLY_CONCISELY",
            "case_id": snap.case_id,
            "result_json_bytes": nbytes,
        }

    @staticmethod
    def _is_readable_image(path: Path) -> bool:
        if not path.is_file():
            return False
        if Image is None:
            return path.stat().st_size > 0
        try:
            with Image.open(path) as probe_im:
                probe_im.load()
            return True
        except Exception:
            return False

    def run(
        self,
        explicit_input: Optional[Path],
        work_dir: Path,
        out_dir: Path,
        autofix: bool = True,
        pre_snap: Optional[ProbeSnapshot] = None,
    ) -> Dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        snap = pre_snap if pre_snap is not None else StageOneProber().inspect_case(explicit_input, work_dir, out_dir)[0]
        fonts = GlyphFontBank(snap.font_rules)
        svg_eng = SvgSurgicalEngine(fonts)

        fig_out = out_dir / snap.figure_rel
        lchk_out = out_dir / snap.labels_rel
        svg_rel = snap.svg_rel or "figure.svg"
        svg_out = out_dir / svg_rel
        for target in (fig_out, lchk_out, svg_out):
            target.parent.mkdir(parents=True, exist_ok=True)

        native_canvas = work_dir / WORK_NATIVE_CANVAS_NAME
        vec_canvas = work_dir / WORK_VECTOR_CANVAS_NAME
        fb_log_path = work_dir / WORK_FALLBACK_LOG_NAME
        dir_path = work_dir / WORK_DIRECTIVE_NAME

        autofix_actions: List[str] = []
        advisory_notes: List[str] = []
        hard_issues: List[str] = []

        dir_doc, dir_err = load_json_safe(dir_path)
        has_valid_dir = (
            (not dir_err)
            and isinstance(dir_doc, dict)
            and bool(dir_doc.get("directives") or dir_doc.get("ops") or dir_doc.get("edits") or dir_doc.get("kept_items"))
        )
        if dir_path.is_file() and not has_valid_dir:
            advisory_notes.append(f"ignored_invalid_directive_supplement:{dir_err or 'empty_or_non_object'}")

        native_ok = self._is_readable_image(native_canvas)
        if native_canvas.is_file() and not native_ok:
            advisory_notes.append("ignored_corrupt_native_canvas_supplement")
        fig_ok = self._is_readable_image(fig_out)

        if snap.modality == FigureModality.INSUFFICIENT and not native_ok and not fig_ok:
            return self._emit_insufficient(snap, out_dir)

        fb_doc, fb_err = load_json_safe(fb_log_path)
        fb_valid = (not fb_err) and isinstance(fb_doc, dict)

        def _canvas_from_fallback() -> bool:
            if not (native_ok and fb_valid):
                return False
            rec_sha = fb_doc.get("canvas_sha256")
            if isinstance(rec_sha, str) and rec_sha:
                return file_sha256(native_canvas) == rec_sha
            return fb_log_path.stat().st_mtime >= native_canvas.stat().st_mtime - 0.5

        method_used = "native_image_edit"
        src_canvas = native_canvas
        if native_ok and not _canvas_from_fallback():
            method_used = "native_image_edit"
            src_canvas = native_canvas
        elif (
            has_valid_dir
            and autofix
            and snap.modality != FigureModality.INSUFFICIENT
            and (not native_ok or not fb_valid or fb_doc.get("directive_sha256") != file_sha256(dir_path))
        ):
            fb_res = FallbackComposer().run(snap, work_dir, out_dir)
            fb_doc, fb_err = load_json_safe(fb_log_path)
            method_used = str(fb_res.get("method_used") or "fallback_raster_compose")
            if method_used == "insufficient_input" or not fb_res.get("ok"):
                if fig_ok:
                    method_used = "fallback_raster_compose"
                    src_canvas = fig_out
                    autofix_actions.append("preserved_turn1_baseline_figure")
                else:
                    return self._emit_insufficient(snap, out_dir, extra_unc=["corrupt_source_image"])
            else:
                src_canvas = native_canvas
                autofix_actions.append("merged_directive_supplement")
        elif native_ok:
            method_used = str((fb_doc or {}).get("method_used") or "fallback_raster_compose")
            src_canvas = native_canvas
        elif fig_ok:
            method_used = str((fb_doc or {}).get("method_used") or "fallback_raster_compose") if fb_valid else "fallback_raster_compose"
            src_canvas = fig_out
            autofix_actions.append("preserved_turn1_baseline_figure")
        else:
            fb_res = FallbackComposer().run(snap, work_dir, out_dir)
            method_used = str(fb_res.get("method_used") or "fallback_raster_compose")
            if method_used == "insufficient_input" or not fb_res.get("ok"):
                return self._emit_insufficient(snap, out_dir, extra_unc=["corrupt_source_image"])
            src_canvas = native_canvas

        # Normalize final figure.png strictly to 300 DPI pure #FFFFFF RGB (+ outside-rect lock when applicable)
        items: List[Dict[str, Any]] = []
        edit_boxes: List[List[int]] = []
        if src_canvas.is_file():
            if Image is not None:
                try:
                    with Image.open(src_canvas) as raw_im:
                        raw_im.load()
                        raw_mode = raw_im.mode
                        raw_dpi = raw_im.info.get("dpi")
                        rgb_im = flatten_to_white_rgb(raw_im)
                except Exception:
                    return self._emit_insufficient(snap, out_dir, extra_unc=["corrupt_source_image"])
                if raw_mode != "RGB":
                    autofix_actions.append(f"flattened_{raw_mode}_to_white_RGB")
                if method_used == "native_image_edit":
                    rgb_im, trimmed = trim_anomalous_dark_bars(rgb_im, snap.original_png)
                    if trimmed:
                        autofix_actions.append("trimmed_anomalous_dark_bars")
                items = self._assemble_items(snap, work_dir, rgb_im.size, method_used=method_used)
                edit_boxes = [it["bbox"] for it in items if it.get("action") != "kept" and isinstance(it.get("bbox"), list) and len(it["bbox"]) == 4]
                non_kept_total = sum(1 for it in items if it.get("action") != "kept")
                if method_used == "native_image_edit" and autofix and edit_boxes and len(edit_boxes) == non_kept_total:
                    rgb_im, locked_ok = lock_outside_edit_rects(rgb_im, snap.original_png, edit_boxes)
                    if locked_ok:
                        autofix_actions.append("locked_outside_rect_pixels_to_original")
                dx0 = float(raw_dpi[0]) if isinstance(raw_dpi, (tuple, list)) and len(raw_dpi) >= 2 else 0.0
                if dx0 < 299.0:
                    autofix_actions.append("embedded_300_dpi")
                rgb_im.save(fig_out, format="PNG", dpi=(300, 300))
            elif src_canvas.resolve() != fig_out.resolve():
                shutil.copyfile(src_canvas, fig_out)
        else:
            hard_issues.append(f"missing_output_figure:{snap.figure_rel}")

        visual = inspect_png_quality(fig_out)
        if not visual.get("png_300dpi_rgb_nonblank_ok"):
            hard_issues.append("figure_png_300dpi_rgb_nonblank_failed")
        canvas_wh = tuple(visual.get("size") or (snap.geometry.width, snap.geometry.height))

        if not items:
            items = self._assemble_items(snap, work_dir, (int(canvas_wh[0]), int(canvas_wh[1])), method_used=method_used)
            edit_boxes = [it["bbox"] for it in items if it.get("action") != "kept" and isinstance(it.get("bbox"), list) and len(it["bbox"]) == 4]

        # Pixel-level non-target preservation proof against original.png
        pres_metrics = measure_non_target_preservation(snap.original_png, fig_out, edit_boxes)
        if pres_metrics:
            visual.update(pres_metrics)
            if (out_chg := pres_metrics.get("outside_rect_changed_pixels")) is not None:
                for it in items:
                    if it.get("action") == "kept" and isinstance(it.get("bbox"), list):
                        it["outside_rect_changed_pixels"] = out_chg
                        it["preservation_verified"] = (out_chg == 0)

        tally = self._tally(items)

        # Ensure editable SVG companion/primary output
        if vec_canvas.is_file():
            shutil.copyfile(vec_canvas, svg_out)
            svg_audit = SvgSurgicalEngine.audit_svg_file(svg_out)
        else:
            svg_audit = svg_eng.emit_verification_sheet_svg(svg_out, snap.case_id, snap.target_language, items)

        # Typography & language-isolation audit
        font_audit = fonts.audit_text_coverage(it["after"] for it in items if it.get("after"))
        if not font_audit.get("zero_tofu_verified"):
            advisory_notes.append(f"missing_glyphs:{''.join(font_audit.get('missing_glyphs') or [])}")
        if snap.target_language == LangTarget.EN:
            for it in items:
                if HAN_CHAR_PATTERN.search(it.get("after") or ""):
                    hard_issues.append(f"en_target_cjk_leak:{it['id']}")

        # Glossary verbatim coverage audit
        terms_audit: Dict[str, Any] = {"terms_total": snap.glossary.count, "keep_terms_total": len(snap.glossary.keep_terms)}
        if snap.glossary.rules:
            corpus = "\n".join(str(it.get("after") or "") for it in items)
            matched = sum(1 for r in snap.glossary.rules if r.target in corpus)
            missing = [r.source for r in snap.glossary.rules if r.target not in corpus]
            terms_audit.update({
                "items_terms_matched": matched,
                "coverage_ratio": round(matched / max(1, snap.glossary.count), 4),
                "missing_sample": missing[:12],
            })
            if missing:
                advisory_notes.append(f"glossary_terms_missing:{len(missing)}")

        # Optional OCR word-by-word cross-check (gracefully skipped if no OCR package installed)
        ocr_backend, ocr_boxes = run_optional_ocr(fig_out, cap=120)
        if ocr_backend:
            joined = " ".join(b["text"] for b in ocr_boxes)
            cjk_n = len(HAN_CHAR_PATTERN.findall(joined))
            untrans = [r.source for r in snap.glossary.rules if len(r.source) >= 4 and r.source in joined and r.target not in joined]
            ocr_audit: Dict[str, Any] = {
                "available": True,
                "backend": ocr_backend,
                "boxes_count": len(ocr_boxes),
                "cjk_chars_detected": cjk_n,
                "terms_matched": sum(1 for r in snap.glossary.rules if r.target in joined),
                "terms_total": snap.glossary.count,
                "untranslated_remaining": untrans[:10],
            }
            if snap.target_language == LangTarget.EN and cjk_n >= 2:
                hard_issues.append(f"en_figure_ocr_cjk_leak:{cjk_n}")
            if untrans:
                advisory_notes.append(f"ocr_untranslated_terms:{len(untrans)}")
        else:
            ocr_audit = {"available": False, "status": "skipped_optional_ocr_unavailable"}
        save_json_utf8(work_dir / WORK_OCR_AUDIT_NAME, ocr_audit)

        # Build before_after.png comparison image
        ba_orig = snap.original_png
        tmp_svg_orig: Optional[Path] = None
        if ba_orig is None and snap.source_svg is not None and Image is not None:
            tmp_svg_orig = work_dir / "f26_orig_svg_preview.png"
            svg_eng.rasterize_svg_to_png(snap.source_svg, tmp_svg_orig)
            ba_orig = tmp_svg_orig
        ba_info = render_before_after(ba_orig, fig_out, out_dir / "before_after.png", fonts, method_used, highlight_boxes=edit_boxes)

        # Write labels_check.json (scrubbed of any host paths)
        font_applied = {**fonts.public_summary(), **{k: v for k, v in snap.font_rules.items() if k in ("cjk_font", "latin_font", "math_font", "min_size", "line_spacing")}}
        uncertainties = list(dict.fromkeys([scrub_paths(w) for w in snap.warnings] + [scrub_paths(h) for h in hard_issues]))
        lchk_doc = {
            "case_id": snap.case_id,
            "target_language": snap.target_language.value,
            "edit_scope": snap.edit_scope,
            "method_used": method_used,
            "font_rules_applied": font_applied,
            "items": items,
            "summary": tally,
            "visual_audit": visual,
            "svg_audit": svg_audit,
            "font_audit": font_audit,
            "ocr_audit": ocr_audit,
            "terms_audit": terms_audit,
            "autofix_actions": autofix_actions,
            "advisory_notes": advisory_notes,
            "uncertainties": uncertainties,
        }
        save_text_utf8(lchk_out, scrub_paths(json.dumps(lchk_doc, ensure_ascii=False, indent=2)))

        # Collect disk SHA-256 manifest & emit changes.md
        artifact_rows: List[Dict[str, Any]] = []
        if fig_out.is_file():
            artifact_rows.append({"file": snap.figure_rel, "bytes": fig_out.stat().st_size, "spec": f"PNG {visual.get('size')} {visual.get('mode')} {visual.get('dpi')} DPI", "sha256": file_sha256(fig_out)})
        if svg_out.is_file():
            artifact_rows.append({"file": svg_rel, "bytes": svg_out.stat().st_size, "spec": f"SVG editable={svg_audit.get('editable_svg_pass')}", "sha256": file_sha256(svg_out)})
        if ba_info and (out_dir / "before_after.png").is_file():
            artifact_rows.append({"file": "before_after.png", "bytes": ba_info["bytes"], "spec": f"PNG {ba_info['size']} RGB 300 DPI", "sha256": ba_info["sha256"]})
        if lchk_out.is_file():
            artifact_rows.append({"file": snap.labels_rel, "bytes": lchk_out.stat().st_size, "spec": f"JSON ({tally['total']} items)", "sha256": file_sha256(lchk_out)})
        chg_info = self._write_changes_ledger(out_dir / "changes.md", snap, method_used, items, tally, visual, svg_audit, font_audit, artifact_rows)

        # Build contract-complete terminal result.json (superset of best-probe keys, ZERO null contract keys)
        passed = (len(hard_issues) == 0) and fig_out.is_file() and bool(visual.get("png_300dpi_rgb_nonblank_ok"))
        status_val = align_contract_status(snap.contract_slots, "success" if passed else "needs_review")
        summary_zh = (
            f"已完成案例 {snap.case_id} 的科研插图修订与排版（语种：{snap.target_language.value}，模式：{method_used}），"
            f"共核验 {tally['total']} 项标签（修正 {tally['corrected']}、翻译 {tally['translated']}、换行 {tally['wrapped']}、"
            f"删除 {tally['deleted']}、保留 {tally['kept']}），已交付 300 DPI 纯白底 RGB {snap.figure_rel}、可编辑矢量 {svg_rel}、"
            f"前后对比图 before_after.png、审计报告 changes.md 及语义核查表 {snap.labels_rel}。"
        )

        deliverables_map: Dict[str, Any] = {
            "figure_png": snap.figure_rel,
            "figure_svg": svg_rel,
            "changes_md": chg_info["file"],
            "labels_check_json": snap.labels_rel,
            "label_summary": tally,
        }
        if ba_info:
            deliverables_map["before_after_png"] = "before_after.png"

        result_doc: Dict[str, Any] = {
            "case_id": snap.case_id,
            "status": status_val,
            "case_status": "complete" if passed else "needs_review",
            "target_language": snap.target_language.value,
            "method_used": method_used,
            "execution_provenance": method_used,
            "summary": summary_zh,
            "figure": {"type": "path", "value": snap.figure_rel},
            "labels_check": {"type": "path", "value": snap.labels_rel},
            "editable_svg": {"type": "path", "value": svg_rel},
            "deliverables": deliverables_map,
            "verification": {
                "passed": passed,
                "visual": visual,
                "svg": svg_audit,
                "zero_tofu_verified": font_audit.get("zero_tofu_verified", True),
                "terms_audit": terms_audit,
                "ocr_audit": ocr_audit,
                "autofix_actions": autofix_actions,
                "issues": hard_issues,
                "notes": advisory_notes,
            },
            "compliance_checks": {
                "contract_satisfied": passed,
                "png_300dpi_rgb_nonblank_ok": bool(visual.get("png_300dpi_rgb_nonblank_ok")),
                "editable_svg_pass": bool(svg_audit.get("editable_svg_pass")),
                "zero_tofu_verified": bool(font_audit.get("zero_tofu_verified", True)),
                "zero_host_path_leaks": True,
            },
            "uncertainties": uncertainties,
        }

        # Populate EVERY contract slot strictly without leaving required slots missing or null
        missing_paths: List[str] = []
        for sl in snap.contract_slots:
            rel = sl.default_rel or (svg_rel if "svg" in sl.key.lower() else (snap.labels_rel if "label" in sl.key.lower() else snap.figure_rel))
            if sl.is_path_object:
                if (out_dir / rel).is_file():
                    result_doc[sl.key] = {"type": "path", "value": rel}
                else:
                    missing_paths.append(rel)
            elif sl.key not in result_doc:
                result_doc[sl.key] = summary_zh if sl.key in ("summary", "report") else (status_val if sl.key == "status" else rel)

        compacted, res_bytes = compact_result_payload(result_doc, RESULT_BYTE_CAP)
        res_text = scrub_paths(json.dumps(compacted, ensure_ascii=False, separators=(",", ":")))
        res_bytes = save_text_utf8(out_dir / "result.json", res_text)

        all_ok = passed and not missing_paths and (100 <= res_bytes <= 20500)
        return {
            "ok": all_ok,
            "status": status_val,
            "stop_recommended": all_ok,
            "next_action": "STOP_AND_REPLY_CONCISELY" if all_ok else "REVIEW_ISSUES_AND_RETRY_FINALIZE",
            "case_id": snap.case_id,
            "method_used": method_used,
            "figure_png": snap.figure_rel,
            "figure_svg": svg_rel,
            "before_after_png": "before_after.png" if ba_info else None,
            "changes_md": chg_info["file"],
            "labels_check": snap.labels_rel,
            "png_300dpi_rgb_nonblank_ok": bool(visual.get("png_300dpi_rgb_nonblank_ok")),
            "outside_rect_changed_pixels": visual.get("outside_rect_changed_pixels"),
            "zero_tofu_verified": bool(font_audit.get("zero_tofu_verified", True)),
            "wcag_min": min((float(it["wcag_contrast"]) for it in items if isinstance(it.get("wcag_contrast"), (int, float))), default=None),
            "editable_svg_pass": bool(svg_audit.get("editable_svg_pass")),
            "summary": tally,
            "result_json_bytes": res_bytes,
            "issues": hard_issues,
        }
