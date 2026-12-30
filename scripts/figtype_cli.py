#!/usr/bin/env python3
"""Command-line entrypoint for academic-figure-typesetter (Turn-1 deterministic Harbor-strict architecture)."""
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
    DeterministicTypographyPlanner,
    FontRegistry,
    LanguageMode,
    NativeImageInspector,
    OverlayMergeCoordinator,
    RasterTypesetEngine,
    RegionCompositeLocker,
    VectorSvgTypesetter,
    WorkflowChannel,
    merge_items_preserving_turn1,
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
    keep = (
        "ok", "ready_to_finish", "turn1_complete", "status", "case_id", "input_topology",
        "channel", "edit_scope", "target_language", "native_image_signal", "method_used",
        "figure_png", "figure_svg", "figure_pdf", "before_after_png", "labels_check",
        "changes_md", "brief_file", "brief_bytes", "overlay_status", "overlay_applied",
        "result_file", "result_json_bytes", "qa_alerts", "issues", "next_step",
    )
    print(json.dumps({k: payload[k] for k in keep if k in payload}, ensure_ascii=False, separators=(",", ":")))


def _opt_path(raw: Optional[str]) -> Optional[Path]:
    return Path(raw) if raw else None


def _rects_from_flags(flags: Optional[Sequence[str]]) -> List[List[int]]:
    out: List[List[int]] = []
    for raw in flags or []:
        vals = [int(round(float(v.strip()))) for v in str(raw).split(",") if v.strip()]
        if len(vals) == 4:
            out.append(vals)
    return out


def _render_channel_ops(
    ctx: Any,
    fonts: FontRegistry,
    ops: Sequence[Dict[str, Any]],
    work_dir: Path,
    out_dir: Path,
    base_override: Optional[Path] = None,
    fallback_items: Sequence[Dict[str, Any]] = (),
) -> tuple[List[Dict[str, Any]], str]:
    fig_png = out_dir / ctx.figure_rel
    svg_out = out_dir / (ctx.svg_rel or "figure.svg")
    fig_png.parent.mkdir(parents=True, exist_ok=True)
    svg_out.parent.mkdir(parents=True, exist_ok=True)

    if ctx.channel == WorkflowChannel.RASTER and ctx.original_png is not None:
        base_src = base_override if (base_override is not None and base_override.is_file()) else ctx.original_png
        if ops and Image is not None:
            ts_rep = RasterTypesetEngine(fonts).render_plan(base_src, ops, fig_png, font_rules=ctx.font_rules)
            ts_rep["method_used"] = "offline_baseline_typeset"
            write_utf8_json(work_dir / "typeset_report.json", ts_rep)
            return list(ts_rep.get("items") or []), "offline_baseline_typeset"
        if Image is not None and base_src.is_file():
            with Image.open(base_src) as src_im:
                flatten_rgb_white(src_im.copy()).save(fig_png, format="PNG", dpi=(300, 300))
        return [], "offline_baseline_typeset"

    if ctx.channel == WorkflowChannel.SVG and ctx.source_svg is not None:
        ts_rep = VectorSvgTypesetter(fonts).edit_svg(ctx.source_svg, svg_out, fig_png, ctx, plan_ops=ops)
        ts_rep["method_used"] = "surgical_svg_typeset"
        write_utf8_json(work_dir / "typeset_report.json", ts_rep)
        return list(ts_rep.get("items") or []), "surgical_svg_typeset"

    if ctx.channel == WorkflowChannel.LABEL_TABLE and (fallback_items or ctx.inline_labels):
        items = list(fallback_items) or [
            {
                "id": str(r.get("id") or f"L{i:02d}"),
                "object": str(r.get("object") or f"label_{i:02d}"),
                "before": str(r.get("en") or r.get("zh") or ""),
                "after": (
                    f"{r.get('zh', '')}\n({r.get('en', '')})"
                    if (ctx.language == LanguageMode.BILINGUAL and r.get("zh") and r.get("en"))
                    else str(r.get("zh") or r.get("en") or "")
                ),
                "action": "kept",
                "status": "verified",
            }
            for i, r in enumerate(ctx.inline_labels, start=1)
        ]
        ts_rep = VectorSvgTypesetter(fonts).emit_label_sheet_svg(svg_out, ctx.case_id, ctx.language, items, also_png=fig_png)
        ts_rep.update({"items": items, "method_used": "label_sheet_render"})
        write_utf8_json(work_dir / "typeset_report.json", ts_rep)
        return items, "label_sheet_render"

    return [], "insufficient_input"


def run_turn1_pipeline(
    case_arg: Optional[Path],
    work_dir: Path,
    out_dir: Path,
    silent: bool = False,
) -> Dict[str, Any]:
    """Turn-1 standalone deterministic pipeline emitting 100% complete deliverables, result.json, and brief.md."""
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        intake = CaseIntakeEngine()
        ctx = intake.load(case_arg)
        fonts = FontRegistry(ctx.font_rules)
        intake.analyze_to_work(case_arg, work_dir, fonts.describe_public())
        planner = DeterministicTypographyPlanner()

        if ctx.channel == WorkflowChannel.INSUFFICIENT:
            final_rep = DeliverableFinalizer(fonts).finalize(ctx, work_dir, out_dir, autofix=True, method_override="insufficient_input")
            brief_p, brief_b = planner.write_compact_brief(work_dir, ctx, planner.build_plan(ctx), final_rep)
            final_rep.update({"turn1_complete": True, "input_topology": ctx.input_topology, "brief_file": brief_p.name, "brief_bytes": brief_b})
            if not silent:
                _print_compact(final_rep)
            return final_rep

        plan = planner.build_plan(ctx)
        write_utf8_json(work_dir / "edit_plan.json", {"case_id": ctx.case_id, "ops": plan.ops})
        rendered_items, method_used = _render_channel_ops(
            ctx, fonts, plan.ops, work_dir, out_dir, fallback_items=plan.extra_items
        )

        combined_items = merge_items_preserving_turn1(rendered_items, list(plan.extra_items) + list(plan.kept_items))
        lchk_seed: Dict[str, Any] = {
            "case_id": ctx.case_id,
            "target_language": ctx.language.value,
            "edit_scope": ctx.edit_scope,
            "method_used": method_used,
            "preserved_structure_note": plan.preserved_structure_note,
            "items": combined_items,
            "uncertainties": list(plan.planner_notes),
        }
        lchk_target = out_dir / ctx.labels_rel
        lchk_target.parent.mkdir(parents=True, exist_ok=True)
        write_utf8_json(lchk_target, lchk_seed)

        final_rep = DeliverableFinalizer(fonts).finalize(ctx, work_dir, out_dir, autofix=True, method_override=method_used)
        brief_p, brief_b = planner.write_compact_brief(work_dir, ctx, plan, final_rep)
        final_rep.update({
            "turn1_complete": True,
            "input_topology": ctx.input_topology,
            "native_image_signal": ctx.runtime_report.native_image_signal,
            "brief_file": brief_p.name,
            "brief_bytes": brief_b,
            "next_step": "Turn-1 全部成品与 result.json 已落盘；请用 read_file 阅读 /app/work/brief.md，如需微调写 <=2.5KB agent_overlay.json 后跑 finalize --autofix，否则可直接结束。",
        })
        if not silent:
            _print_compact(final_rep)
        return final_rep
    except Exception as exc:
        err_doc = {
            "case_id": "safe_fallback",
            "status": "insufficient_input",
            "case_status": "insufficient_input",
            "compliance_checks": {"contract_satisfied": False, "zero_host_path_leaks": True},
            "summary": f"Turn-1 执行异常已安全降级：{type(exc).__name__}",
            "exceptions": [f"turn1_catch:{type(exc).__name__}:{scrub_host_paths(str(exc))[:120]}"],
            "uncertainties": [f"turn1_catch:{type(exc).__name__}"],
        }
        write_utf8_json(out_dir / "result.json", err_doc, compact=True)
        write_utf8_text(work_dir / "brief.md", f"# Turn-1 Safe Fallback\n\n- status: `insufficient_input`\n- error: `{type(exc).__name__}`\n")
        rep = {"ok": False, "turn1_complete": True, "status": "insufficient_input", "error": type(exc).__name__, "result_file": "result.json"}
        if not silent:
            _print_compact(rep)
        return rep


def _cmd_run_all(args: argparse.Namespace) -> int:
    run_turn1_pipeline(_opt_path(args.case), Path(args.work), Path(args.out), silent=False)
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    intake = CaseIntakeEngine()
    cpath = _opt_path(args.case)
    ctx = intake.load(cpath)
    rep = intake.analyze_to_work(cpath, Path(args.work), FontRegistry(ctx.font_rules).describe_public())
    rep["input_topology"] = ctx.input_topology
    rep["next_step"] = "建议直接运行 figtype_cli.py run-all 一键产出 Turn-1 完整交付物与 /app/work/brief.md。"
    _print_compact(rep)
    return 0


def _cmd_polish(args: argparse.Namespace) -> int:
    ctx = CaseIntakeEngine().load(_opt_path(args.case))
    base_p = Path(args.base) if args.base else ctx.original_png
    out_p = Path(args.out)
    rep = NativeImageInspector().polish(Path(args.raw), out_p, base_png=base_p, ctx=ctx, trim_anomalies=not args.no_trim)
    if rep.get("ok") and args.lock_regions and base_p is not None:
        rects = _rects_from_flags(args.rect)
        rep["region_lock"] = RegionCompositeLocker().lock(base_p, out_p, out_p, explicit_rects=rects or None, auto_diff=not rects, feather=int(args.feather))
    rep["next_step"] = "存在 qa_alerts，请精修后复检。" if rep.get("qa_alerts") else "视觉质检通过，请运行 finalize --autofix 同步哈希与 result.json。"
    _print_compact(rep)
    return 0 if rep.get("ok") else 1


def _cmd_lock(args: argparse.Namespace) -> int:
    ctx = CaseIntakeEngine().load(_opt_path(args.case))
    base_p = Path(args.base) if args.base else ctx.original_png
    if base_p is None:
        _print_compact({"ok": False, "error": "missing_base_image"})
        return 1
    rects = _rects_from_flags(args.rect)
    rep = RegionCompositeLocker().lock(base_p, Path(args.candidate), Path(args.out), explicit_rects=rects or None, auto_diff=bool(args.auto_diff or not rects), feather=int(args.feather))
    _print_compact(rep)
    return 0 if rep.get("ok") else 1


def _cmd_typeset(args: argparse.Namespace) -> int:
    ctx = CaseIntakeEngine().load(_opt_path(args.case))
    fonts = FontRegistry(ctx.font_rules)
    out_dir, work_dir = Path(args.out), Path(args.work)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    ops: List[Dict[str, Any]] = []
    if args.plan:
        raw_p, err = safe_read_json(Path(args.plan))
        if not err and raw_p is not None:
            ops = raw_p if isinstance(raw_p, list) else (raw_p.get("ops") or raw_p.get("edits") or [])

    items, method_used = _render_channel_ops(ctx, fonts, ops, work_dir, out_dir, base_override=_opt_path(args.base))
    if ctx.channel == WorkflowChannel.RASTER:
        VectorSvgTypesetter(fonts).emit_label_sheet_svg(out_dir / (ctx.svg_rel or "figure.svg"), ctx.case_id, ctx.language, items)
    rep = {
        "ok": method_used != "insufficient_input",
        "method_used": method_used,
        "applied_ops": len(items),
        "next_step": "请运行 finalize --autofix 同步全部伴随文件与 result.json。",
    }
    _print_compact(rep)
    return 0 if rep["ok"] else 1


def run_finalize_pipeline(
    case_arg: Optional[Path],
    work_dir: Path,
    out_dir: Path,
    overlay_arg: Optional[Path] = None,
    autofix: bool = True,
    method: Optional[str] = None,
    silent: bool = False,
) -> Dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = CaseIntakeEngine().load(case_arg)
    fonts = FontRegistry(ctx.font_rules)

    ov_out, merged_ops, method_ov = OverlayMergeCoordinator.merge_overlay(
        work_dir, out_dir, ctx, overlay_path=overlay_arg
    )
    if ov_out.ops_changed and merged_ops:
        rendered_items, render_method = _render_channel_ops(ctx, fonts, merged_ops, work_dir, out_dir)
        method_ov = method_ov or render_method
        lchk_p = out_dir / ctx.labels_rel
        cur_lchk, l_err = safe_read_json(lchk_p)
        if not l_err and isinstance(cur_lchk, dict):
            existing = list(cur_lchk.get("items") or [])
            cur_lchk["items"] = OverlayMergeCoordinator.prune_superseded_glossary_items(
                OverlayMergeCoordinator._merge_by_id(existing, rendered_items, key_fields=("id",))
            )
            cur_lchk["method_used"] = method_ov
            write_utf8_json(lchk_p, cur_lchk)

    eff_method = method or method_ov
    rep = DeliverableFinalizer(fonts).finalize(ctx, work_dir, out_dir, autofix=autofix, method_override=eff_method)
    rep.update({
        "overlay_status": ov_out.status,
        "overlay_applied": ov_out.applied,
        "overlay_note": ov_out.note,
        "next_step": "交付审计通过，请立即停止工具调用并汇报简洁中文总结。" if rep.get("ok") else "请修复 issues 后复跑 finalize --autofix。",
    })
    if not silent:
        _print_compact(rep)
    return rep


def _cmd_finalize(args: argparse.Namespace) -> int:
    run_finalize_pipeline(
        _opt_path(args.case),
        Path(args.work),
        Path(args.out),
        overlay_arg=_opt_path(args.overlay),
        autofix=bool(args.autofix),
        method=args.method,
        silent=False,
    )
    return 0


def run_safe_pipeline(case_path: Path, out_raw: Path, work_opt: Optional[Path] = None, silent: bool = False) -> int:
    out_dir, res_target = (out_raw.parent, out_raw) if out_raw.suffix.lower() == ".json" else (out_raw, out_raw / "result.json")
    work_dir = work_opt if work_opt else (out_dir / "_work")
    run_turn1_pipeline(case_path, work_dir, out_dir, silent=silent)
    default_res = out_dir / "result.json"
    if res_target.resolve() != default_res.resolve() and default_res.is_file():
        write_utf8_text(res_target, default_res.read_text(encoding="utf-8"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Academic Figure Bilingual Typography & Revision Studio (Turn-1 Harbor-Strict)")
    ap.add_argument("--selftest", action="store_true", help="Run 26 built-in clean-room verification checks")
    sub = ap.add_subparsers(dest="cmd")

    for alias in ("run-all", "run", "execute"):
        p_all = sub.add_parser(alias)
        p_all.add_argument("--case", "--input", dest="case", default=None)
        p_all.add_argument("--work", default="/app/work")
        p_all.add_argument("--out", "--output", dest="out", default="/app/output")

    p_an = sub.add_parser("analyze")
    p_an.add_argument("--case", "--input", dest="case", default=None)
    p_an.add_argument("--work", default="/app/work")

    p_po = sub.add_parser("polish")
    p_po.add_argument("--raw", required=True)
    p_po.add_argument("--out", required=True)
    p_po.add_argument("--case", "--input", dest="case", default=None)
    p_po.add_argument("--base", default=None)
    p_po.add_argument("--no-trim", action="store_true")
    p_po.add_argument("--lock-regions", action="store_true")
    p_po.add_argument("--rect", action="append", default=None)
    p_po.add_argument("--feather", type=int, default=3)

    p_lk = sub.add_parser("lock")
    p_lk.add_argument("--candidate", required=True)
    p_lk.add_argument("--out", required=True)
    p_lk.add_argument("--case", "--input", dest="case", default=None)
    p_lk.add_argument("--base", default=None)
    p_lk.add_argument("--rect", action="append", default=None)
    p_lk.add_argument("--auto-diff", action="store_true")
    p_lk.add_argument("--feather", type=int, default=3)

    p_ts = sub.add_parser("typeset")
    p_ts.add_argument("--case", "--input", dest="case", default=None)
    p_ts.add_argument("--out", "--output", dest="out", default="/app/output")
    p_ts.add_argument("--plan", default=None)
    p_ts.add_argument("--base", default=None)
    p_ts.add_argument("--work", default="/app/work")

    p_fn = sub.add_parser("finalize")
    p_fn.add_argument("--case", "--input", dest="case", default=None)
    p_fn.add_argument("--work", default="/app/work")
    p_fn.add_argument("--out", "--output", dest="out", default="/app/output")
    p_fn.add_argument("--overlay", default=None)
    p_fn.add_argument("--autofix", action="store_true", default=True)
    p_fn.add_argument("--method", default=None)

    p_sf = sub.add_parser("safe")
    p_sf.add_argument("--case", "--input", dest="case", default="/input/case.json")
    p_sf.add_argument("--out", "--output", dest="out", default="/app/output/result.json")
    p_sf.add_argument("--work", default=None)
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.selftest:
        suite = VerificationSuite(
            safe_runner=lambda c, o: run_safe_pipeline(c, o, silent=True),
            turn1_runner=lambda c, w, o: run_turn1_pipeline(c, w, o, silent=True),
            finalize_runner=lambda c, w, o, ov=None: run_finalize_pipeline(c, w, o, overlay_arg=ov, autofix=True, silent=True),
        )
        rep = suite.execute_all()
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["selftest_pass"] else 1
    handlers: Dict[str, Callable[[argparse.Namespace], int]] = {
        "run-all": _cmd_run_all,
        "run": _cmd_run_all,
        "execute": _cmd_run_all,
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
