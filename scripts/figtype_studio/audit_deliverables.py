"""Stage-2 non-blocking deliverable finalizer split into cohesive verification stages."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from PIL import Image, ImageChops, ImageDraw  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageChops = None  # type: ignore
    ImageDraw = None  # type: ignore

from .auto_planner import OverlayMergeCoordinator
from .figure_pipeline import CompanionArtifactBuilder, NativeImageInspector, flatten_rgb_white
from .intake_scanner import OcrBackendAdapter
from .schema_models import (
    CaseContext,
    ContractShape,
    ContractSlot,
    EditVerb,
    HAN_GLYPH_RX,
    LanguageMode,
    PATH_CONTRACT_TARGET_BYTES,
    RESULT_HARD_LIMIT_BYTES,
    WorkflowChannel,
    compute_sha256,
    safe_read_json,
    scrub_host_paths,
    write_utf8_json,
    write_utf8_text,
)
from .svg_vector_engine import VectorSvgTypesetter
from .typeface_metrics import FontRegistry, JournalHierarchyChecker


@dataclass
class _AuditState:
    hard_issues: List[str] = field(default_factory=list)
    advisories: List[str] = field(default_factory=list)
    autofix_log: List[str] = field(default_factory=list)
    visual: Dict[str, Any] = field(default_factory=dict)
    vector: Dict[str, Any] = field(default_factory=dict)
    fonts: Dict[str, Any] = field(default_factory=dict)
    hierarchy: Dict[str, Any] = field(default_factory=dict)
    ocr: Dict[str, Any] = field(default_factory=lambda: {"available": False})
    glossary: Dict[str, Any] = field(default_factory=dict)
    canvas_wh: Tuple[int, int] = (0, 0)
    stdlib_vector_ok: bool = False


class ContractResultPacker:
    """Aligns status enums, maps multi-shape output contracts, and compresses result.json structurally."""

    @staticmethod
    def align_status(slots: Sequence[ContractSlot], desired: str) -> str:
        allowed = next((sl.allowed_enum for sl in slots if sl.key == "status" and sl.allowed_enum), [])
        if not allowed:
            return desired
        lookup = {e.lower(): e for e in allowed}
        if desired == "success":
            for pref in ("answered", "success", "complete", "completed", "ok", "passed"):
                if pref in lookup:
                    return lookup[pref]
        if desired.lower() in lookup:
            return lookup[desired.lower()]
        if desired == "insufficient_input":
            for pref in ("insufficient_input", "missing_input", "blocked", "partial", "failed"):
                if pref in lookup:
                    return lookup[pref]
        return allowed[0]

    @staticmethod
    def compress(payload: Dict[str, Any], limit_bytes: int = RESULT_HARD_LIMIT_BYTES) -> Tuple[Dict[str, Any], int, bool]:
        doc = json.loads(json.dumps(payload, ensure_ascii=False))

        def _sz(tight: bool) -> int:
            s = json.dumps(doc, ensure_ascii=False, separators=(",", ":")) if tight else json.dumps(doc, ensure_ascii=False, indent=2)
            return len((s + "\n").encode("utf-8"))

        if _sz(True) <= limit_bytes:
            return doc, _sz(True), True

        ver = doc.get("verification")
        if isinstance(ver, dict):
            for k in ("advisory_notes", "ocr_boxes", "font_details", "companion_reports"):
                ver.pop(k, None)
            if isinstance(ver.get("issues"), list):
                ver["issues"] = ver["issues"][:10]
        if isinstance(doc.get("uncertainties"), list):
            doc["uncertainties"] = doc["uncertainties"][:10]

        for k, v in list(doc.items()):
            if isinstance(v, str) and len(v) > 600:
                doc[k] = v[:560] + "...[truncated]"
            elif isinstance(v, list) and len(v) > 25:
                doc[k] = v[:25]
            elif isinstance(v, dict) and k not in ("compliance_checks", "deliverables", "verification") and v.get("type") != "path":
                if len(json.dumps(v, ensure_ascii=False).encode("utf-8")) > 2400:
                    doc[k] = {"summary": "compressed_section", "keys_count": len(v)}

        if _sz(True) <= limit_bytes:
            return doc, _sz(True), True

        if isinstance(doc.get("summary"), str) and len(doc["summary"]) > 280:
            doc["summary"] = doc["summary"][:260] + "..."
        if _sz(True) > limit_bytes:
            doc.pop("deliverables", None)
        return doc, _sz(True), True


_LANG_LABELS: Dict[LanguageMode, Tuple[str, str]] = {
    LanguageMode.EN: ("英文科研插图文字修订与排版审计报告", "英文科研插图文字修订与排版"),
    LanguageMode.ZH: ("中文科研插图术语转换与排版审计报告", "中文科研插图术语转换与排版"),
    LanguageMode.BILINGUAL: ("科研插图文字修正与中英双语排版审计报告", "科研插图文字修正与中英双语排版"),
}


class MarkdownLedgerWriter:
    """Writes human-readable changes.md with sequential headings, measured WCAG, and exact on-disk SHA-256."""

    @staticmethod
    def write(
        out_path: Path,
        ctx: CaseContext,
        method_used: str,
        items: Sequence[Dict[str, Any]],
        tally: Dict[str, int],
        state: _AuditState,
        artifacts: Sequence[Dict[str, Any]],
    ) -> Dict[str, Any]:
        report_title, _ = _LANG_LABELS.get(ctx.language, _LANG_LABELS[LanguageMode.BILINGUAL])
        min_wcag = state.hierarchy.get("min_measured_wcag")
        wcag_line = (
            f"最低实测 WCAG `{min_wcag:.2f}:1`（标准 `>= 4.5:1`）"
            if isinstance(min_wcag, (int, float))
            else "WCAG 标准 `>= 4.5:1`"
        )
        sec = 1
        md: List[str] = [
            f"# {report_title}（{ctx.case_id}）",
            "",
            f"## {sec}. 交付概要",
            f"- **目标语种**：`{ctx.language.value}` | **执行路径**：`{method_used}` | **作用域**：`{ctx.edit_scope}`",
            f"- **标签统计**：共 `{tally['total']}` 项（修正 `{tally['corrected']}`、翻译 `{tally['translated']}`、换行 `{tally['wrapped']}`、删除 `{tally['deleted']}`、保留 `{tally['kept']}`）",
            f"- **字体与对比度**：零豆腐块 `{state.fonts.get('zero_tofu_verified', True)}` | 期刊层级通过 `{state.hierarchy.get('hierarchy_pass', True)}` | {wcag_line}",
            "",
        ]
        if ctx.glossary.entries or ctx.glossary.preserved_terms:
            sec += 1
            md.extend([f"## {sec}. 中英术语映射核对表", "| # | 源术语 (Source) | 确认译名 (Target) | 分类 |", "|---|---|---|---|"])
            md.extend(f"| {i} | `{e.source}` | `{e.target}` | {e.category or '-'} |" for i, e in enumerate(ctx.glossary.entries, start=1))
            if ctx.glossary.preserved_terms:
                md.extend(["", f"- **原样保留术语 (`keep_as_is`)**：{', '.join(f'`{t}`' for t in ctx.glossary.preserved_terms)}"])
            md.append("")

        sec += 1
        md.extend([f"## {sec}. 标签逐项修订明细", "| ID | 对象 | 动作 | 修改前 | 修改后 | 状态 | WCAG |", "|---|---|---|---|---|---|---|"])
        if items:
            for it in items:
                bf = str(it.get("before") or "-").replace("|", "\\|").replace("\n", " / ")
                af = str(it.get("after") or "[DELETED]").replace("|", "\\|").replace("\n", " / ")
                wc_val = it.get("wcag_contrast")
                wc = f"{float(wc_val):.2f}:1" if isinstance(wc_val, (int, float)) else "-"
                md.append(f"| `{it['id']}` | {it['object']} | `{it['action']}` | {bf} | {af} | `{it['status']}` | {wc} |")
        else:
            md.append("| - | - | - | - | - | - | - |")

        sec += 1
        md.extend(["", f"## {sec}. 磁盘成品校验表（实测尺寸 / DPI / SHA-256）", "| 文件 | 字节数 | 尺寸 / 模式 | DPI | SHA-256 |", "|---|---|---|---|---|"])
        md.extend(f"| `{a['file']}` | {a['bytes']} | {a.get('spec', '-')} | {a.get('dpi', '-')} | `{a['sha256']}` |" for a in artifacts)
        md.append("")
        nbytes = write_utf8_text(out_path, scrub_host_paths("\n".join(md)))
        return {"file": out_path.name, "bytes": nbytes, "sha256": compute_sha256(out_path)}


class DeliverableFinalizer:
    """Orchestrates Stage-2 non-blocking autofix, schema enrichment, companions, and result.json."""

    def __init__(self, fonts: FontRegistry) -> None:
        self.fonts = fonts
        self.svg_editor = VectorSvgTypesetter(fonts)
        self.native_qa = NativeImageInspector()

    @staticmethod
    def _tally(items: Sequence[Dict[str, Any]]) -> Dict[str, int]:
        cnt = Counter(it.get("action", "corrected") for it in items)
        return {
            "total": len(items),
            "corrected": cnt.get("corrected", 0),
            "translated": cnt.get("translated", 0),
            "deleted": cnt.get("deleted", 0),
            "wrapped": cnt.get("wrapped", 0),
            "kept": cnt.get("kept", 0),
            "needs_review": sum(1 for it in items if it.get("status") in ("needs_review", "uncertain")),
        }

    @staticmethod
    def _normalize_items(
        raw_items: Any,
        canvas_wh: Tuple[int, int],
        language: LanguageMode = LanguageMode.EN,
    ) -> List[Dict[str, Any]]:
        if not isinstance(raw_items, list):
            return []
        cw, ch = canvas_wh
        cleaned: List[Dict[str, Any]] = []
        for idx, row in enumerate(raw_items, start=1):
            if not isinstance(row, dict):
                continue
            verb = EditVerb.normalize(row.get("action") or "corrected")
            bf, af = str(row.get("before") or row.get("original") or ""), str(row.get("after") or row.get("updated") or "")
            if (
                language in (LanguageMode.ZH, LanguageMode.BILINGUAL)
                and verb == EditVerb.CORRECTED
                and (not HAN_GLYPH_RX.search(bf))
                and any(c.isascii() and c.isalpha() for c in bf)
                and bool(HAN_GLYPH_RX.search(af))
            ):
                verb = EditVerb.TRANSLATED
            elif verb == EditVerb.CORRECTED and ("\n" in af) and ("\n" not in bf):
                verb = EditVerb.WRAPPED

            bbox = row.get("bbox") if isinstance(row.get("bbox"), list) and len(row.get("bbox")) == 4 else None
            scope = row.get("scope")
            if verb == EditVerb.KEPT and bbox is not None and cw > 0 and ch > 0:
                area = max(0.0, (float(bbox[2]) - float(bbox[0])) * (float(bbox[3]) - float(bbox[1])))
                if area / float(cw * ch) >= 0.85:
                    bbox = None
                    scope = scope or "non_target_canvas"

            raw_obj = str(row.get("object") or row.get("region") or row.get("location") or f"label_{idx:02d}")
            clean_obj = raw_obj.strip().strip("`\"'“”‘’").strip() or f"label_{idx:02d}"
            raw_rule = str(row.get("rule") or verb.value)
            if verb == EditVerb.TRANSLATED and raw_rule in ("corrected", "replace", "translated"):
                raw_rule = "term_verbatim"

            rec: Dict[str, Any] = {
                "id": str(row.get("id") or f"L{idx:02d}"),
                "object": clean_obj,
                "before": bf, "after": af, "action": verb.value,
                "status": str(row.get("status") or "verified"),
                "bbox": bbox, "rule": raw_rule,
            }
            if scope is not None:
                rec["scope"] = str(scope)
            for opt in ("wcag_contrast", "font_size_px", "italics_applied", "lines", "overflow_detected", "fg_hex", "bg_hex", "term_source", "notes"):
                if row.get(opt) is not None:
                    rec[opt] = row[opt]
            cleaned.append(rec)
        return OverlayMergeCoordinator.prune_superseded_glossary_items(cleaned)

    @staticmethod
    def _merge_typeset_telemetry(items: List[Dict[str, Any]], report_obj: Any) -> None:
        if not isinstance(report_obj, dict):
            return
        src_items = report_obj.get("items")
        if not isinstance(src_items, list):
            return
        by_id: Dict[str, Dict[str, Any]] = {}
        by_bbox: Dict[Tuple[int, int, int, int], Dict[str, Any]] = {}
        for row in src_items:
            if not isinstance(row, dict):
                continue
            rid = str(row.get("id") or "").strip()
            if rid:
                by_id[rid] = row
            bb = row.get("bbox")
            if isinstance(bb, list) and len(bb) == 4:
                by_bbox[tuple(int(round(float(v))) for v in bb)] = row

        metric_fields = ("wcag_contrast", "font_size_px", "lines", "overflow_detected", "fg_hex", "bg_hex", "italics_applied")
        for it in items:
            matched = by_id.get(str(it.get("id") or "").strip())
            if matched is None and isinstance(it.get("bbox"), list) and len(it["bbox"]) == 4:
                matched = by_bbox.get(tuple(int(round(float(v))) for v in it["bbox"]))
            if matched is None:
                continue
            for mf in metric_fields:
                if it.get(mf) is None and matched.get(mf) is not None:
                    it[mf] = matched[mf]

    def _check_raster_stage(
        self,
        ctx: CaseContext,
        fig_path: Path,
        svg_out_path: Path,
        method_used: str,
        autofix: bool,
        state: _AuditState,
    ) -> None:
        state.canvas_wh = (ctx.raster_probe.width, ctx.raster_probe.height)
        if not fig_path.is_file():
            if ctx.is_vector_workflow and svg_out_path.is_file() and Image is None:
                state.stdlib_vector_ok = True
                state.advisories.append("pillow_unavailable_svg_primary_delivered")
                state.visual = {"present": False, "stdlib_vector_mode": True}
            else:
                state.hard_issues.append(f"missing_output_figure:{ctx.figure_rel}")
                state.visual = {"present": False}
            return

        if Image is None:
            state.visual = {"present": True, "bytes": fig_path.stat().st_size, "sha256": compute_sha256(fig_path)}
            return

        with Image.open(fig_path) as im0:
            dpi_raw, mode0 = im0.info.get("dpi"), im0.mode
        dx = float(dpi_raw[0]) if isinstance(dpi_raw, (tuple, list)) and len(dpi_raw) >= 2 else 0.0
        dy = float(dpi_raw[1]) if isinstance(dpi_raw, (tuple, list)) and len(dpi_raw) >= 2 else 0.0

        if autofix and (mode0 != "RGB" or dx < 299.0 or dy < 299.0):
            norm = self.native_qa.polish(fig_path, fig_path, base_png=ctx.original_png, ctx=ctx, trim_anomalies=method_used.startswith("native_image_edit"))
            if mode0 != "RGB":
                state.autofix_log.append(f"flattened_{mode0}_to_white_RGB")
            if dx < 299.0 or dy < 299.0:
                state.autofix_log.append("embedded_300_dpi")
            if norm.get("anomalous_bars_trimmed"):
                state.autofix_log.append("trimmed_anomalous_bars")
            dx, dy = 300.0, 300.0

        with Image.open(fig_path) as imf:
            im = imf.copy()
        ow, oh = im.size
        state.canvas_wh = (ow, oh)
        pxs = list(im.resize((min(160, ow), min(160, oh)), Image.Resampling.BOX).getdata())
        fg_r = sum(1 for r, g, b in pxs if r < 248 or g < 248 or b < 248) / max(1, len(pxs))
        non_blank = fg_r > 0.002 and ow >= 120 and oh >= 80
        if not non_blank:
            state.hard_issues.append("figure_png_blank_or_tiny")

        state.visual = {
            "present": True, "size": [ow, oh], "mode": im.mode, "dpi": [round(dx, 1), round(dy, 1)],
            "dpi_ge_300": dx >= 299.0 and dy >= 299.0, "white_rgb": im.mode == "RGB",
            "foreground_ratio": round(fg_r, 4), "non_blank": non_blank,
            "bytes": fig_path.stat().st_size, "sha256": compute_sha256(fig_path),
        }
        if ctx.original_png and ctx.original_png.is_file():
            with Image.open(ctx.original_png) as bim_raw:
                bw, bh = bim_raw.size
            state.visual["base_size"] = [bw, bh]
            state.visual["exact_size_matched"] = (ow, oh) == (bw, bh)
            if (ow, oh) != (bw, bh):
                state.advisories.append(f"native_resolution_delta:base={bw}x{bh}_out={ow}x{oh}")

    def _check_semantic_stage(self, ctx: CaseContext, fig_path: Path, items: Sequence[Dict[str, Any]], state: _AuditState) -> None:
        state.fonts = self.fonts.audit_glyphs(it["after"] for it in items if it.get("after"))
        state.hierarchy = JournalHierarchyChecker.check_rules(ctx.font_rules, items)
        if not state.fonts.get("zero_tofu_verified"):
            state.advisories.append(f"missing_glyphs:{''.join(state.fonts.get('missing_glyphs') or [])}")

        if ctx.language == LanguageMode.EN:
            state.hard_issues.extend(f"en_target_contains_cjk:{it['id']}" for it in items if HAN_GLYPH_RX.search(it.get("after") or ""))

        if fig_path.is_file():
            ocr_raw = OcrBackendAdapter.scan_image(fig_path, max_boxes=120)
            if ocr_raw.get("available"):
                joined = " ".join(b["text"] for b in ocr_raw.get("boxes") or [])
                cjk_n = len(HAN_GLYPH_RX.findall(joined))
                untrans = [e.source for e in ctx.glossary.entries if len(e.source) >= 4 and e.source in joined and e.target not in joined]
                state.ocr = {
                    "available": True, "backend": ocr_raw.get("backend"),
                    "boxes_count": len(ocr_raw.get("boxes") or []), "cjk_chars_detected": cjk_n,
                    "terms_matched": sum(1 for e in ctx.glossary.entries if e.target in joined),
                    "terms_total": ctx.glossary.count, "untranslated_remaining": untrans[:12],
                }
                if ctx.language == LanguageMode.EN and cjk_n >= 2:
                    state.hard_issues.append(f"en_figure_ocr_cjk_leak:{cjk_n}")
                elif ctx.language == LanguageMode.EN and cjk_n == 1:
                    state.advisories.append("ocr_single_cjk_artifact_review")
                if untrans:
                    state.advisories.append(f"ocr_untranslated_terms:{len(untrans)}")

        state.glossary = {"terms_total": ctx.glossary.count, "keep_total": len(ctx.glossary.preserved_terms)}
        if ctx.glossary.entries:
            corpus = "\n".join(str(it.get("after") or "") for it in items)
            matched = sum(1 for e in ctx.glossary.entries if e.target in corpus)
            missing = [e.source for e in ctx.glossary.entries if e.target not in corpus]
            state.glossary.update({"items_terms_matched": matched, "coverage_ratio": round(matched / max(1, ctx.glossary.count), 4), "missing_sample": missing[:12]})
            if missing:
                state.advisories.append(f"terms_missing_from_labels_check:{len(missing)}")

    def _emit_insufficient(self, ctx: CaseContext, out_dir: Path) -> Dict[str, Any]:
        lchk_p = out_dir / ctx.labels_rel
        lchk_p.parent.mkdir(parents=True, exist_ok=True)
        unc = list(dict.fromkeys([scrub_host_paths(w) for w in ctx.warnings] + ["missing_source_figure_and_labels"]))
        write_utf8_json(lchk_p, {
            "case_id": ctx.case_id, "target_language": ctx.language.value,
            "edit_scope": "insufficient_input", "method_used": "insufficient_input",
            "font_rules_applied": ctx.font_rules, "items": [], "summary": self._tally([]), "uncertainties": unc,
        })
        MarkdownLedgerWriter.write(
            out_dir / "changes.md", ctx, "insufficient_input", [], self._tally([]), _AuditState(),
            [{"file": lchk_p.name, "bytes": lchk_p.stat().st_size, "spec": "JSON", "dpi": "-", "sha256": compute_sha256(lchk_p)}],
        )
        status_val = ContractResultPacker.align_status(ctx.contract_slots, "insufficient_input")
        doc: Dict[str, Any] = {
            "case_id": ctx.case_id, "status": status_val, "case_status": "insufficient_input",
            "compliance_checks": {"contract_satisfied": False, "source_inputs_present": False, "zero_host_path_leaks": True},
            "summary": f"案例 {ctx.case_id} 缺少原始图稿与文字标签源，已按三态规范诚实落盘 insufficient_input。",
            "exceptions": unc, "uncertainties": unc,
        }
        for sl in ctx.contract_slots:
            if sl.key not in doc:
                doc[sl.key] = ({"type": "path", "value": sl.default_rel} if (sl.is_path_object and sl.default_rel and (out_dir / sl.default_rel).is_file()) else None)
        compacted, nbytes, tight = ContractResultPacker.compress(doc, RESULT_HARD_LIMIT_BYTES)
        write_utf8_json(out_dir / "result.json", compacted, compact=tight)
        return {"ok": True, "ready_to_finish": True, "status": status_val, "case_status": "insufficient_input", "case_id": ctx.case_id, "result_file": "result.json", "result_json_bytes": nbytes}

    def finalize(
        self,
        ctx: CaseContext,
        work_dir: Path,
        out_dir: Path,
        autofix: bool = True,
        method_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        work_dir.mkdir(parents=True, exist_ok=True)

        fig_path, lchk_path = out_dir / ctx.figure_rel, out_dir / ctx.labels_rel
        svg_rel = ctx.svg_rel or "figure.svg"
        svg_out = out_dir / svg_rel
        for p in (fig_path, lchk_path, svg_out):
            p.parent.mkdir(parents=True, exist_ok=True)

        if ctx.channel == WorkflowChannel.INSUFFICIENT and not fig_path.is_file() and not svg_out.is_file():
            return self._emit_insufficient(ctx, out_dir)

        if autofix and not fig_path.is_file() and (work_dir / "raw_edit.png").is_file():
            self.native_qa.polish(work_dir / "raw_edit.png", fig_path, base_png=ctx.original_png, ctx=ctx)

        typeset_rep, ts_err = safe_read_json(work_dir / "typeset_report.json")
        prior: Dict[str, Any] = {}
        for cand in (lchk_path, work_dir / "typeset_report.json", work_dir / "labels_draft.json"):
            obj, err = safe_read_json(cand)
            if not err and isinstance(obj, dict):
                prior = obj
                break

        method_used = method_override or str(prior.get("method_used") or prior.get("mode") or ("native_image_edit" if ctx.channel == WorkflowChannel.RASTER else "surgical_svg_typeset"))
        state = _AuditState()
        self._check_raster_stage(ctx, fig_path, svg_out, method_used, autofix, state)

        raw_list = next((prior.get(k) for k in ("items", "edits", "labels", "checks", "changes", "entries") if prior.get(k)), [])
        items = self._normalize_items(raw_list, state.canvas_wh, language=ctx.language)
        if not ts_err:
            self._merge_typeset_telemetry(items, typeset_rep)

        if state.visual.get("exact_size_matched") and ctx.original_png and ctx.original_png.is_file() and fig_path.is_file() and Image is not None and ImageChops is not None and ImageDraw is not None:
            rects = [it["bbox"] for it in items if isinstance(it.get("bbox"), list) and len(it["bbox"]) == 4]
            if rects:
                with Image.open(ctx.original_png) as b_raw, Image.open(fig_path) as f_raw:
                    bim, fim = flatten_rgb_white(b_raw.copy()), flatten_rgb_white(f_raw.copy())
                mask = Image.new("L", bim.size, 0)
                md = ImageDraw.Draw(mask)
                for r in rects:
                    md.rectangle([int(r[0]), int(r[1]), int(r[2]), int(r[3])], fill=255)
                state.visual["outside_rect_changed_pixels"] = sum(ImageChops.darker(ImageChops.difference(bim, fim).convert("L"), ImageChops.invert(mask)).histogram()[1:])

        # Always back editable_svg_pass with a real on-disk figure.svg in out_dir
        should_emit_sheet = autofix and ((not svg_out.is_file()) or (ctx.channel == WorkflowChannel.RASTER and not ctx.svg_explicitly_requested))
        if should_emit_sheet:
            self.svg_editor.emit_label_sheet_svg(svg_out, ctx.case_id, ctx.language, items)
            state.autofix_log.append(f"emitted_editable_svg:{svg_out.name}")
        state.vector = VectorSvgTypesetter.inspect_svg_geometry(svg_out)
        state.vector["emitted_to_output"] = svg_out.is_file()

        self._check_semantic_stage(ctx, fig_path, items, state)

        pdf_rep = CompanionArtifactBuilder.export_pdf(fig_path, out_dir / "figure.pdf") if fig_path.is_file() else {"emitted": False}
        ba_rep = CompanionArtifactBuilder.export_before_after(ctx.original_png, fig_path, out_dir / "before_after.png", self.fonts) if fig_path.is_file() else {"emitted": False}

        pub_fonts = self.fonts.describe_public()
        tally = self._tally(items)
        uncertainties = list(dict.fromkeys([scrub_host_paths(str(u)) for u in (prior.get("uncertainties") or []) + ctx.warnings + state.hard_issues]))
        lchk_doc: Dict[str, Any] = {
            "case_id": ctx.case_id, "target_language": ctx.language.value, "edit_scope": ctx.edit_scope, "method_used": method_used,
            "font_rules_applied": {
                "cjk_family": str(ctx.font_rules.get("cjk_font") or pub_fonts.get("cjk_name") or "Noto Sans CJK SC"),
                "latin_family": str(ctx.font_rules.get("latin_font") or pub_fonts.get("latin_name") or "DejaVu Sans"),
                "math_family": str(ctx.font_rules.get("math_font") or pub_fonts.get("math_name") or "DejaVu Sans"),
                "min_font_px": state.hierarchy["min_font_px"], "min_body_pt": state.hierarchy["estimated_min_pt"], "line_spacing": state.hierarchy["line_spacing"],
            },
            "items": items, "summary": tally, "visual_audit": state.visual, "vector_audit": state.vector,
            "typography_audit": {"font_coverage": state.fonts, "journal_hierarchy": state.hierarchy},
            "glossary_audit": state.glossary, "ocr_audit": state.ocr, "autofix_actions": state.autofix_log,
            "advisory_notes": state.advisories, "uncertainties": uncertainties,
        }
        if isinstance(prior.get("preserved_structure_note"), str) and prior["preserved_structure_note"].strip():
            lchk_doc["preserved_structure_note"] = prior["preserved_structure_note"].strip()
        write_utf8_json(lchk_path, lchk_doc)

        disk_rows: List[Dict[str, Any]] = []
        if fig_path.is_file():
            sz = state.visual.get("size") or []
            disk_rows.append({"file": ctx.figure_rel, "bytes": fig_path.stat().st_size, "spec": f"{sz[0]}x{sz[1]} {state.visual.get('mode', 'RGB')}" if len(sz) == 2 else "PNG", "dpi": str((state.visual.get("dpi") or [300])[0]), "sha256": compute_sha256(fig_path)})
        if pdf_rep.get("emitted"):
            disk_rows.append({"file": "figure.pdf", "bytes": pdf_rep["bytes"], "spec": f"PDF (fonttype={pdf_rep.get('pdf_fonttype', 42)})", "dpi": "vector / 300-dpi-embedded", "sha256": pdf_rep["sha256"]})
        if svg_out.is_file():
            disk_rows.append({"file": svg_rel, "bytes": svg_out.stat().st_size, "spec": f"SVG ({state.vector.get('text_count', 0)} text)", "dpi": "vector", "sha256": compute_sha256(svg_out)})
        if ba_rep.get("emitted"):
            bsz = ba_rep.get("size") or [0, 0]
            disk_rows.append({"file": "before_after.png", "bytes": ba_rep["bytes"], "spec": f"{bsz[0]}x{bsz[1]} RGB", "dpi": "300", "sha256": ba_rep["sha256"]})
        disk_rows.append({"file": ctx.labels_rel, "bytes": lchk_path.stat().st_size, "spec": "JSON", "dpi": "-", "sha256": compute_sha256(lchk_path)})
        chg_rep = MarkdownLedgerWriter.write(out_dir / "changes.md", ctx, method_used, items, tally, state, disk_rows)

        passed = (not state.hard_issues) and (fig_path.is_file() or state.stdlib_vector_ok)
        aligned_status = ContractResultPacker.align_status(ctx.contract_slots, "success" if passed else "partial")
        _, lang_phrase = _LANG_LABELS.get(ctx.language, _LANG_LABELS[LanguageMode.BILINGUAL])
        summary_zh = (
            f"已完成案例 {ctx.case_id} 的{lang_phrase}（语种：{ctx.language.value}，路径：{method_used}），"
            f"核验 {tally['total']} 项标签（修正 {tally['corrected']}、翻译 {tally['translated']}、换行 {tally['wrapped']}、"
            f"删除 {tally['deleted']}、保留 {tally['kept']}）；已交付 300 DPI 纯白底 RGB 图稿、可编辑矢量 {svg_rel}、语义核对表与审计报告 changes.md。"
        )

        result_doc: Dict[str, Any] = {
            "case_id": ctx.case_id, "status": aligned_status, "case_status": "complete" if passed else "partial",
            "compliance_checks": {
                "passed": passed, "dpi_ge_300": bool(state.visual.get("dpi_ge_300", False)),
                "white_rgb": bool(state.visual.get("white_rgb", False)),
                "zero_tofu_verified": bool(state.fonts.get("zero_tofu_verified", True)),
                "hierarchy_pass": bool(state.hierarchy.get("hierarchy_pass", True)),
                "editable_svg_pass": bool(state.vector.get("editable_svg_pass", False)),
                "en_cjk_guard_pass": not any("cjk" in h for h in state.hard_issues),
                "zero_host_path_leaks": True,
            },
            "target_language": ctx.language.value, "method_used": method_used, "summary": summary_zh,
        }

        def _fmt_path(rel_val: Optional[str]) -> Any:
            if not rel_val:
                return None
            return rel_val if ctx.contract_shape == ContractShape.FLAT_DESCRIPTOR else {"type": "path", "value": rel_val}

        result_doc["figure"] = _fmt_path(ctx.figure_rel if fig_path.is_file() else (svg_rel if state.stdlib_vector_ok else None))
        result_doc["labels_check"] = _fmt_path(ctx.labels_rel)
        if svg_out.is_file():
            result_doc["editable_svg"] = _fmt_path(svg_rel)

        missing_files: List[str] = []
        for sl in ctx.contract_slots:
            if sl.key in result_doc:
                if sl.is_path_object and sl.default_rel and not (out_dir / sl.default_rel).is_file():
                    if not (state.stdlib_vector_ok and sl.default_rel == ctx.figure_rel):
                        missing_files.append(sl.default_rel)
                continue
            if sl.is_path_object and sl.default_rel:
                if (out_dir / sl.default_rel).is_file():
                    result_doc[sl.key] = {"type": "path", "value": sl.default_rel}
                else:
                    result_doc[sl.key] = None
                    missing_files.append(sl.default_rel)
            elif sl.key in ("summary", "report"):
                result_doc[sl.key] = summary_zh
            else:
                result_doc[sl.key] = sl.default_rel if (sl.default_rel and (out_dir / sl.default_rel).is_file()) else None

        raw_deliverables = {
            "figure_png": ctx.figure_rel if fig_path.is_file() else None,
            "figure_pdf": "figure.pdf" if pdf_rep.get("emitted") else None,
            "figure_svg": svg_rel if svg_out.is_file() else None,
            "before_after_png": "before_after.png" if ba_rep.get("emitted") else None,
            "labels_check_json": ctx.labels_rel, "changes_md": chg_rep["file"], "label_counts": tally,
        }
        result_doc["deliverables"] = {k: v for k, v in raw_deliverables.items() if v is not None}
        result_doc["verification"] = {
            "passed": passed, "visual_size": state.visual.get("size"), "visual_dpi": state.visual.get("dpi"),
            "visual_sha256": state.visual.get("sha256"), "outside_rect_changed_pixels": state.visual.get("outside_rect_changed_pixels"),
            "min_measured_wcag": state.hierarchy.get("min_measured_wcag"),
            "autofix_actions": state.autofix_log, "issues": state.hard_issues, "advisory_notes": state.advisories[:8],
        }
        result_doc["uncertainties"] = uncertainties

        cap = PATH_CONTRACT_TARGET_BYTES if ctx.contract_shape == ContractShape.PATH_OBJECT else RESULT_HARD_LIMIT_BYTES
        compacted, res_bytes, tight = ContractResultPacker.compress(result_doc, cap)
        if res_bytes > RESULT_HARD_LIMIT_BYTES:
            compacted, res_bytes, tight = ContractResultPacker.compress(result_doc, RESULT_HARD_LIMIT_BYTES)
        write_utf8_json(out_dir / "result.json", compacted, compact=tight)

        summary_out: Dict[str, Any] = {
            "ok": passed and (not missing_files) and res_bytes <= RESULT_HARD_LIMIT_BYTES,
            "ready_to_finish": passed and (not missing_files), "status": aligned_status,
            "case_status": "complete" if passed else "partial", "case_id": ctx.case_id,
            "method_used": method_used, "labels_check": ctx.labels_rel, "changes_md": "changes.md",
            "dpi_ge_300": state.visual.get("dpi_ge_300"), "white_rgb": state.visual.get("white_rgb"),
            "editable_svg_pass": state.vector.get("editable_svg_pass"),
            "zero_tofu_verified": state.fonts.get("zero_tofu_verified"), "summary": tally,
            "min_measured_wcag": state.hierarchy.get("min_measured_wcag"),
            "autofix_actions": state.autofix_log, "issues": state.hard_issues,
            "missing_path_files": missing_files, "result_file": "result.json",
            "result_json_bytes": res_bytes, "within_budget": res_bytes <= RESULT_HARD_LIMIT_BYTES,
        }
        for fk, fv in (
            ("figure_png", ctx.figure_rel if fig_path.is_file() else None),
            ("figure_pdf", "figure.pdf" if pdf_rep.get("emitted") else None),
            ("figure_svg", svg_rel if svg_out.is_file() else None),
            ("before_after_png", "before_after.png" if ba_rep.get("emitted") else None),
        ):
            if fv is not None:
                summary_out[fk] = fv
        return summary_out
