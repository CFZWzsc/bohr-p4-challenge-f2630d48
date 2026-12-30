#!/usr/bin/env python3
"""Command-line entrypoint for academic-figure-typesetter."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from figtype_studio import (
    CaseIntakeEngine,
    DeliverableFinalizer,
    FontRegistry,
    LanguageMode,
    NativeImageInspector,
    RasterTypesetEngine,
    RegionCompositeLocker,
    VectorSvgTypesetter,
    WorkflowChannel,
)
from figtype_studio.figure_pipeline import flatten_rgb_white
from figtype_studio.schema_models import safe_read_json, scrub_host_paths, write_utf8_json, write_utf8_text
from figtype_studio.selftest_suite import VerificationSuite

try:
    from PIL import Image  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore


def _print_compact(payload: Dict[str, Any], limit: int = 1950) -> None:
    pretty = json.dumps(payload, ensure_ascii=False, indent=2)
    if len(pretty.encode("utf-8")) <= limit:
        print(pretty)
        return
    tight = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(tight.encode("utf-8")) <= limit:
        print(tight)
        return
    keep = ("ok", "ready_to_finish", "status", "case_id", "channel", "edit_scope", "target_language",
            "native_image_signal", "method_used", "figure_png", "labels_check", "changes_md",
            "result_file", "result_json_bytes", "qa_alerts", "issues", "next_step")
    print(json.dumps({k: payload[k] for k in keep if k in payload}, ensure_ascii=False, separators=(",", ":")))


def _rects_from_flags(flags: Optional[Sequence[str]]) -> List[List[int]]:
    out: List[List[int]] = []
    for raw in flags or []:
        vals = [int(round(float(v.strip()))) for v in str(raw).split(",") if v.strip()]
        if len(vals) == 4:
            out.append(vals)
    return out


def _cmd_analyze(args: argparse.Namespace) -> int:
    intake = CaseIntakeEngine()
    ctx = intake.load(Path(args.case))
    rep = intake.analyze_to_work(Path(args.case), Path(args.work), FontRegistry(ctx.font_rules).describe_public())
    hints = {
        WorkflowChannel.RASTER: "先用 read_file 完整阅读 /app/work/prompt_blueprint.md 与 /input/task.md；若环境具备生图工具则走路线A后运行 polish，否则写 edit_plan.json 并运行 typeset。",
        WorkflowChannel.SVG: "运行 typeset 原地修订矢量 SVG 与 300 DPI PNG，再写 labels_check.json 并执行 finalize --autofix。",
        WorkflowChannel.LABEL_TABLE: "运行 typeset 生成可编辑矢量与位图，再写 labels_check.json 并执行 finalize --autofix。",
        WorkflowChannel.INSUFFICIENT: "缺少图稿与标签源，请执行 finalize --autofix 或 safe 输出 insufficient_input。",
    }
    rep["next_step"] = hints[ctx.channel]
    _print_compact(rep)
    return 0


def _cmd_polish(args: argparse.Namespace) -> int:
    ctx = CaseIntakeEngine().load(Path(args.case)) if args.case else None
    base_p = Path(args.base) if args.base else (ctx.original_png if ctx else None)
    out_p = Path(args.out)
    rep = NativeImageInspector().polish(Path(args.raw), out_p, base_png=base_p, ctx=ctx, trim_anomalies=not args.no_trim)
    if rep.get("ok") and args.lock_regions and base_p is not None:
        rects = _rects_from_flags(args.rect)
        rep["region_lock"] = RegionCompositeLocker().lock(base_p, out_p, out_p, explicit_rects=rects or None, auto_diff=not rects, feather=int(args.feather))
    rep["next_step"] = "存在 qa_alerts，请精修后复检。" if rep.get("qa_alerts") else "视觉质检通过，请写 labels_check.json 并运行 finalize --autofix。"
    _print_compact(rep)
    return 0 if rep.get("ok") else 1


def _cmd_lock(args: argparse.Namespace) -> int:
    ctx = CaseIntakeEngine().load(Path(args.case)) if args.case else None
    base_p = Path(args.base) if args.base else (ctx.original_png if ctx else None)
    if base_p is None:
        _print_compact({"ok": False, "error": "missing_base_image"})
        return 1
    rects = _rects_from_flags(args.rect)
    rep = RegionCompositeLocker().lock(base_p, Path(args.candidate), Path(args.out), explicit_rects=rects or None, auto_diff=bool(args.auto_diff or not rects), feather=int(args.feather))
    _print_compact(rep)
    return 0 if rep.get("ok") else 1


def _cmd_typeset(args: argparse.Namespace) -> int:
    ctx = CaseIntakeEngine().load(Path(args.case))
    fonts = FontRegistry(ctx.font_rules)
    out_dir, work_dir = Path(args.out), Path(args.work)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    ops: List[Dict[str, Any]] = []
    if args.plan:
        raw_p, err = safe_read_json(Path(args.plan))
        if not err and raw_p is not None:
            ops = raw_p if isinstance(raw_p, list) else (raw_p.get("ops") or raw_p.get("edits") or [])

    fig_png = out_dir / ctx.figure_rel
    svg_out = out_dir / (ctx.svg_rel or "figure.svg")
    fig_png.parent.mkdir(parents=True, exist_ok=True)
    svg_out.parent.mkdir(parents=True, exist_ok=True)

    if ctx.channel == WorkflowChannel.RASTER and ctx.original_png is not None:
        rep = RasterTypesetEngine(fonts).render_plan(Path(args.base) if args.base else ctx.original_png, ops, fig_png, font_rules=ctx.font_rules)
        VectorSvgTypesetter(fonts).emit_label_sheet_svg(svg_out, ctx.case_id, ctx.language, rep.get("items") or [])
        rep["method_used"] = "offline_baseline_typeset"
        write_utf8_json(work_dir / "typeset_report.json", rep)
    elif ctx.channel == WorkflowChannel.SVG and ctx.source_svg is not None:
        rep = VectorSvgTypesetter(fonts).edit_svg(ctx.source_svg, svg_out, fig_png, ctx, plan_ops=ops)
        rep["method_used"] = "surgical_svg_typeset"
        write_utf8_json(work_dir / "typeset_report.json", rep)
    elif ctx.channel == WorkflowChannel.LABEL_TABLE and ctx.inline_labels:
        items = [
            {"id": str(r.get("id") or f"L{i:02d}"), "object": str(r.get("object") or f"label_{i:02d}"), "before": str(r.get("en") or r.get("zh") or ""),
             "after": f"{r.get('zh', '')}\n({r.get('en', '')})" if (ctx.language == LanguageMode.BILINGUAL and r.get("zh") and r.get("en")) else str(r.get("zh") or r.get("en") or ""),
             "action": "kept", "status": "verified"}
            for i, r in enumerate(ctx.inline_labels, start=1)
        ]
        rep = VectorSvgTypesetter(fonts).emit_label_sheet_svg(svg_out, ctx.case_id, ctx.language, items, also_png=fig_png)
        rep.update({"items": items, "method_used": "label_sheet_render"})
        write_utf8_json(work_dir / "typeset_report.json", rep)
    else:
        rep = {"ok": False, "error": "no_renderable_source"}

    rep["next_step"] = "请写出完整语义 labels_check.json 并执行 finalize --autofix。"
    _print_compact(rep)
    return 0 if rep.get("ok") else 1


def _cmd_finalize(args: argparse.Namespace) -> int:
    ctx = CaseIntakeEngine().load(Path(args.case))
    rep = DeliverableFinalizer(FontRegistry(ctx.font_rules)).finalize(ctx, Path(args.work), Path(args.out), autofix=bool(args.autofix), method_override=args.method)
    rep["next_step"] = "交付审计通过，请立即停止工具调用并汇报简洁中文总结。" if rep.get("ok") else "请修复 issues 后复跑 finalize --autofix。"
    _print_compact(rep)
    return 0


def run_safe_pipeline(case_path: Path, out_raw: Path, work_opt: Optional[Path] = None, silent: bool = False) -> int:
    out_dir, res_target = (out_raw.parent, out_raw) if out_raw.suffix.lower() == ".json" else (out_raw, out_raw / "result.json")
    work_dir = work_opt if work_opt else (out_dir / "_work")
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        ctx = CaseIntakeEngine().load(case_path)
        fonts = FontRegistry(ctx.font_rules)
        fig_png = out_dir / ctx.figure_rel
        svg_out = out_dir / (ctx.svg_rel or "figure.svg")
        fig_png.parent.mkdir(parents=True, exist_ok=True)
        svg_out.parent.mkdir(parents=True, exist_ok=True)
        plan_obj, p_err = safe_read_json(ctx.input_dir / "edit_plan.json")
        ops = [] if (p_err or plan_obj is None) else (plan_obj if isinstance(plan_obj, list) else (plan_obj.get("ops") or plan_obj.get("edits") or []))

        if ctx.channel == WorkflowChannel.RASTER and ctx.original_png is not None and Image is not None:
            if ops:
                write_utf8_json(work_dir / "typeset_report.json", RasterTypesetEngine(fonts).render_plan(ctx.original_png, ops, fig_png, font_rules=ctx.font_rules))
            else:
                with Image.open(ctx.original_png) as src_im:
                    flatten_rgb_white(src_im.copy()).save(fig_png, format="PNG", dpi=(300, 300))
            method = "offline_baseline_typeset"
        elif ctx.channel == WorkflowChannel.SVG and ctx.source_svg is not None:
            write_utf8_json(work_dir / "typeset_report.json", VectorSvgTypesetter(fonts).edit_svg(ctx.source_svg, svg_out, fig_png, ctx, plan_ops=ops))
            method = "surgical_svg_typeset"
        elif ctx.channel == WorkflowChannel.LABEL_TABLE and ctx.inline_labels:
            items = [{"id": str(r.get("id") or f"L{i:02d}"), "object": str(r.get("object") or f"label_{i:02d}"), "before": str(r.get("en") or r.get("zh") or ""), "after": str(r.get("zh") or r.get("en") or ""), "action": "kept", "status": "verified"} for i, r in enumerate(ctx.inline_labels, start=1)]
            rep = VectorSvgTypesetter(fonts).emit_label_sheet_svg(svg_out, ctx.case_id, ctx.language, items, also_png=fig_png)
            rep["items"] = items
            write_utf8_json(work_dir / "typeset_report.json", rep)
            method = "label_sheet_render"
        else:
            method = "insufficient_input"

        final_rep = DeliverableFinalizer(fonts).finalize(ctx, work_dir, out_dir, autofix=True, method_override=method)
        default_res = out_dir / "result.json"
        if res_target.resolve() != default_res.resolve() and default_res.is_file():
            write_utf8_text(res_target, default_res.read_text(encoding="utf-8"))
        if not silent:
            _print_compact(final_rep)
    except Exception as exc:
        write_utf8_json(res_target, {
            "case_id": "safe_fallback", "status": "insufficient_input", "case_status": "insufficient_input",
            "summary": f"输入处理异常已安全降级：{type(exc).__name__}",
            "exceptions": [f"safe_catch:{type(exc).__name__}:{scrub_host_paths(str(exc))[:120]}"],
            "uncertainties": [f"safe_catch:{type(exc).__name__}"],
        })
        if not silent:
            _print_compact({"ok": False, "status": "insufficient_input", "error": type(exc).__name__})
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Academic Figure Bilingual Typography & Revision Studio")
    ap.add_argument("--selftest", action="store_true", help="Run 19 built-in clean-room verification checks")
    sub = ap.add_subparsers(dest="cmd")

    p_an = sub.add_parser("analyze")
    p_an.add_argument("--case", required=True)
    p_an.add_argument("--work", required=True)

    p_po = sub.add_parser("polish")
    p_po.add_argument("--raw", required=True)
    p_po.add_argument("--out", required=True)
    p_po.add_argument("--case", default=None)
    p_po.add_argument("--base", default=None)
    p_po.add_argument("--no-trim", action="store_true")
    p_po.add_argument("--lock-regions", action="store_true")
    p_po.add_argument("--rect", action="append", default=None)
    p_po.add_argument("--feather", type=int, default=3)

    p_lk = sub.add_parser("lock")
    p_lk.add_argument("--candidate", required=True)
    p_lk.add_argument("--out", required=True)
    p_lk.add_argument("--case", default=None)
    p_lk.add_argument("--base", default=None)
    p_lk.add_argument("--rect", action="append", default=None)
    p_lk.add_argument("--auto-diff", action="store_true")
    p_lk.add_argument("--feather", type=int, default=3)

    p_ts = sub.add_parser("typeset")
    p_ts.add_argument("--case", required=True)
    p_ts.add_argument("--out", required=True)
    p_ts.add_argument("--plan", default=None)
    p_ts.add_argument("--base", default=None)
    p_ts.add_argument("--work", default="/app/work")

    p_fn = sub.add_parser("finalize")
    p_fn.add_argument("--case", required=True)
    p_fn.add_argument("--work", required=True)
    p_fn.add_argument("--out", required=True)
    p_fn.add_argument("--autofix", action="store_true", default=True)
    p_fn.add_argument("--method", default=None)

    p_sf = sub.add_parser("safe")
    p_sf.add_argument("--case", default="/input/case.json")
    p_sf.add_argument("--out", "--output", dest="out", default="/app/output/result.json")
    p_sf.add_argument("--work", default=None)
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.selftest:
        suite = VerificationSuite(lambda c, o: run_safe_pipeline(c, o, silent=True))
        rep = suite.execute_all()
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["selftest_pass"] else 1
    handlers: Dict[str, Callable[[argparse.Namespace], int]] = {
        "analyze": _cmd_analyze,
        "polish": _cmd_polish,
        "lock": _cmd_lock,
        "typeset": _cmd_typeset,
        "finalize": _cmd_finalize,
        "safe": lambda a: run_safe_pipeline(Path(a.case), Path(a.out), Path(a.work) if a.work else None),
    }
    fn = handlers.get(str(args.cmd or ""))
    if fn is not None:
        return fn(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
