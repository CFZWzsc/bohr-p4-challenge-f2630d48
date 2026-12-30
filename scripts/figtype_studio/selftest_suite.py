"""Modular 19-case verification suite for academic-figure-typesetter."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List

try:
    from PIL import Image, ImageDraw  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore

from . import audit_deliverables as _aud_mod
from . import figure_pipeline as _fig_mod
from . import svg_vector_engine as _svg_mod
from .audit_deliverables import DeliverableFinalizer
from .figure_pipeline import NativeImageInspector, RasterTypesetEngine, RegionCompositeLocker
from .intake_scanner import CaseIntakeEngine
from .schema_models import (
    LanguageMode,
    PATH_CONTRACT_TARGET_BYTES,
    RESULT_HARD_LIMIT_BYTES,
    RgbColor,
    WorkflowChannel,
    compute_sha256,
    is_valid_image_env_var,
    redact_secrets,
    write_utf8_json,
    write_utf8_text,
)
from .svg_vector_engine import VectorSvgTypesetter
from .typeface_metrics import FontRegistry, ScientificLineBreaker


class VerificationSuite:
    """Self-contained OOP test runner exercising every core typography, SVG, QA, and stress invariant."""

    def __init__(self, safe_runner: Callable[[Path, Path], int]) -> None:
        self.safe_runner = safe_runner
        self.intake = CaseIntakeEngine()
        self.fonts = FontRegistry({"cjk_font": "Noto Sans CJK SC", "latin_font": "DejaVu Sans"})
        self.raster = RasterTypesetEngine(self.fonts)
        self.svg_ts = VectorSvgTypesetter(self.fonts)
        self.polisher = NativeImageInspector()
        self.locker = RegionCompositeLocker()
        self.finalizer = DeliverableFinalizer(self.fonts)

    @staticmethod
    def _build_fixture_png(dst: Path) -> None:
        im = Image.new("RGB", (1360, 620), (255, 255, 255))
        dr = ImageDraw.Draw(im)
        for x in range(70, 470):
            sh = 228 + int(18 * (x - 70) / 400.0)
            dr.line([(x, 150), (x, 305)], fill=(sh, sh + 5, 250))
        dr.rectangle([70, 150, 470, 305], outline=(24, 72, 110), width=3)
        dr.rectangle([520, 150, 960, 305], fill=(232, 246, 238), outline=(16, 118, 96), width=3)
        dr.rectangle([1010, 150, 1300, 305], fill=(252, 244, 214), outline=(170, 128, 20), width=3)
        dr.text((115, 212), "MAPs Kinetics", fill=(20, 28, 40))
        dr.text((565, 212), "dG = -14.8, p=0.05, 85C", fill=(20, 28, 40))
        dr.text((1045, 212), "Cutoff > 50%", fill=(172, 24, 24))
        im.save(dst, format="PNG")

    def t01_zero_tofu_symbols(self, _: Path) -> Dict[str, Any]:
        cov = self.fonts.audit_glyphs(["钙钛矿 ΔG = -14.8 kJ·mol⁻¹ (85 °C, 10 μm, 1640 cm⁻¹)", "α β γ CO₂ R² = 0.992"])
        runs = self.fonts.split_runs("钙钛矿 ΔG (85 °C, cm⁻¹)")
        return {"pass": bool(cov["zero_tofu_verified"] and len(runs) >= 2), "missing": cov["missing_glyphs_count"]}

    def t02_decimal_unit_atomicity(self, _: Path) -> Dict[str, Any]:
        txt = "Perovskite tandem kinetics p = 0.05 at 85 °C and 1640 cm⁻¹ with 10 μm grain"
        lns = ScientificLineBreaker.wrap_text(txt, 24.0, lambda s: float(len(s)))
        ok = all(("0.05" in ln or ("0." not in ln and ".05" not in ln)) for ln in lns) and any("p = 0.05" in ln for ln in lns) and any("85 °C" in ln for ln in lns) and any("1640 cm⁻¹" in ln for ln in lns)
        return {"pass": ok, "lines": len(lns)}

    def t03_direct_wenyon_channel(self, root: Path) -> Dict[str, Any]:
        d = root / "direct"
        d.mkdir()
        self._build_fixture_png(d / "original.png")
        write_utf8_text(d / "task.md", "请将图中 MAPs 修正为 MMPs，并删除冗余阈值，严格保持全图英文，切勿译成中文。")
        ctx = self.intake.load(d)
        bp = self.intake.analyze_to_work(d, root / "w3", self.fonts.describe_public())
        return {"pass": ctx.channel == WorkflowChannel.RASTER and ctx.language == LanguageMode.EN and bp["ok"]}

    def t04_raster_typeset_drift_delete(self, root: Path) -> Dict[str, Any]:
        base = root / "direct" / "original.png"
        out = root / "o4" / "figure.png"
        ops = [
            {"id": "L01", "object": "header", "action": "replace", "rect": [55, 22, 760, 118], "before": "Long Title", "text": "Perovskite Photophysics Pipeline\nfor Tandem Carrier Kinetics", "align": "left", "bold": True, "font_size": 21, "color": "#141C28", "bg": "#FFFFFF"},
            {"id": "L02", "object": "left_box", "action": "replace", "rect": [90, 190, 445, 255], "before": "MAPs Kinetics", "text": "MMPs Kinetics", "bg": "auto", "color": "auto"},
            {"id": "L03", "object": "mid_box", "action": "replace", "rect": [540, 190, 940, 255], "before": "dG = -14.8, p=0.05, 85C", "text": "ΔG = -14.8, p = 0.05, 85 °C, 1640 cm⁻¹", "bg": "auto", "color": "auto", "font_size": 16},
            {"id": "L04", "object": "cutoff", "action": "delete", "rect": [1030, 190, 1280, 255], "before": "Cutoff > 50%", "bg": "auto"},
        ]
        rep = self.raster.render_plan(base, ops, out, {"min_size": 10, "line_spacing": 1.25})
        with Image.open(out) as im:
            stray = sum(1 for r, g, b in im.crop((1040, 196, 1270, 248)).getdata() if abs(r - 252) + abs(g - 244) + abs(b - 214) > 22)
            dpi, mode = im.info.get("dpi"), im.mode
        self._last_raster_items = rep["items"]
        self._last_raster_png = out
        return {"pass": rep["ok"] and rep["outside_rect_changed_pixels"] == 0 and stray == 0 and mode == "RGB" and dpi is not None and dpi[0] >= 299, "drift": rep["outside_rect_changed_pixels"], "stray": stray}

    def t05_baseline_sub_sup_separation(self, _: Path) -> Dict[str, Any]:
        probe = Image.new("RGB", (480, 140), (255, 255, 255))
        dr = ImageDraw.Draw(probe)
        for xp, ch in ((20, "O"), (120, "₂"), (220, "²"), (320, "°")):
            self.raster.draw_line(dr, (xp, 24), ch, 48, False, RgbColor(0, 0, 0))
        def _mean_y(box: tuple) -> float:
            sub = probe.crop(box).convert("L")
            ys = [y for y in range(sub.height) for x in range(sub.width) if sub.getpixel((x, y)) < 200]
            return sum(ys) / float(len(ys)) if ys else -1.0
        yo, ys, yp, yd = _mean_y((10, 0, 95, 140)), _mean_y((110, 0, 195, 140)), _mean_y((210, 0, 295, 140)), _mean_y((310, 0, 395, 140))
        return {"pass": yo > 0 and ys > yo + 4.0 and yp < yo - 4.0 and yd < yo - 4.0, "y_O": round(yo, 1), "y_sub": round(ys, 1), "y_sup": round(yp, 1)}

    def t06_dark_card_wcag_inpaint(self, root: Path) -> Dict[str, Any]:
        d = root / "dark"
        d.mkdir()
        im = Image.new("RGB", (580, 220), (255, 255, 255))
        dr = ImageDraw.Draw(im)
        dr.rectangle([36, 36, 544, 176], fill=(27, 79, 114), outline=(10, 28, 48), width=4)
        dr.text((110, 92), "MAPs Banner", fill=(255, 255, 255))
        im.save(d / "orig.png", format="PNG")
        rep = self.raster.render_plan(d / "orig.png", [{"id": "D1", "object": "banner", "action": "replace", "rect": [40, 62, 540, 152], "before": "MAPs Banner", "text": "MMPs Banner", "bg": "auto", "color": "auto"}], d / "out.png")
        it = (rep.get("items") or [{}])[0]
        return {"pass": rep["ok"] and it.get("fg_hex") == "#FFFFFF" and float(it.get("wcag_contrast") or 0) >= 4.5, "contrast": it.get("wcag_contrast")}

    def t07_polish_white_margin_and_dark_bar(self, root: Path) -> Dict[str, Any]:
        d = root / "polish"
        d.mkdir()
        base = root / "direct" / "original.png"
        with Image.open(base) as im0:
            im0.convert("RGBA").save(d / "rgba.png", format="PNG")
            lb = Image.new("RGB", (1360, 760), (0, 0, 0))
            lb.paste(im0.copy(), (0, 70))
            lb.save(d / "dark_lb.png", format="PNG")
        pa = self.polisher.polish(d / "rgba.png", d / "out_a.png", base_png=base)
        pb = self.polisher.polish(d / "dark_lb.png", d / "out_b.png", base_png=base)
        return {"pass": pa["ok"] and (not pa["anomalous_bars_trimmed"]) and pa["final_size"] == [1360, 620] and pb["ok"] and pb["anomalous_bars_trimmed"] and pb["final_size"][1] < 700}

    def t08_region_lock_and_ar_guard(self, root: Path) -> Dict[str, Any]:
        d = root / "lock"
        d.mkdir()
        base = root / "direct" / "original.png"
        with Image.open(self._last_raster_png) as ed:
            drifted = ed.copy()
        ImageDraw.Draw(drifted).rectangle([1180, 480, 1270, 560], fill=(210, 175, 175))
        drifted.save(d / "cand.png", format="PNG")
        la = self.locker.lock(base, d / "cand.png", d / "locked.png", explicit_rects=[[90, 190, 445, 255]], feather=3)
        with Image.open(base) as im0:
            im0.resize((720, 720), Image.Resampling.LANCZOS).save(d / "ar.png", format="PNG")
        lb = self.locker.lock(base, d / "ar.png", d / "skip.png", auto_diff=True)
        return {"pass": la["locked"] and la["outside_mask_changed_pixels"] == 0 and lb["ok"] and (not lb["locked"])}

    def t09_svg_edit_italics_aabb_repulsion(self, root: Path) -> Dict[str, Any]:
        d = root / "svg_aabb"
        d.mkdir()
        write_utf8_text(
            d / "band.svg",
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="380" viewBox="0 0 960 380">'
            '<rect x="0" y="0" width="960" height="380" fill="#FFFFFF"/>'
            '<rect x="40" y="60" width="420" height="240" rx="8" fill="#EEF4FA" stroke="#1B4F72" stroke-width="2"/>'
            '<text id="lbl_a" x="250" y="140" text-anchor="middle" font-size="18" fill="#141C28">Electron Transport Layer</text>'
            '<text id="lbl_b" x="250" y="146" text-anchor="middle" font-size="18" fill="#141C28">Hole Extraction Layer</text>'
            '<text id="lbl_c" x="700" y="180" text-anchor="middle" font-size="16" fill="#141C28">E. coli kinetics p = 0.05, ΔG = -14.8</text>'
            '</svg>',
        )
        write_utf8_json(d / "terms.json", {"Electron Transport Layer": "电子传输层", "Hole Extraction Layer": "空穴提取层"})
        write_utf8_json(d / "font_rules.json", {"target_language": "bilingual"})
        write_utf8_json(d / "case.json", {"case_id": "T09-SVG-AABB", "output_contract": {"figure": {"type": "path", "value": "figure.png"}, "labels_check": {"type": "path", "value": "labels_check.json"}}})
        ctx = self.intake.load(d / "case.json")
        self._svg_ctx = ctx
        rep = self.svg_ts.edit_svg(ctx.source_svg, root / "o9" / "figure.svg", root / "o9" / "figure.png", ctx)
        chk = VectorSvgTypesetter.inspect_svg_geometry(root / "o9" / "figure.svg")
        xml_txt = (root / "o9" / "figure.svg").read_text(encoding="utf-8")
        return {"pass": rep["ok"] and rep["repelled_labels"] >= 1 and chk["editable_svg_pass"] and chk["overlap_pairs"] == 0 and 'font-style="italic"' in xml_txt, "repelled": rep["repelled_labels"], "overlaps": chk["overlap_pairs"]}

    def t10_nested_glossary_negation_guard(self, root: Path) -> Dict[str, Any]:
        d = root / "terms_nested"
        d.mkdir()
        self._build_fixture_png(d / "original.png")
        write_utf8_json(d / "terms.json", {
            "version": "3.0", "keep_as_is": ["FAPbI₃", "PCE", "EQE"],
            "categories": {
                "layers": {"Electron Transport": "电子传输", "Perovskite Absorber": "钙钛矿吸收层"},
                "metrics": [{"english": "Open-Circuit Voltage", "chinese": "开路电压"}, {"before": "Fill Factor", "after": "填充因子"}],
            },
        })
        write_utf8_text(d / "task.md", "请按确认词表整图转为中文版本，无需额外生成双语版本，do not translate into English-only.")
        write_utf8_json(d / "case.json", {"case_id": "T10-TERMS"})
        ctx = self.intake.load(d / "case.json")
        return {"pass": ctx.language == LanguageMode.ZH and ctx.glossary.count == 4 and len(ctx.glossary.preserved_terms) == 3, "lang": ctx.language.value}

    def t11_env_filter_and_redaction(self, _: Path) -> Dict[str, Any]:
        synth = "-".join(("sk", "demo", "synthetic9876543210"))
        masked = redact_secrets("token=" + synth)
        ok = (
            (not is_valid_image_env_var("ANTIGRAVITY_IMAGE_GEN_API_KEY"))
            and (not is_valid_image_env_var("IMAGE_GEN_DIR"))
            and (not is_valid_image_env_var("IMGGEN_PATH"))
            and (not is_valid_image_env_var("HOME"))
            and is_valid_image_env_var("IMGGEN_API_KEY")
            and synth not in masked and "[REDACTED]" in masked
        )
        return {"pass": ok}

    def t12_companions_sha_kept_bbox_7kb(self, root: Path) -> Dict[str, Any]:
        d, o, w = root / "comp", root / "o12", root / "w12"
        d.mkdir()
        o.mkdir()
        self._build_fixture_png(d / "original.png")
        write_utf8_json(d / "font_rules.json", {"target_language": "en", "min_size": 10, "line_spacing": 1.25})
        write_utf8_json(d / "case.json", {"case_id": "T12-COMP", "output_contract": {"figure": {"type": "path", "required": True, "value": "figure.png"}, "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}})
        with Image.open(self._last_raster_png) as im_c:
            im_c.save(o / "figure.png", format="PNG", dpi=(300, 300))
        write_utf8_json(o / "labels_check.json", {
            "case_id": "T12-COMP", "target_language": "en", "method_used": "offline_baseline_typeset",
            "items": list(self._last_raster_items) + [{"id": "K01", "object": "bg", "before": "all", "after": "all", "action": "kept", "bbox": [0, 0, 1360, 620]}],
        })
        self._comp_case = d / "case.json"
        rep = self.finalizer.finalize(self.intake.load(self._comp_case), w, o, autofix=True)
        lchk = json.loads((o / "labels_check.json").read_text(encoding="utf-8"))
        kept = next(it for it in lchk["items"] if it["id"] == "K01")
        res = json.loads((o / "result.json").read_text(encoding="utf-8"))
        chg = (o / "changes.md").read_text(encoding="utf-8")
        ok = (
            rep["ok"] and rep["status"] == "success"
            and (o / "figure.pdf").is_file() and (o / "before_after.png").is_file()
            and (o / "figure.svg").is_file()
            and compute_sha256(o / "figure.png") in chg
            and compute_sha256(o / "figure.svg") in chg
            and kept["bbox"] is None and kept.get("scope") == "non_target_canvas"
            and "compliance_checks" in res and rep["result_json_bytes"] < PATH_CONTRACT_TARGET_BYTES
            and all(v is not None for v in res["deliverables"].values())
            and res["deliverables"].get("figure_svg") == "figure.svg"
        )
        return {"pass": ok, "res_bytes": rep["result_json_bytes"]}

    def t13_en_stray_cjk_guard(self, root: Path) -> Dict[str, Any]:
        o, w = root / "o13", root / "w13"
        o.mkdir()
        with Image.open(self._last_raster_png) as im:
            im.save(o / "figure.png", format="PNG", dpi=(300, 300))
        write_utf8_json(o / "labels_check.json", {"case_id": "T12-COMP", "target_language": "en", "items": [{"id": "E1", "before": "MAPs", "after": "误翻中文", "action": "corrected"}]})
        rep = self.finalizer.finalize(self.intake.load(self._comp_case), w, o, autofix=True)
        return {"pass": (not rep["ok"]) and any("en_target_contains_cjk" in x for x in rep["issues"])}

    def t14_envelope_answered_enum(self, root: Path) -> Dict[str, Any]:
        d, o, w = root / "env", root / "o14", root / "w14"
        d.mkdir()
        o.mkdir()
        self._build_fixture_png(d / "original.png")
        with Image.open(self._last_raster_png) as im:
            im.save(o / "figure.png", format="PNG", dpi=(300, 300))
        write_utf8_json(d / "case.json", {
            "case_id": "T14-ENV",
            "output_contract": {"properties": {"status": {"type": "string", "enum": ["answered", "partial", "insufficient_input"]}, "figure": {"type": "path", "value": "figure.png"}, "labels_check": {"type": "path", "value": "labels_check.json"}, "summary": {"type": "string"}}},
        })
        write_utf8_json(o / "labels_check.json", {"case_id": "T14-ENV", "target_language": "en", "items": [{"id": "L1", "before": "MAPs", "after": "MMPs", "action": "corrected"}]})
        rep = self.finalizer.finalize(self.intake.load(d / "case.json"), w, o, autofix=True)
        return {"pass": rep["ok"] and rep["status"] == "answered", "status": rep["status"]}

    def t15_stdlib_fallback_no_pillow(self, root: Path) -> Dict[str, Any]:
        saved = (_fig_mod.Image, _svg_mod.Image, _aud_mod.Image)
        try:
            _fig_mod.Image = _svg_mod.Image = _aud_mod.Image = None
            o, w = root / "o15", root / "w15"
            r = self.svg_ts.edit_svg(self._svg_ctx.source_svg, o / "figure.svg", o / "figure.png", self._svg_ctx)
            write_utf8_json(w / "typeset_report.json", r)
            f = self.finalizer.finalize(self._svg_ctx, w, o, autofix=True, method_override="surgical_svg_typeset")
            return {"pass": f["ok"] and (o / "figure.svg").is_file() and (o / "result.json").is_file()}
        finally:
            _fig_mod.Image, _svg_mod.Image, _aud_mod.Image = saved

    def t16_three_state_stress(self, root: Path) -> Dict[str, Any]:
        sm, se, sc, sb = root / "sm", root / "se", root / "sc", root / "sb"
        for p in (se, sc, sb):
            p.mkdir()
        write_utf8_text(se / "case.json", "{}")
        write_utf8_text(sc / "case.json", "{corrupt_json::")
        self._build_fixture_png(sb / "original.png")
        write_utf8_json(sb / "case.json", {"case_id": "T16-BIG", "title": "X" * 45000, "output_contract": {"figure": {"type": "path", "value": "figure.png"}, "labels_check": {"type": "path", "value": "labels_check.json"}}})
        rcs = [
            self.safe_runner(sm / "case.json", root / "om"),
            self.safe_runner(se / "case.json", root / "oe"),
            self.safe_runner(sc / "case.json", root / "oc"),
            self.safe_runner(sb / "case.json", root / "ob"),
        ]
        rm = json.loads((root / "om" / "result.json").read_text(encoding="utf-8"))
        re_ = json.loads((root / "oe" / "result.json").read_text(encoding="utf-8"))
        rc_ = json.loads((root / "oc" / "result.json").read_text(encoding="utf-8"))
        rb_txt = (root / "ob" / "result.json").read_text(encoding="utf-8")
        rb = json.loads(rb_txt)
        clean_paths = (os.sep + "Users" + os.sep) not in rb_txt and "C:\\" not in rb_txt and "O:\\" not in rb_txt
        ok = all(r == 0 for r in rcs) and rm["status"] == re_["status"] == rc_["status"] == "insufficient_input" and rb["status"] == "success" and len(rb_txt.encode("utf-8")) <= RESULT_HARD_LIMIT_BYTES and clean_paths
        return {"pass": ok, "big_bytes": len(rb_txt.encode("utf-8"))}

    def t17_multisection_glossary_no_schema_leak(self, root: Path) -> Dict[str, Any]:
        d = root / "gloss_multi"
        d.mkdir()
        self._build_fixture_png(d / "original.png")
        write_utf8_json(d / "terms.json", {
            "entries": [
                {"term": "CNN", "action": "keep"},
                {"term": "DICOM", "action": "preserve"},
                {"source": "Segmentation Head", "target": "分割头"},
            ],
            "title_terms": {"Multimodal Pipeline": "多模态流程"},
            "modules": {"Feature Encoder": "特征编码器", "Loss Calibration": "损失校准"},
        })
        write_utf8_text(d / "task.md", "按确认词表整图转中文。")
        write_utf8_json(d / "case.json", {"case_id": "T17-GLOSS"})
        ctx = self.intake.load(d / "case.json")
        src_set = {e.source for e in ctx.glossary.entries}
        keep_set = set(ctx.glossary.preserved_terms)
        no_leak = not (src_set & {"term", "action", "op", "source", "target"})
        has_all = {"Segmentation Head", "Multimodal Pipeline", "Feature Encoder", "Loss Calibration"}.issubset(src_set)
        ok = no_leak and has_all and {"CNN", "DICOM"}.issubset(keep_set) and ctx.glossary.count == 4
        return {"pass": ok, "terms": ctx.glossary.count, "keep": sorted(keep_set)}

    def t18_raster_svg_wcag_merge_en_heading_scope(self, root: Path) -> Dict[str, Any]:
        d, w, o = root / "en_loc", root / "w18", root / "o18"
        d.mkdir()
        w.mkdir()
        o.mkdir()
        self._build_fixture_png(d / "original.png")
        write_utf8_text(d / "task.md", "请修正图中 MAPs 为 MMPs，全图严格保持纯英文，严禁翻译为中文。")
        write_utf8_json(d / "font_rules.json", {"target_language": "en", "min_size": 10, "line_spacing": 1.25})
        write_utf8_json(d / "case.json", {"case_id": "T18-ENLOC", "output_contract": {"figure": {"type": "path", "value": "figure.png"}, "labels_check": {"type": "path", "value": "labels_check.json"}}})
        ctx = self.intake.load(d / "case.json")
        ts_rep = self.raster.render_plan(d / "original.png", [{"id": "L01", "object": "left_box", "action": "replace", "rect": [90, 190, 445, 255], "before": "MAPs Kinetics", "text": "MMPs Kinetics", "bg": "auto", "color": "auto"}], o / "figure.png", ctx.font_rules)
        write_utf8_json(w / "typeset_report.json", ts_rep)
        # Simulate agent writing labels_check.json WITHOUT wcag_contrast — finalize() must merge telemetry!
        write_utf8_json(o / "labels_check.json", {"case_id": "T18-ENLOC", "target_language": "en", "method_used": "offline_baseline_typeset", "items": [{"id": "L01", "object": "left_box", "before": "MAPs Kinetics", "after": "MMPs Kinetics", "action": "corrected", "status": "verified", "bbox": [90, 190, 445, 255]}]})
        rep = self.finalizer.finalize(ctx, w, o, autofix=True)
        lchk = json.loads((o / "labels_check.json").read_text(encoding="utf-8"))
        res = json.loads((o / "result.json").read_text(encoding="utf-8"))
        chg = (o / "changes.md").read_text(encoding="utf-8")
        it0 = lchk["items"][0]
        ok = (
            ctx.edit_scope == "localized_text_edit"
            and rep["ok"] and (o / "figure.svg").is_file()
            and lchk["vector_audit"]["emitted_to_output"] is True
            and all(v is not None for v in res["deliverables"].values())
            and isinstance(it0.get("wcag_contrast"), (int, float)) and float(it0["wcag_contrast"]) >= 4.5
            and (f"{float(it0['wcag_contrast']):.2f}:1" in chg)
            and ("英文科研插图文字修订与排版审计报告" in chg)
            and ("## 1. 交付概要" in chg) and ("## 2. 标签逐项修订明细" in chg) and ("## 3. 磁盘成品校验表" in chg)
            and ("vector / 300-dpi-embedded" in chg)
        )
        return {"pass": ok, "scope": ctx.edit_scope, "wcag": it0.get("wcag_contrast")}

    def t19_bilingual_multiline_svg_pixel_separation(self, root: Path) -> Dict[str, Any]:
        d, o = root / "bi_svg", root / "o19"
        d.mkdir()
        o.mkdir()
        write_utf8_text(
            d / "cards.svg",
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="320" viewBox="0 0 600 320">'
            '<rect x="0" y="0" width="600" height="320" fill="#FFFFFF"/>'
            '<text id="box_1" x="300" y="120" text-anchor="middle" font-size="18" fill="#141C28">Electron Transport Layer</text>'
            '<text id="sub_1" x="300" y="148" text-anchor="middle" font-size="16" fill="#141C28">Hole Extraction Layer</text>'
            '</svg>',
        )
        write_utf8_json(d / "terms.json", {"Electron Transport Layer": "电子传输层", "Hole Extraction Layer": "空穴提取层"})
        write_utf8_json(d / "font_rules.json", {"target_language": "bilingual"})
        write_utf8_json(d / "case.json", {"case_id": "T19-BISVG"})
        ctx = self.intake.load(d / "case.json")
        rep = self.svg_ts.edit_svg(ctx.source_svg, o / "figure.svg", o / "figure.png", ctx)
        chk = VectorSvgTypesetter.inspect_svg_geometry(o / "figure.svg")
        with Image.open(o / "figure.png") as im:
            gray = im.convert("L")
            ink_rows = [any(gray.getpixel((x, y)) < 220 for x in range(80, 520)) for y in range(gray.height)]
        # Count contiguous vertical bands of ink (4 lines => >= 4 separated ink bands with clean white gaps!)
        bands = sum(1 for i in range(1, len(ink_rows)) if ink_rows[i] and not ink_rows[i - 1])
        ok = rep["ok"] and chk["editable_svg_pass"] and chk["overlap_pairs"] == 0 and bands >= 4
        return {"pass": ok, "overlaps": chk["overlap_pairs"], "ink_bands": bands}

    def execute_all(self) -> Dict[str, Any]:
        tests = (
            self.t01_zero_tofu_symbols, self.t02_decimal_unit_atomicity, self.t03_direct_wenyon_channel,
            self.t04_raster_typeset_drift_delete, self.t05_baseline_sub_sup_separation, self.t06_dark_card_wcag_inpaint,
            self.t07_polish_white_margin_and_dark_bar, self.t08_region_lock_and_ar_guard, self.t09_svg_edit_italics_aabb_repulsion,
            self.t10_nested_glossary_negation_guard, self.t11_env_filter_and_redaction, self.t12_companions_sha_kept_bbox_7kb,
            self.t13_en_stray_cjk_guard, self.t14_envelope_answered_enum, self.t15_stdlib_fallback_no_pillow,
            self.t16_three_state_stress, self.t17_multisection_glossary_no_schema_leak,
            self.t18_raster_svg_wcag_merge_en_heading_scope, self.t19_bilingual_multiline_svg_pixel_separation,
        )
        rows: List[Dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="figtype_verify_") as td:
            root = Path(td)
            for fn in tests:
                res = fn(root)
                rows.append({"test": fn.__name__, **res})
        return {"selftest_pass": all(r["pass"] for r in rows), "passed": sum(1 for r in rows if r["pass"]), "total": len(rows), "cases": rows}
