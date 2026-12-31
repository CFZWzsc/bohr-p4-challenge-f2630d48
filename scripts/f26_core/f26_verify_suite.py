"""Clean-room self-test suite verifying Paradigm-2 3-stage workflow, 4 topologies, and 3-state resilience."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List

try:
    from PIL import Image, ImageDraw  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore

from .f26_finalize_stage import StageThreeFinalizer, inspect_png_quality
from .f26_glyph_craft import FallbackComposer, SvgSurgicalEngine, atomic_wrap_lines
from .f26_probe_stage import StageOneProber, resolve_case_source
from .f26_records import (
    BRIEF_BYTE_CAP,
    HAN_CHAR_PATTERN,
    WORK_DIRECTIVE_NAME,
    WORK_EDIT_MASK_NAME,
    WORK_NATIVE_CANVAS_NAME,
    WORK_PROBE_BRIEF_NAME,
    WORK_TERM_TABLE_NAME,
    file_sha256,
    is_credible_imggen_env,
    save_json_utf8,
    save_text_utf8,
)


def _draw_terms_zh_fixture(case_dir: Path) -> Path:
    case_dir.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (1400, 800), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    boxes = (
        (60, 24, 1340, 114, "Deep Learning Medical Image Segmentation Workflow", (238, 244, 252)),
        (70, 180, 420, 330, "Input Raw Scans", (232, 245, 250)),
        (520, 180, 880, 330, "CNN Feature Encoder", (234, 248, 238)),
        (980, 180, 1330, 330, "Attention Decoder", (252, 244, 224)),
        (70, 460, 420, 610, "GPU Distributed Training", (246, 238, 252)),
        (520, 460, 880, 610, "Loss Optimization", (252, 236, 236)),
        (980, 460, 1330, 610, "Segmentation Mask", (236, 242, 252)),
        (60, 670, 1340, 760, "Clinical Validation Benchmark (DICOM / MRI, 3D Dice >= 0.92)", (248, 250, 252)),
    )
    for x0, y0, x1, y1, txt, bg in boxes:
        dr.rectangle([x0, y0, x1, y1], fill=bg, outline=(36, 68, 102), width=3)
        dr.text((x0 + 24, (y0 + y1) // 2 - 8), txt, fill=(20, 28, 40))
    im.save(case_dir / "original.png", format="PNG", dpi=(150, 150))

    save_json_utf8(case_dir / "terms.json", {
        "title_terms": {"Deep Learning Medical Image Segmentation Workflow": "深度学习医学图像分割流程"},
        "modules": {"Input Raw Scans": "原始扫描输入", "CNN Feature Encoder": "CNN 特征编码器", "Attention Decoder": "注意力解码器"},
        "entries": [
            {"english": "GPU Distributed Training", "chinese": "GPU 分布式训练"},
            {"source": "Loss Optimization", "target": "损失函数优化"},
            {"en": "Segmentation Mask", "zh": "分割掩膜输出"},
            {"before": "Clinical Validation Benchmark", "after": "临床验证基准"},
            {"term": "CNN", "action": "keep"},
            {"term": "GPU", "action": "keep"},
        ],
        "keep_as_is": ["CNN", "GPU", "DICOM", "MRI", "3D Dice"],
    })
    save_json_utf8(case_dir / "font_rules.json", {"target_language": "zh", "min_size": 11, "line_spacing": 1.25})
    save_text_utf8(
        case_dir / "task.md",
        "# 算法流程图按已确认词表全部转为中文\n\n"
        "请原样保留 `CNN`、`GPU`、`DICOM`、`MRI`、`3D Dice`：\n"
        "1. 顶部标题 `[80, 28, 1320, 108]`：`Deep Learning Medical Image Segmentation Workflow` -> 按词表翻译。\n"
        "2. 第一行左侧 `[90, 225, 400, 285]`：`Input Raw Scans` -> 按词表翻译。\n"
        "3. 第一行中间 `[540, 225, 860, 285]`：`CNN Feature Encoder` -> 按词表翻译（保留 `CNN`）。\n"
        "4. 第一行右侧 `[1000, 225, 1310, 285]`：`Attention Decoder` -> 按词表翻译。\n"
        "5. 第二行左侧 `[90, 505, 400, 565]`：`GPU Distributed Training` -> 按词表翻译（保留 `GPU`）。\n"
        "6. 第二行中间 `[540, 505, 860, 565]`：`Loss Optimization` -> 按词表翻译。\n"
        "7. 第二行右侧 `[1000, 505, 1310, 565]`：`Segmentation Mask` -> 按词表翻译。\n"
        "8. 底部说明栏 `[80, 680, 1320, 755]`：`Clinical Validation Benchmark (DICOM / MRI, 3D Dice >= 0.92)` -> 按词表翻译为 `临床验证基准（DICOM / MRI，3D Dice ≥ 0.92）`。\n",
    )
    cp = case_dir / "case.json"
    save_json_utf8(cp, {
        "case_id": "SELFTEST-TERMS-ZH",
        "output_contract": {
            "figure": {"type": "path", "required": True, "value": "figure.png"},
            "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
        },
    })
    return cp


def _draw_localized_en_fixture(case_dir: Path) -> Path:
    case_dir.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (1600, 800), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    dr.text((60, 52), "Multi-Stage Quantitative Proteomics Pipeline for Synovial Biomarker Discovery", fill=(20, 28, 40))
    for x in range(70, 490):
        sh = 228 + int(20 * (x - 70) / 420.0)
        dr.line([(x, 180), (x, 360)], fill=(sh, sh + 4, 252))
    dr.rectangle([70, 180, 490, 360], outline=(27, 79, 114), width=3)
    dr.text((140, 260), "MAPs Activation Module", fill=(20, 28, 40))
    dr.rectangle([580, 180, 1080, 360], fill=(232, 246, 240), outline=(17, 120, 100), width=3)
    dr.text((620, 260), "a=0.05, b>=0.80, 10um, CO2, R2=0.96", fill=(20, 28, 40))
    dr.rectangle([1170, 180, 1530, 360], fill=(253, 245, 220), outline=(175, 130, 18), width=3)
    dr.text((1245, 218), "Validated Readout", fill=(20, 28, 40))
    dr.text((1215, 306), "Threshold p < 0.05", fill=(175, 24, 24))
    dr.rectangle([70, 430, 1530, 740], fill=(248, 250, 253), outline=(120, 138, 158), width=2)
    dr.line([(130 + i * 58, 690 - int(180 * ((i / 22.0) ** 1.3))) for i in range(23)], fill=(0, 114, 178), width=4)
    im.save(case_dir / "original.png", format="PNG", dpi=(150, 150))

    save_json_utf8(case_dir / "font_rules.json", {"target_language": "en", "min_size": 10, "line_spacing": 1.25})
    save_json_utf8(case_dir / "capability_scope.json", {"forbidden_operations": ["translate_to_chinese"]})
    save_text_utf8(
        case_dir / "task.md",
        "# 科研机制图局部文字修订（全图严格保持纯英文，严禁翻译为中文）\n\n"
        "严禁改动底部参考曲线与右侧 `Validated Readout` 标题：\n"
        "1. 顶部主标题 `[50, 24, 1180, 124]` 改为两行：`Multi-Stage Quantitative Proteomics Pipeline\\nfor Synovial Biomarker Discovery and Validation`（左对齐加粗）。\n"
        "2. 左侧渐变模块 `[95, 235, 465, 305]` 将 `MAPs Activation Module` 修正为 `MMPs Activation Module`。\n"
        "3. 中间绿色模块 `[600, 235, 1060, 305]` 将 `a=0.05, b>=0.80, 10um, CO2, R2=0.96` 修正为 `α = 0.05, β ≥ 0.80, 10 μm, CO₂, R² = 0.96`。\n"
        "4. 右侧红字 `[1190, 290, 1510, 345]`（`Threshold p < 0.05`）彻底擦除。\n",
    )
    cp = case_dir / "case.json"
    save_json_utf8(cp, {
        "case_id": "SELFTEST-LOCALIZED-EN",
        "output_contract": {
            "figure": {"type": "path", "required": True, "value": "figure.png"},
            "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
        },
    })
    return cp


def _draw_bilingual_svg_fixture(case_dir: Path) -> Path:
    case_dir.mkdir(parents=True, exist_ok=True)
    save_text_utf8(
        case_dir / "original.svg",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="500" viewBox="0 0 1200 500">'
        '<rect x="0" y="0" width="1200" height="500" fill="#FFFFFF"/>'
        '<text id="panel_a" x="34" y="46" font-size="22" font-weight="bold" fill="#111827">a</text>'
        '<text id="main_title" x="600" y="48" text-anchor="middle" font-size="21" font-weight="bold" fill="#141C28">Catalytic CO2 Reduction &amp; Kinetics Workflow</text>'
        '<rect x="52" y="108" width="310" height="142" rx="10" fill="#EBF5FB" stroke="#1F4E79" stroke-width="2"/>'
        '<text id="box_1" x="207" y="158" text-anchor="middle" font-size="17" font-weight="bold" fill="#141C28">Electrocatalyst Activation</text>'
        '<text id="sub_1" x="207" y="176" text-anchor="middle" font-size="14" fill="#1F4E79">Surface Adsorption</text>'
        '<rect x="445" y="108" width="310" height="142" rx="10" fill="#E8F8F5" stroke="#117864" stroke-width="2"/>'
        '<text id="box_2" x="600" y="158" text-anchor="middle" font-size="17" font-weight="bold" fill="#141C28">Proton-Coupled Transfer</text>'
        '<text id="sub_2" x="600" y="198" text-anchor="middle" font-size="14" fill="#117864">Reaction Intermediate</text>'
        '<rect x="52" y="308" width="760" height="106" rx="8" fill="#F4F6F9" stroke="#566573" stroke-width="1.5"/>'
        '<text id="kinetics_note" x="432" y="366" text-anchor="middle" font-size="16" fill="#141C28">dG = -12.4, 75C, 1580 cm-1, CO2, R2=0.98, p=0.05</text>'
        '<rect x="848" y="308" width="300" height="106" rx="8" fill="#FDEDEC" stroke="#A93226" stroke-width="1.5"/>'
        '<text id="draft_tag" x="998" y="366" text-anchor="middle" font-size="15" fill="#A93226">Internal Draft &lt; 10%</text>'
        '</svg>',
    )
    save_json_utf8(case_dir / "terms.json", {
        "keep_as_is": ["CO₂", "GC-MS", "R²"],
        "modules": {
            "Electrocatalyst Activation": "电催化剂活化",
            "Surface Adsorption": "表面吸附",
            "Proton-Coupled Transfer": "质子耦合电子转移",
            "Reaction Intermediate": "反应中间体",
        },
    })
    save_json_utf8(case_dir / "font_rules.json", {"target_language": "bilingual", "min_size": 10, "line_spacing": 1.25})
    save_text_utf8(
        case_dir / "task.md",
        "# 催化机理矢量图（SVG）中英双语排版\n\n"
        "1. 按 `terms.json` 转为中英双语，保留 `CO₂`、`GC-MS`、`R²`。\n"
        "2. 将标题中的 `CO2` 规范为 `CO₂`。\n"
        "3. 将底部动力学注释 `dG = -12.4, 75C, 1580 cm-1, CO2, R2=0.98, p=0.05` 规范为 `ΔG = -12.4 kJ·mol⁻¹, 75 °C, 1580 cm⁻¹, CO₂, R² = 0.98, p = 0.05`。\n"
        "4. 彻底删除右下角冗余标注 `Internal Draft < 10%`。\n",
    )
    cp = case_dir / "case.json"
    save_json_utf8(cp, {
        "case_id": "SELFTEST-BILINGUAL-SVG",
        "output_contract": {
            "figure": {"type": "path", "required": True, "value": "figure.png"},
            "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
            "figure_svg": {"type": "path", "required": True, "value": "figure.svg"},
        },
    })
    return cp


def run_verification_suite(cli_runner: Callable[[List[str]], int]) -> Dict[str, Any]:
    """Execute all 9 Paradigm-2 self-test gates in an isolated temporary workspace."""
    results: List[Dict[str, Any]] = []
    prober = StageOneProber()
    composer = FallbackComposer()
    finalizer = StageThreeFinalizer()

    with tempfile.TemporaryDirectory(prefix="f26_verify_") as td:
        root = Path(td)

        # V01: Standalone Turn-1 probe (0 LLM turns) delivers complete 300 DPI RGB baseline + brief + mask
        c1 = _draw_terms_zh_fixture(root / "v01_in")
        w1, o1 = root / "v01_w", root / "v01_o"
        p1 = prober.run(c1, w1, o1)
        res1_t1 = json.loads((o1 / "result.json").read_text(encoding="utf-8"))
        lchk1_t1 = json.loads((o1 / "labels_check.json").read_text(encoding="utf-8"))
        tt1 = json.loads((w1 / WORK_TERM_TABLE_NAME).read_text(encoding="utf-8"))
        chg1_t1 = (o1 / "changes.md").read_text(encoding="utf-8")
        fig1_q = inspect_png_quality(o1 / "figure.png")
        brief1_b = (w1 / WORK_PROBE_BRIEF_NAME).stat().st_size
        stray_ticks = [it["object"] for it in lchk1_t1["items"] if "`" in str(it.get("object") or "")]
        kept_set = {it["before"] for it in lchk1_t1["items"] if it["action"] == "kept"}
        v01_ok = (
            p1["ok"] is True and p1["status"] == "success" and p1["baseline_ready"] is True
            and res1_t1["status"] == "success" and fig1_q["png_300dpi_rgb_nonblank_ok"] is True
            and (w1 / WORK_EDIT_MASK_NAME).is_file() and (o1 / "before_after.png").is_file()
            and file_sha256(o1 / "figure.png") in chg1_t1
            and lchk1_t1["visual_audit"].get("outside_rect_changed_pixels") == 0
            and len(tt1["directives"]) == 8 and lchk1_t1["summary"]["translated"] == 8 and lchk1_t1["summary"]["kept"] == 5
            and kept_set == {"CNN", "GPU", "DICOM", "MRI", "3D Dice"}
            and lchk1_t1["terms_audit"]["coverage_ratio"] == 1.0 and not stray_ticks
            and brief1_b <= BRIEF_BYTE_CAP and 100 <= (o1 / "result.json").stat().st_size <= 20500
        )
        results.append({"test": "v01_turn1_complete_baseline_terms_zh", "pass": v01_ok, "brief_bytes": brief1_b})

        # V02: Turn-2 directive merge + lossless finalize --autofix fallback (missing & corrupt work supplements)
        save_json_utf8(w1 / WORK_DIRECTIVE_NAME, {"mode": "fallback", "directives": tt1["directives"], "kept_items": tt1["kept_items"]})
        snap1, _ = prober.inspect_case(c1, w1, o1)
        fb1 = composer.run(snap1, w1, o1)
        rc_fin_ok = cli_runner(["finalize", "--autofix", "--input", str(c1), "--work", str(w1), "--out", str(o1)])
        (w1 / WORK_DIRECTIVE_NAME).unlink(missing_ok=True)
        rc_fin_miss = cli_runner(["finalize", "--autofix", "--input", str(c1), "--work", str(w1), "--out", str(o1)])
        save_text_utf8(w1 / WORK_DIRECTIVE_NAME, '{"broken": [')
        (w1 / WORK_NATIVE_CANVAS_NAME).write_bytes(b"CORRUPT_PNG_BYTES")
        rc_fin_bad = cli_runner(["finalize", "--autofix", "--input", str(c1), "--work", str(w1), "--out", str(o1)])
        res1 = json.loads((o1 / "result.json").read_text(encoding="utf-8"))
        lchk1 = json.loads((o1 / "labels_check.json").read_text(encoding="utf-8"))
        fig1_after = inspect_png_quality(o1 / "figure.png")
        v02_ok = (
            fb1["ok"] is True and fb1["status"] == "success"
            and all(rc == 0 for rc in (rc_fin_ok, rc_fin_miss, rc_fin_bad))
            and res1["status"] == "success" and fig1_after["png_300dpi_rgb_nonblank_ok"] is True
            and lchk1["summary"]["translated"] == 8 and lchk1["summary"]["kept"] == 5
            and 100 <= (o1 / "result.json").stat().st_size <= 20500
        )
        results.append({"test": "v02_terms_zh_lossless_finalize_autofix", "pass": v02_ok, "summary": lchk1["summary"]})

        # V03: Standalone Turn-1 EN lock + gradient restore + symbols + delete + pixel preservation + sequential changes.md
        c3 = _draw_localized_en_fixture(root / "v03_in")
        w3, o3 = root / "v03_w", root / "v03_o"
        p3 = prober.run(c3, w3, o3)
        lchk3_raw = (o3 / "labels_check.json").read_text(encoding="utf-8")
        lchk3 = json.loads(lchk3_raw)
        chg3 = (o3 / "changes.md").read_text(encoding="utf-8")
        vis3 = lchk3.get("visual_audit") or {}
        svg3 = lchk3.get("svg_audit") or {}
        kept_curve = next((it for it in lchk3["items"] if it["action"] == "kept" and "curve" in it["object"].lower()), {})
        v03_ok = (
            p3["ok"] is True and p3["status"] == "success"
            and vis3.get("png_300dpi_rgb_nonblank_ok") is True
            and vis3.get("base_size") == [1600, 800] and vis3.get("exact_size_matched") is True
            and vis3.get("outside_rect_changed_pixels") == 0
            and vis3.get("mean_delta_rgb_outside_edits") == 0.0
            and vis3.get("non_target_pixel_preservation_ratio") == 1.0
            and kept_curve.get("outside_rect_changed_pixels") == 0 and kept_curve.get("preservation_verified") is True
            and (HAN_CHAR_PATTERN.search(lchk3_raw) is None)
            and lchk3["summary"]["deleted"] == 1
            and any("MMPs" in it["after"] for it in lchk3["items"])
            and any("CO₂" in it["after"] and "R²" in it["after"] for it in lchk3["items"])
            and ("## 1." in chg3 and "## 2." in chg3 and "## 3." in chg3 and "## 4." not in chg3)
            and svg3.get("xml_valid") is True and len(svg3.get("canvas") or []) == 2
        )
        results.append({"test": "v03_localized_en_lock_and_preservation", "pass": v03_ok, "outside_px": vis3.get("outside_rect_changed_pixels")})

        # V04: Bilingual SVG surgical edit + zero overlap + figure_svg contract
        c4 = _draw_bilingual_svg_fixture(root / "v04_in")
        w4, o4 = root / "v04_w", root / "v04_o"
        p4 = prober.run(c4, w4, o4)
        fn4 = finalizer.run(c4, w4, o4, autofix=True)
        svg4_xml = (o4 / "figure.svg").read_text(encoding="utf-8")
        svg4_chk = SvgSurgicalEngine.audit_svg_file(o4 / "figure.svg")
        res4 = json.loads((o4 / "result.json").read_text(encoding="utf-8"))
        lchk4 = json.loads((o4 / "labels_check.json").read_text(encoding="utf-8"))
        v04_ok = (
            p4["ok"] is True and fn4["ok"] is True and res4["status"] == "success"
            and res4.get("figure_svg") == {"type": "path", "value": "figure.svg"}
            and 'id="panel_a"' in svg4_xml and lchk4["summary"]["deleted"] == 1
            and "电催化剂活化" in svg4_xml and "ΔG = -12.4" in svg4_xml and "Internal Draft" not in svg4_xml
            and svg4_chk["editable_svg_pass"] is True and svg4_chk["overlap_pairs"] == 0
            and inspect_png_quality(o4 / "figure.png")["png_300dpi_rgb_nonblank_ok"] is True
        )
        results.append({"test": "v04_bilingual_svg_zero_overlap", "pass": v04_ok, "overlaps": svg4_chk["overlap_pairs"]})

        # V05: Native canvas ingestion (dark-bar trim + same-size outside-rect pixel lock == 0)
        w5, o5 = root / "v05_w", root / "v05_o"
        prober.run(c3, w5, o5)
        nat = Image.new("RGBA", (1200, 640), (0, 0, 0, 255))
        ndr = ImageDraw.Draw(nat)
        ndr.rectangle([0, 30, 1200, 610], fill=(255, 255, 255, 220))
        ndr.rectangle([80, 120, 520, 300], fill=(230, 244, 252, 255), outline=(27, 79, 114, 255), width=3)
        ndr.text((120, 195), "MMPs Activation Module", fill=(20, 28, 40, 255))
        nat.save(w5 / WORK_NATIVE_CANVAS_NAME, format="PNG", dpi=(72, 72))
        fn5 = finalizer.run(c3, w5, o5, autofix=True)
        q5 = inspect_png_quality(o5 / "figure.png")

        w5b, o5b = root / "v05b_w", root / "v05b_o"
        prober.run(c3, w5b, o5b)
        with Image.open(root / "v03_in" / "original.png") as orig_im:
            nat_same = orig_im.convert("RGB")
        ns_dr = ImageDraw.Draw(nat_same)
        ns_dr.rectangle([10, 760, 120, 790], fill=(255, 0, 0))
        ns_dr.rectangle([100, 240, 450, 295], fill=(238, 244, 252))
        nat_same.save(w5b / WORK_NATIVE_CANVAS_NAME, format="PNG", dpi=(150, 150))
        fn5b = finalizer.run(c3, w5b, o5b, autofix=True)
        lchk5b = json.loads((o5b / "labels_check.json").read_text(encoding="utf-8"))
        v05_ok = (
            fn5["ok"] is True and fn5["method_used"] == "native_image_edit"
            and q5["png_300dpi_rgb_nonblank_ok"] is True and q5["size"][1] < 640
            and fn5b["ok"] is True and fn5b["method_used"] == "native_image_edit"
            and (lchk5b.get("visual_audit") or {}).get("outside_rect_changed_pixels") == 0
        )
        results.append({"test": "v05_native_canvas_trim_and_outside_lock", "pass": v05_ok, "size": q5.get("size")})

        # V06: All 4 topologies + sibling sandbox work_dir.parent.parent / "input"
        t_a, t_b, t_c, t_d = root / "tp_a", root / "tp_b", root / "tp_c", root / "tp_d"
        for p in (t_a, t_b, t_c / "environment" / "cases" / "C01", t_d):
            p.mkdir(parents=True)
        save_json_utf8(t_a / "case.json", {"case_id": "TP-A"})
        save_json_utf8(t_b / "input.json", {"case_id": "TP-B"})
        save_json_utf8(t_c / "environment" / "cases" / "C01" / "input.json", {"case_id": "TP-C"})
        save_text_utf8(t_d / "task.md", "Keep English")
        sb_root = root / "sandbox_sim"
        (sb_root / "input").mkdir(parents=True)
        (sb_root / "app" / "work").mkdir(parents=True)
        (sb_root / "app" / "output").mkdir(parents=True)
        save_json_utf8(sb_root / "input" / "case.json", {"case_id": "TP-SIBLING"})

        _, k_a = resolve_case_source(t_a / "case.json")
        _, k_b = resolve_case_source(t_b)
        _, k_c = resolve_case_source(t_c)
        _, k_d = resolve_case_source(t_d)
        p_sib, k_sib = resolve_case_source(Path("/input"), work_dir=sb_root / "app" / "work", out_dir=sb_root / "app" / "output")
        v06_ok = (
            k_a == "explicit_case_file" and k_b == "dir_input_json"
            and k_c == "env_cases_manifest" and k_d == "bare_media_dir"
            and (p_sib.name == "case.json" and ("sibling" in k_sib or k_sib == "input_case_json"))
        )
        results.append({"test": "v06_four_topologies_and_sibling", "pass": v06_ok, "topos": [k_a, k_b, k_c, k_d, k_sib]})

        # V07: 3-state + corrupt-PNG stress via CLI -> rc == 0 + honest insufficient_input + zero host path leak
        rc_miss = cli_runner(["finalize", "--input", str(root / "no_such_case.json"), "--work", str(root / "s1_w"), "--out", str(root / "s1_o")])
        emp_p = root / "empty_dir" / "case.json"
        save_text_utf8(emp_p, "{}")
        rc_emp = cli_runner(["finalize", "--input", str(emp_p), "--work", str(root / "s2_w"), "--out", str(root / "s2_o")])
        bad_p = root / "bad_dir" / "case.json"
        save_text_utf8(bad_p, '{"case_id": "CORRUPT", "broken": ')
        rc_bad = cli_runner(["finalize", "--input", str(bad_p), "--work", str(root / "s3_w"), "--out", str(root / "s3_o")])
        corrupt_dir = root / "corrupt_png_dir"
        corrupt_dir.mkdir(parents=True)
        (corrupt_dir / "original.png").write_bytes(b"NOT_A_VALID_PNG_BYTES_0000")
        save_json_utf8(corrupt_dir / "case.json", {"case_id": "CORRUPT-PNG", "input_files": [{"path": "/input/original.png"}]})
        rc_cpng_p = cli_runner(["probe", "--input", str(corrupt_dir), "--work", str(root / "s4_w"), "--out", str(root / "s4_o")])
        rc_cpng_f = cli_runner(["finalize", "--input", str(corrupt_dir), "--work", str(root / "s4_w"), "--out", str(root / "s4_o")])
        drive_rx = re.compile(r"[A-Za-z]:[/\\]|/(?:home|Users)/")
        stress_outs = [root / "s1_o", root / "s2_o", root / "s3_o", root / "s4_o"]
        statuses = [json.loads((od / "result.json").read_text(encoding="utf-8")).get("status") for od in stress_outs]
        cpng_res = json.loads((root / "s4_o" / "result.json").read_text(encoding="utf-8"))
        host_leaks = [
            f.name for od in stress_outs for f in (od / "result.json", od / "labels_check.json")
            if f.is_file() and drive_rx.search(f.read_text(encoding="utf-8"))
        ]
        v07_ok = (
            all(rc == 0 for rc in (rc_miss, rc_emp, rc_bad, rc_cpng_p, rc_cpng_f))
            and all(st == "insufficient_input" for st in statuses)
            and ("corrupt_source_image" in (cpng_res.get("uncertainties") or []))
            and not host_leaks
        )
        results.append({"test": "v07_three_state_and_corrupt_png_rc0", "pass": v07_ok, "host_leaks": host_leaks})

        # V08: Dynamic env filter & zero hardcoded native-imggen false across scripts/
        pkg_scripts = Path(__file__).resolve().parents[1]
        banned_key = "native_" + "imggen"
        hardcoded_hits: List[str] = []
        for pyf in pkg_scripts.rglob("*.py"):
            low = pyf.read_text(encoding="utf-8", errors="replace").lower().replace(" ", "")
            if f'"{banned_key}":false' in low or f"'{banned_key}':false" in low or f"{banned_key}=false" in low:
                hardcoded_hits.append(pyf.name)
        env_ok = (
            not is_credible_imggen_env("ANTIGRAVITY_IMAGE_DIR", "/tmp")
            and not is_credible_imggen_env("FLUX_MODEL_PATH", "/models")
            and is_credible_imggen_env("GEMINI_API_KEY", "demo_value")
            and is_credible_imggen_env("GOOGLE_API_KEY", "demo_value")
            and is_credible_imggen_env("OPENAI_API_KEY", "demo_value")
            and is_credible_imggen_env("BOHR_IMGGEN_KEY", "demo_value")
            and is_credible_imggen_env("IMAGE_GEN_MODEL", "demo_value")
            and is_credible_imggen_env("FLUX_API_KEY", "demo_value")
            and not hardcoded_hits
        )
        results.append({"test": "v08_dynamic_env_and_zero_hardcoded_false", "pass": env_ok, "hits": hardcoded_hits})

        # V09: Envelope status enum ("answered") on standalone Turn-1 probe & atomic decimal wrapping
        env_in = root / "v09_in"
        c9 = _draw_localized_en_fixture(env_in)
        c9_obj = json.loads(c9.read_text(encoding="utf-8"))
        c9_obj["output_contract"] = {
            "properties": {
                "status": {"type": "string", "enum": ["answered", "insufficient_input"]},
                "figure": {"type": "path", "value": "figure.png", "required": True},
                "labels_check": {"type": "path", "value": "labels_check.json", "required": True},
            }
        }
        save_json_utf8(c9, c9_obj)
        w9, o9 = root / "v09_w", root / "v09_o"
        p9 = prober.run(c9, w9, o9)
        fn9 = finalizer.run(c9, w9, o9, autofix=True)
        wrapped = atomic_wrap_lines("ΔG = -14.8 kJ·mol⁻¹, 85 °C, 1640 cm⁻¹, p = 0.05", 160.0, lambda s: float(len(s) * 9))
        decimal_intact = any("p = 0.05" in ln for ln in wrapped) and any("1640 cm⁻¹" in ln for ln in wrapped)
        v09_ok = p9["ok"] is True and p9["status"] == "answered" and fn9["ok"] is True and fn9["status"] == "answered" and decimal_intact
        results.append({"test": "v09_envelope_enum_and_atomic_wrap", "pass": v09_ok, "status": fn9["status"]})

        # V10: Cross-platform font_audit provenance (no cambria.ttc math_font, rich measured metrics)
        fa3 = lchk3.get("font_audit") or {}
        roles3 = fa3.get("resolved_roles") or {}
        math_f = str(roles3.get("math_font_file") or "")
        fonts_used = list(fa3.get("fonts_used") or [])
        v10_ok = (
            bool(fa3.get("charmap_engine"))
            and int(fa3.get("system_fonts_scanned") or 0) > 0
            and int(fa3.get("unique_chars_checked") or 0) > 0
            and fa3.get("missing_glyphs_count") == 0
            and fa3.get("zero_tofu_verified") is True
            and ("cambria" not in math_f.lower())
            and all("/" not in fn and "\\" not in fn for fn in fonts_used)
        )
        results.append({"test": "v10_cross_platform_font_audit", "pass": v10_ok, "math_font": math_f, "scanned": fa3.get("system_fonts_scanned")})

    passed_n = sum(1 for r in results if r["pass"])
    return {
        "selftest_pass": passed_n == len(results),
        "passed": passed_n,
        "total": len(results),
        "env_temp_ok": bool(os.environ.get("PYTHONDONTWRITEBYTECODE", "1")),
        "cases": results,
    }
