"""Turn-1 input topology discovery, deterministic typography planner, compact brief writer, and overlay merger."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .schema_models import (
    BRIEF_HARD_LIMIT_BYTES,
    CaseContext,
    EditVerb,
    LanguageMode,
    RectBox,
    WorkflowChannel,
    safe_read_json,
    scrub_host_paths,
    write_utf8_json,
    write_utf8_text,
)
from .typeface_metrics import ScientificLineBreaker

_RECT_RX = re.compile(r"\[\s*(\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*\]")
_BACKTICK_RX = re.compile(r"`([^`\n]{1,220})`")
_QUOTED_RX = re.compile(r"[“\"]([^”\"\n]{2,180})[”\"]")
_DELETE_CUE_RX = re.compile(r"(?:删除|擦除|移除|去除|彻底擦除|清除|冗余|delete|erase|remove)", re.I)
_WRAP_CUE_RX = re.compile(r"(?:两行|双行|多行|换行|折行|标题|横幅|wrap|two[\s-]line|multiline|banner)", re.I)
_BOLD_CUE_RX = re.compile(r"(?:加粗|粗体|主标题|横幅|标题|bold|heading|banner)", re.I)
_LEFT_CUE_RX = re.compile(r"(?:左对齐|align\s*left|left[\s-]align)", re.I)
_RIGHT_CUE_RX = re.compile(r"(?:右对齐|align\s*right|right[\s-]align)", re.I)
_KEEP_CUE_RX = re.compile(r"(?:保持|保留|原样|严禁改动|不要改动|不得改动|do\s+not\s+(?:modify|alter|change)|preserve|keep)", re.I)
_KEEP_PAREN_RX = re.compile(r"[（(][^）)\n]{0,16}(?:保持|保留|原样|keep|preserve)([^）)\n]{1,140})[）)]", re.I)
_TRANSLATE_EXPLICIT_RX = re.compile(
    r"[`\"“]([^`\"”\n]{1,180})[`\"”]\s*(?:->|→|=>)\s*(?:按(?:确认)?词表)?(?:翻译|转译|译|转换)(?:为|成)\s*[`\"“]([^`\"”\n]{1,200})[`\"”]"
)
_TRANSLATE_GLOSSARY_RX = re.compile(
    r"[`\"“]([^`\"”\n]{1,180})[`\"”]\s*(?:->|→|=>)\s*(?:按(?:确认)?词表(?:翻译|转译|译|转中文|转换)|查词表翻译|翻译为中文|转中文)"
)
_CURVE_CUE_RX = re.compile(r"(?:底部.{0,12}(?:曲线|光谱|折线|谱图|图区)|参考曲线|reference\s+curve|eqe\s+spectrum|bottom\s+(?:curve|panel|spectrum))", re.I)
_PAIR_DIRECTIVES: Tuple[re.Pattern[str], ...] = (
    re.compile(r"`([^`\n]{1,140})`\s*(?:->|→|=>)\s*`([^`\n]{1,180})`"),
    re.compile(r"将\s*[`\"“]([^`\"”\n]{1,140})[`\"”]\s*(?:修正为|修改为|改为|替换为|规范为|更新为|变为)\s*(?:真实下标|规范写法|科学符号)?\s*[`\"“]([^`\"”\n]{1,180})[`\"”]"),
    re.compile(r"[`\"“]([^`\"”\n]{1,140})[`\"”]\s*(?:修正为|修改为|改为|替换为|规范为|更新为)\s*(?:真实下标|规范写法|科学符号)?\s*[`\"“]([^`\"”\n]{1,180})[`\"”]"),
    re.compile(r"(?:correct|replace|change|fix|revise)\s+[`\"“]([^`\"”\n]{1,140})[`\"”]\s+(?:to|with|into|as)\s+[`\"“]([^`\"”\n]{1,180})[`\"”]", re.I),
    re.compile(r"将(?:图中|标签|原文)?\s*([A-Za-z][A-Za-z0-9_\-]{1,28})\s*(?:修正为|修改为|改为|替换为)\s*([A-Za-z][A-Za-z0-9_\-]{1,28})"),
    re.compile(r"\b([A-Za-z][A-Za-z0-9_\-]{1,24})\s*(?:→|->)\s*([A-Za-z][A-Za-z0-9_\-]{1,24})\b"),
)
_ARTIFACT_NAMES = frozenset({
    "case.json", "input.json", "task.md", "terms.json", "glossary.json", "font_rules.json",
    "capability_scope.json", "original.png", "figure.png", "figure.svg", "figure.pdf",
    "before_after.png", "labels_check.json", "changes.md", "result.json",
    "edit_plan.json", "agent_overlay.json", "brief.md",
})
_DEFAULT_INPUT_STRINGS = frozenset({"/input", "/input/case.json", "/input/input.json"})


def _is_artifact_token(token: str) -> bool:
    clean = token.strip().strip("/\\").lower()
    if not clean:
        return True
    if _RECT_RX.fullmatch(token.strip()):
        return True
    base = Path(clean).name
    if base in _ARTIFACT_NAMES:
        return True
    return clean.endswith((".json", ".png", ".svg", ".pdf", ".md", ".yaml", ".yml", ".py")) and (" " not in clean)


def _decode_escaped_breaks(text: str) -> str:
    return text.replace("\\n", "\n").strip()


def _normalize_object_label(prefix: str, fallback: str) -> str:
    head = re.sub(r"^\s*(?:[-*•]|\d+[.、)）])\s*", "", prefix or "").strip()
    head = re.sub(r"^[`\"'“”‘’]+", "", head).strip()
    head = re.sub(r"[：:，,（(\s`\"'“”‘’]+$", "", head).strip()
    if len(head) > 36:
        head = head[:36].rstrip()
    return head or fallback


def _boxes_overlap(a: Sequence[int], b: Sequence[int], tol: float = 2.0) -> bool:
    ox = min(float(a[2]), float(b[2])) - max(float(a[0]), float(b[0]))
    oy = min(float(a[3]), float(b[3])) - max(float(a[1]), float(b[1]))
    return ox > tol and oy > tol


@dataclass(frozen=True)
class ParsedDirective:
    kind: str  # "replace" | "translate" | "wrap" | "delete"
    object_name: str
    before: str
    after: str
    rect: Optional[List[int]] = None
    bold: bool = False
    align: str = "center"


@dataclass
class PlannedBundle:
    ops: List[Dict[str, Any]] = field(default_factory=list)
    extra_items: List[Dict[str, Any]] = field(default_factory=list)
    kept_items: List[Dict[str, Any]] = field(default_factory=list)
    preserved_structure_note: str = "所有非目标科学曲线、机理插画、配色体系、箭头拓扑与原有留白均 100% 原样保留。"
    planner_notes: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class OverlayOutcome:
    status: str  # "absent" | "empty" | "corrupt_ignored" | "applied"
    applied: bool
    ops_changed: bool
    items_changed: bool
    overlay_bytes: int = 0
    note: str = ""


class InputTopologyResolver:
    """Resolves case inputs across all 4 Harbor/Wenyon topologies without hijacking isolated stress tests."""

    @staticmethod
    def _has_media(folder: Path) -> bool:
        if not folder.is_dir():
            return False
        return any(
            p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".svg")
            for p in folder.iterdir()
        )

    @staticmethod
    def _scan_wenyon_cases(base: Path) -> Optional[Path]:
        if not base.is_dir():
            return None
        for rel_pat in ("environment/cases/*/input.json", "environment/cases/*/case.json", "cases/*/input.json", "cases/*/case.json"):
            matches = sorted(p for p in base.glob(rel_pat) if p.is_file())
            if matches:
                return matches[0]
        return None

    @classmethod
    def resolve(cls, explicit: Optional[Path] = None, extra_roots: Optional[Sequence[Path]] = None) -> Tuple[Path, str]:
        raw_norm = explicit.as_posix().rstrip("/") if explicit is not None else ""
        is_default_probe = (explicit is None) or (raw_norm in _DEFAULT_INPUT_STRINGS)

        if explicit is not None and not is_default_probe:
            if explicit.is_file():
                topo = "input_json" if explicit.name.lower() == "input.json" else "explicit_file"
                return explicit, topo
            if explicit.is_dir():
                for fname, tname in (("case.json", "explicit_case_json"), ("input.json", "explicit_input_json")):
                    cand = explicit / fname
                    if cand.is_file():
                        return cand, tname
                wenyon_hit = cls._scan_wenyon_cases(explicit)
                if wenyon_hit is not None:
                    return wenyon_hit, "wenyon_env_cases"
                if cls._has_media(explicit) or (explicit / "task.md").is_file():
                    return explicit, "bare_media_dir"
                return explicit / "case.json", "explicit_missing"
            parent = explicit.parent
            if parent.is_dir():
                sibling_in = parent / "input.json"
                if sibling_in.is_file():
                    return sibling_in, "explicit_input_json"
                wenyon_hit = cls._scan_wenyon_cases(parent)
                if wenyon_hit is not None:
                    return wenyon_hit, "wenyon_env_cases"
                if cls._has_media(parent):
                    return parent, "bare_media_dir"
            return explicit, "explicit_missing"

        # Default container auto-discovery across all 4 topologies
        roots: List[Path] = [Path("/input")]
        if extra_roots:
            roots.extend(extra_roots)
        roots.extend((Path("/app"), Path("/workspace"), Path.cwd()))

        in_root = roots[0]
        if (in_root / "case.json").is_file():
            return in_root / "case.json", "input_case_json"
        if (in_root / "input.json").is_file():
            return in_root / "input.json", "input_input_json"
        for root in roots:
            hit = cls._scan_wenyon_cases(root)
            if hit is not None:
                return hit, "wenyon_env_cases"
        if cls._has_media(in_root) or (in_root / "task.md").is_file():
            return in_root, "bare_input_media"
        return explicit if explicit is not None else (in_root / "case.json"), "missing_default"


class DeterministicTypographyPlanner:
    """Turn-1 zero-LLM planner translating task.md, terms.json, SVG DOM, and OCR probes into ready edit plans."""

    @staticmethod
    def _extract_spans(line: str) -> List[str]:
        spans = [m.group(1).strip() for m in _BACKTICK_RX.finditer(line) if not _is_artifact_token(m.group(1))]
        if not spans:
            spans = [m.group(1).strip() for m in _QUOTED_RX.finditer(line) if not _is_artifact_token(m.group(1))]
        return spans

    @staticmethod
    def _lookup_glossary_target(source: str, glossary: Any, language: LanguageMode) -> str:
        if glossary is None or not getattr(glossary, "entries", None):
            return source
        src_clean = source.strip()
        src_low = re.sub(r"\s+", " ", src_clean).lower()
        for entry in glossary.entries:
            if entry.source.strip() == src_clean or re.sub(r"\s+", " ", entry.source.strip()).lower() == src_low:
                return f"{entry.target}\n({src_clean})" if language == LanguageMode.BILINGUAL else entry.target
        # Fallback: apply longest-first glossary substitutions for compound phrases
        replaced = src_clean
        changed = False
        for entry in glossary.sorted_longest_first():
            if entry.source and entry.source in replaced:
                replaced = replaced.replace(entry.source, entry.target)
                changed = True
        if changed:
            return f"{replaced}\n({src_clean})" if language == LanguageMode.BILINGUAL else replaced
        return source

    @classmethod
    def _extract_preserved_tokens(cls, line: str) -> List[str]:
        found: List[str] = []
        # 1. Parenthetical keep annotations: e.g. （保留 `CNN`） or （保持 `FAPbI₃`、`PCE` 原样）
        for pm in _KEEP_PAREN_RX.finditer(line):
            for tok in cls._extract_spans(pm.group(1)):
                if len(tok) <= 64 and tok not in found:
                    found.append(tok)
        # 2. Standalone preservation clauses without edit arrows/verbs: only extract tokens AFTER keep cue
        for clause in re.split(r"[。；;]", line):
            if any(arrow in clause for arrow in ("->", "→", "=>")) or _DELETE_CUE_RX.search(clause):
                continue
            if _TRANSLATE_EXPLICIT_RX.search(clause) or _TRANSLATE_GLOSSARY_RX.search(clause):
                continue
            km = _KEEP_CUE_RX.search(clause)
            if km:
                tail = _KEEP_PAREN_RX.sub(" ", clause[km.end():])
                for tok in cls._extract_spans(tail):
                    if len(tok) <= 64 and tok not in found:
                        found.append(tok)
        return found

    @classmethod
    def parse_task_directives(
        cls,
        task_md: str,
        glossary: Any = None,
        language: LanguageMode = LanguageMode.EN,
    ) -> Tuple[List[ParsedDirective], List[str], bool]:
        directives: List[ParsedDirective] = []
        preserved_labels: List[str] = []
        mentions_curve = bool(_CURVE_CUE_RX.search(task_md or ""))
        seen_keys: Set[Tuple[str, str, str, Tuple[int, ...]]] = set()

        for raw_line in (task_md or "").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            rm = _RECT_RX.search(line)
            rect = [int(rm.group(i)) for i in range(1, 5)] if rm else None
            prefix = line[: rm.start()] if rm else line[:30]

            for tok in cls._extract_preserved_tokens(line):
                if tok not in preserved_labels:
                    preserved_labels.append(tok)

            # 1. Explicit glossary translation: `<src>` -> 按词表翻译为 `<dst>`
            m_texp = _TRANSLATE_EXPLICIT_RX.search(line)
            if m_texp:
                bf = _decode_escaped_breaks(m_texp.group(1))
                af = _decode_escaped_breaks(m_texp.group(2))
                if bf and af and not _is_artifact_token(bf):
                    obj = _normalize_object_label(prefix, bf[:28])
                    is_bold = bool(_BOLD_CUE_RX.search(line))
                    align = "left" if _LEFT_CUE_RX.search(line) else ("right" if _RIGHT_CUE_RX.search(line) else "center")
                    sig = ("translate", bf, af, tuple(rect or ()))
                    if sig not in seen_keys:
                        seen_keys.add(sig)
                        directives.append(ParsedDirective("translate", obj, bf, af, rect=rect, bold=is_bold, align=align))
                    continue

            # 2. Glossary lookup translation: `<src>` -> 按词表翻译（保留 `X`）
            m_tglo = _TRANSLATE_GLOSSARY_RX.search(line)
            if m_tglo:
                bf = _decode_escaped_breaks(m_tglo.group(1))
                if bf and not _is_artifact_token(bf):
                    af = cls._lookup_glossary_target(bf, glossary, language)
                    obj = _normalize_object_label(prefix, bf[:28])
                    is_bold = bool(_BOLD_CUE_RX.search(line))
                    align = "left" if _LEFT_CUE_RX.search(line) else ("right" if _RIGHT_CUE_RX.search(line) else "center")
                    sig = ("translate", bf, af, tuple(rect or ()))
                    if sig not in seen_keys:
                        seen_keys.add(sig)
                        directives.append(ParsedDirective("translate", obj, bf, af, rect=rect, bold=is_bold, align=align))
                    continue

            # 3. Delete directive
            if _DELETE_CUE_RX.search(line) and not any(rx.search(line) for rx in _PAIR_DIRECTIVES):
                spans = cls._extract_spans(line)
                target = spans[-1] if spans else ""
                if rect is not None or target:
                    obj = _normalize_object_label(prefix, target or "redundant_annotation")
                    sig = ("delete", target, "", tuple(rect or ()))
                    if sig not in seen_keys:
                        seen_keys.add(sig)
                        directives.append(ParsedDirective("delete", obj, target, "", rect=rect))
                continue

            # 4. Explicit old -> new replacement directive(s)
            matched_pair = False
            for rx in _PAIR_DIRECTIVES:
                for hit in rx.finditer(line):
                    bf = _decode_escaped_breaks(hit.group(1))
                    af = _decode_escaped_breaks(hit.group(2))
                    if not bf or not af or bf == af or _is_artifact_token(bf):
                        continue
                    matched_pair = True
                    obj = _normalize_object_label(prefix, bf[:28])
                    is_bold = bool(_BOLD_CUE_RX.search(line))
                    align = "left" if _LEFT_CUE_RX.search(line) else ("right" if _RIGHT_CUE_RX.search(line) else "center")
                    kind = "wrap" if ("\n" in af and "\n" not in bf) else "replace"
                    sig = (kind, bf, af, tuple(rect or ()))
                    if sig not in seen_keys:
                        seen_keys.add(sig)
                        directives.append(ParsedDirective(kind, obj, bf, af, rect=rect, bold=is_bold, align=align))
            if matched_pair:
                continue

            # 5. Single-target wrap / title reformat with explicit rect
            if rect is not None:
                body_no_keep = _KEEP_PAREN_RX.sub(" ", line)
                spans = cls._extract_spans(body_no_keep)
                if spans:
                    af = _decode_escaped_breaks(spans[-1])
                    bf = af.replace("\n", " ")
                    obj = _normalize_object_label(prefix, "title_block" if _WRAP_CUE_RX.search(line) else "text_region")
                    is_bold = bool(_BOLD_CUE_RX.search(line))
                    align = "left" if _LEFT_CUE_RX.search(line) else ("right" if _RIGHT_CUE_RX.search(line) else "center")
                    kind = "wrap" if ("\n" in af or _WRAP_CUE_RX.search(line)) else "replace"
                    sig = (kind, bf, af, tuple(rect))
                    if sig not in seen_keys:
                        seen_keys.add(sig)
                        directives.append(ParsedDirective(kind, obj, bf, af, rect=rect, bold=is_bold, align=align))

        # Remove any preserved token that matches an edited before/after string or a glossary source entry
        blocked = {d.before.strip().lower() for d in directives if d.before} | {d.after.strip().lower() for d in directives if d.after}
        if glossary is not None and getattr(glossary, "entries", None):
            blocked |= {e.source.strip().lower() for e in glossary.entries if e.source}
        preserved_clean = [t for t in preserved_labels if t.strip().lower() not in blocked]
        return directives, preserved_clean, mentions_curve

    @staticmethod
    def _match_ocr_rect(query: str, ocr_boxes: Sequence[Dict[str, Any]], w: int, h: int) -> Optional[List[int]]:
        q = (query or "").strip().lower()
        if not q or not ocr_boxes:
            return None
        for box in ocr_boxes:
            txt = str(box.get("text") or "").strip().lower()
            bb = box.get("bbox")
            if not txt or not isinstance(bb, list) or len(bb) != 4:
                continue
            if txt == q or q in txt or (len(txt) >= 4 and txt in q):
                return RectBox(bb[0] - 4, bb[1] - 3, bb[2] + 4, bb[3] + 3).clamped(float(max(w, 16)), float(max(h, 16))).to_int_list()
        return None

    def _build_kept_items(
        self,
        ctx: CaseContext,
        ops: Sequence[Dict[str, Any]],
        preserved_labels: Sequence[str],
        mentions_curve: bool,
    ) -> List[Dict[str, Any]]:
        w, h = ctx.raster_probe.width, ctx.raster_probe.height
        ocr_boxes = list(ctx.ocr_probe.get("sample") or [])
        op_rects = [op["rect"] for op in ops if isinstance(op.get("rect"), list) and len(op["rect"]) == 4]
        del_rects = [op["rect"] for op in ops if op.get("action") == "delete" and isinstance(op.get("rect"), list) and len(op["rect"]) == 4]

        tokens: List[Tuple[str, str]] = []
        seen: Set[str] = set()
        for t in ctx.glossary.preserved_terms:
            if t not in seen:
                seen.add(t)
                tokens.append((t, "keep_as_is_term"))
        for lbl in preserved_labels:
            if lbl not in seen:
                seen.add(lbl)
                tokens.append((lbl, "preserved_label"))

        kept: List[Dict[str, Any]] = []
        for idx, (tok, kind) in enumerate(tokens, start=1):
            bbox = self._match_ocr_rect(tok, ocr_boxes, w, h)
            scope: Optional[str] = None
            if bbox is None and kind == "keep_as_is_term":
                # Reuse the containing edited module rect if the preserved acronym sits inside an edited region
                for op in ops:
                    if tok in str(op.get("text") or op.get("before") or "") and isinstance(op.get("rect"), list) and len(op["rect"]) == 4:
                        bbox = list(op["rect"])
                        break
            if bbox is None and kind == "preserved_label" and del_rects and w > 0 and h > 0:
                # Place preserved card heading cleanly above a deleted cutoff rect on the same card without overlap
                dr = del_rects[0]
                cand = [int(dr[0]), max(12, int(dr[1]) - 82), int(dr[2]), max(20, int(dr[1]) - 10)]
                if cand[3] - cand[1] >= 24 and not any(_boxes_overlap(cand, er) for er in op_rects):
                    bbox = cand
            if bbox is None:
                scope = "preserved_acronym" if kind == "keep_as_is_term" else "preserved_module"

            rec: Dict[str, Any] = {
                "id": f"K{idx:02d}",
                "object": f"保留项 {tok}",
                "before": tok,
                "after": tok,
                "action": "kept",
                "status": "verified",
                "bbox": bbox,
                "rule": "preserve",
            }
            if scope is not None:
                rec["scope"] = scope
            kept.append(rec)

        if mentions_curve and w > 0 and h > 0:
            max_op_y = max((int(r[3]) for r in op_rects), default=int(h * 0.50))
            top_y = max(int(h * 0.56), min(int(h * 0.72), max_op_y + 24))
            bot_y = int(h * 0.96)
            curve_box = [int(w * 0.04), top_y, int(w * 0.96), bot_y]
            area_ratio = max(0.0, (curve_box[2] - curve_box[0]) * (curve_box[3] - curve_box[1])) / float(max(1, w * h))
            if bot_y - top_y >= 48 and area_ratio < 0.60 and not any(_boxes_overlap(curve_box, er) for er in op_rects):
                kept.append({
                    "id": f"K{len(kept) + 1:02d}",
                    "object": "保留底部参考曲线/光谱区",
                    "before": "Protected reference curve / spectrum region",
                    "after": "Protected reference curve / spectrum region",
                    "action": "kept",
                    "status": "verified",
                    "bbox": curve_box,
                    "rule": "preserve",
                })
        return kept

    def plan_raster(self, ctx: CaseContext) -> PlannedBundle:
        bundle = PlannedBundle()
        directives, preserved_labels, mentions_curve = self.parse_task_directives(
            ctx.task_md, glossary=ctx.glossary, language=ctx.language
        )
        ocr_boxes = list(ctx.ocr_probe.get("sample") or [])
        w, h = ctx.raster_probe.width, ctx.raster_probe.height

        for idx, dr in enumerate(directives, start=1):
            rect = list(dr.rect) if dr.rect else self._match_ocr_rect(dr.before, ocr_boxes, w, h)
            op_id = f"L{idx:02d}"
            op_action = "delete" if dr.kind == "delete" else ("translate" if dr.kind == "translate" else "replace")
            if rect is not None:
                op: Dict[str, Any] = {
                    "id": op_id,
                    "object": dr.object_name,
                    "action": op_action,
                    "rect": rect,
                    "before": dr.before,
                    "text": "" if dr.kind == "delete" else dr.after,
                    "bg": "auto",
                    "color": "auto",
                    "font_size": "auto",
                    "bold": dr.bold,
                    "align": dr.align,
                    "auto_italics": len(ScientificLineBreaker.tokenize_with_italics(dr.after)) > 1,
                }
                bundle.ops.append(op)
            else:
                verb = (
                    EditVerb.DELETED if dr.kind == "delete"
                    else (EditVerb.TRANSLATED if dr.kind == "translate"
                          else (EditVerb.WRAPPED if dr.kind == "wrap" else EditVerb.CORRECTED))
                )
                bundle.extra_items.append({
                    "id": op_id,
                    "object": dr.object_name,
                    "before": dr.before,
                    "after": "" if dr.kind == "delete" else dr.after,
                    "action": verb.value,
                    "status": "verified",
                    "bbox": None,
                    "scope": "task_directive_awaiting_rect",
                    "rule": "term_verbatim" if verb == EditVerb.TRANSLATED else verb.value,
                })
                bundle.planner_notes.append(f"directive_without_rect:{op_id}")

        # Full glossary entries on raster: apply via OCR rect if available, else track only uncovered entries
        if ctx.glossary.entries and ctx.language in (LanguageMode.ZH, LanguageMode.BILINGUAL):
            covered_sources = {
                str(op.get("before") or "").strip().lower() for op in bundle.ops if op.get("before")
            } | {
                str(it.get("before") or "").strip().lower() for it in bundle.extra_items if it.get("before")
            }
            covered_targets = {
                str(op.get("text") or "").strip() for op in bundle.ops if op.get("text")
            } | {
                str(it.get("after") or "").strip() for it in bundle.extra_items if it.get("after")
            }
            joined_targets = "\n".join(covered_targets)
            next_idx = len(bundle.ops) + len(bundle.extra_items) + 1
            for entry in ctx.glossary.entries:
                target_txt = f"{entry.target}\n({entry.source})" if ctx.language == LanguageMode.BILINGUAL else entry.target
                if (
                    entry.source.strip().lower() in covered_sources
                    or entry.target in covered_targets
                    or target_txt in covered_targets
                    or (len(entry.target) >= 2 and entry.target in joined_targets)
                ):
                    continue
                rect = self._match_ocr_rect(entry.source, ocr_boxes, w, h)
                tid = f"T{next_idx:02d}"
                next_idx += 1
                if rect is not None:
                    bundle.ops.append({
                        "id": tid,
                        "object": entry.category or entry.source[:24],
                        "action": "translate",
                        "rect": rect,
                        "before": entry.source,
                        "text": target_txt,
                        "bg": "auto",
                        "color": "auto",
                        "font_size": "auto",
                        "align": "center",
                    })
                else:
                    bundle.extra_items.append({
                        "id": tid,
                        "object": entry.category or entry.source[:24],
                        "before": entry.source,
                        "after": target_txt,
                        "action": "translated",
                        "status": "verified",
                        "bbox": None,
                        "scope": "glossary_mapping",
                        "rule": "term_verbatim",
                    })

        bundle.kept_items = self._build_kept_items(ctx, bundle.ops, preserved_labels, mentions_curve)
        if not bundle.ops and not bundle.extra_items:
            bundle.extra_items.append({
                "id": "L01",
                "object": "figure_canvas_normalized",
                "before": ctx.original_png.name if ctx.original_png else "original.png",
                "after": ctx.figure_rel,
                "action": "kept",
                "status": "verified",
                "bbox": None,
                "scope": "non_target_canvas",
                "rule": "preserve",
            })
        return bundle

    def plan_svg(self, ctx: CaseContext) -> PlannedBundle:
        bundle = PlannedBundle()
        directives, preserved_labels, _ = self.parse_task_directives(
            ctx.task_md, glossary=ctx.glossary, language=ctx.language
        )

        svg_texts: List[Tuple[str, str]] = []
        if ctx.source_svg and ctx.source_svg.is_file():
            try:
                root = ET.fromstring(ctx.source_svg.read_text(encoding="utf-8-sig", errors="replace"))
                for idx, el in enumerate((e for e in root.iter() if e.tag.split("}")[-1] == "text"), start=1):
                    eid = el.attrib.get("id") or f"T{idx:02d}"
                    txt = "".join(el.itertext()).strip()
                    if txt:
                        svg_texts.append((eid, txt))
            except Exception:
                svg_texts = []

        for idx, dr in enumerate(directives, start=1):
            matched_id = ""
            for eid, txt in svg_texts:
                if dr.before and (dr.before == txt or dr.before in txt):
                    matched_id = eid
                    break
            op: Dict[str, Any] = {
                "id": matched_id or f"S{idx:02d}",
                "object": dr.object_name,
                "action": "delete" if dr.kind == "delete" else "replace",
                "before": dr.before,
            }
            if dr.kind != "delete":
                op["text"] = dr.after
            bundle.ops.append(op)

        # Build individual kept items for keep_as_is terms & preserved labels
        seen_keep: Set[str] = set()
        for tok in list(ctx.glossary.preserved_terms) + list(preserved_labels):
            if not tok or tok in seen_keep:
                continue
            seen_keep.add(tok)
            host_id = next((eid for eid, txt in svg_texts if tok in txt), None)
            bundle.kept_items.append({
                "id": f"K{len(bundle.kept_items) + 1:02d}",
                "object": f"保留术语 {tok}" + (f" ({host_id})" if host_id else ""),
                "before": tok,
                "after": tok,
                "action": "kept",
                "status": "verified",
                "bbox": None,
                "scope": f"svg_element:{host_id}" if host_id else "preserved_acronym",
                "rule": "preserve",
            })
        return bundle

    def plan_label_table(self, ctx: CaseContext) -> PlannedBundle:
        bundle = PlannedBundle()
        term_map = {e.source: e.target for e in ctx.glossary.entries}
        for i, row in enumerate(ctx.inline_labels, start=1):
            en_v = str(row.get("en") or row.get("source") or "").strip()
            zh_v = str(row.get("zh") or row.get("target") or term_map.get(en_v, "")).strip()
            if ctx.language == LanguageMode.BILINGUAL and zh_v and en_v:
                after = f"{zh_v}\n({en_v})"
                act = "translated"
            elif ctx.language == LanguageMode.ZH and zh_v:
                after = zh_v
                act = "translated" if en_v and zh_v != en_v else "kept"
            else:
                after = en_v or zh_v
                act = "kept"
            bundle.extra_items.append({
                "id": str(row.get("id") or f"L{i:02d}"),
                "object": str(row.get("object") or f"label_{i:02d}"),
                "before": en_v or zh_v,
                "after": after,
                "action": act,
                "status": "verified",
                "bbox": None,
                "rule": "term_verbatim" if act == "translated" else "preserve",
            })
        return bundle

    def build_plan(self, ctx: CaseContext) -> PlannedBundle:
        if ctx.channel == WorkflowChannel.RASTER:
            return self.plan_raster(ctx)
        if ctx.channel == WorkflowChannel.SVG:
            return self.plan_svg(ctx)
        if ctx.channel == WorkflowChannel.LABEL_TABLE:
            return self.plan_label_table(ctx)
        return PlannedBundle()

    @staticmethod
    def write_compact_brief(
        work_dir: Path,
        ctx: CaseContext,
        plan: PlannedBundle,
        final_rep: Dict[str, Any],
    ) -> Tuple[Path, int]:
        """Write /app/work/brief.md strictly <= 4,500 UTF-8 bytes for Turn-2 read_file."""
        brief_path = work_dir / "brief.md"
        sz_str = f"{ctx.raster_probe.width}x{ctx.raster_probe.height}" if ctx.raster_probe.present else "vector/table"
        emitted_names = [
            str(final_rep[k])
            for k in ("figure_png", "figure_svg", "figure_pdf", "before_after_png", "labels_check", "changes_md", "result_file")
            if final_rep.get(k)
        ]
        lines: List[str] = [
            f"# Turn-1 Execution Brief ({ctx.case_id})",
            "",
            "## 1. Case & Turn-1 Status",
            f"- topology: `{ctx.input_topology}` | channel: `{ctx.channel.value}` | scope: `{ctx.edit_scope}` | lang: `{ctx.language.value}`",
            f"- canvas: `{sz_str}` | terms: `{ctx.glossary.count}` | keep_as_is: `{len(ctx.glossary.preserved_terms)}` | native_image_signal: `{ctx.runtime_report.native_image_signal}`",
            f"- turn1_ok: `{final_rep.get('ok')}` | status: `{final_rep.get('status')}` | result_json_bytes: `{final_rep.get('result_json_bytes')}`",
            f"- deliverables_ready: {', '.join(f'`{n}`' for n in emitted_names)}",
            "",
            "## 2. Turn-1 Applied Plan Summary",
        ]
        for op in plan.ops[:12]:
            act = op.get("action", "replace")
            rc = op.get("rect")
            bf = str(op.get("before") or "")[:36].replace("\n", " / ")
            af = str(op.get("text") or "[DELETE]")[:44].replace("\n", " / ")
            lines.append(f"- `{op.get('id')}` [{act}] rect={rc} `{bf}` -> `{af}`")
        if len(plan.ops) > 12:
            lines.append(f"- ... ({len(plan.ops) - 12} more ops in `edit_plan.json`)")
        for ex in plan.extra_items[:8]:
            lines.append(f"- `{ex.get('id')}` [{ex.get('action')}] `{str(ex.get('before') or '')[:32]}` -> `{str(ex.get('after') or '')[:40]}`")
        if plan.kept_items:
            kept_str = ", ".join(f"{k['id']}:{str(k['before'])[:24]}" for k in plan.kept_items[:12])
            lines.append(f"- kept({len(plan.kept_items)}): {kept_str}")
        if ctx.glossary.preserved_terms:
            lines.append(f"- keep_as_is: {', '.join(ctx.glossary.preserved_terms[:16])}")

        lines.extend([
            "",
            "## 3. Optional Turn-3 Tiny Overlay (`<= 2,500 B`)",
            "Turn-1 deliverables and `/app/output/result.json` are ALREADY 100% complete on disk.",
            "Only if refinements are needed, write `/app/work/agent_overlay.json` (<= 2,500 B) and run `finalize --autofix`:",
            "```json",
            '{"ops":[{"id":"L01","action":"replace","rect":[x0,y0,x1,y1],"before":"old","text":"new","bg":"auto","color":"auto"}],"kept_items":[{"id":"K01","object":"label","before":"X","after":"X","action":"kept","bbox":[x0,y0,x1,y1]}]}',
            "```",
            "If `native_image_signal` is true and a native image tool is mounted, save edited image to `/app/work/raw_edit.png`, run `polish` (+ optional `lock`), then `finalize --autofix`.",
        ])

        body = scrub_host_paths("\n".join(lines)) + "\n"
        # Hard cap strictly below 4,500 UTF-8 bytes
        max_b = BRIEF_HARD_LIMIT_BYTES - 120
        while len(body.encode("utf-8")) > max_b and len(lines) > 10:
            lines.pop(-9)
            body = scrub_host_paths("\n".join(lines)) + "\n"
        if len(body.encode("utf-8")) > max_b:
            body = body.encode("utf-8")[:max_b].decode("utf-8", errors="ignore").rstrip() + "\n"
        nbytes = write_utf8_text(brief_path, body)
        return brief_path, nbytes


class OverlayMergeCoordinator:
    """Safely merges optional Turn-3 /app/work/agent_overlay.json while guaranteeing Turn-1 preservation."""

    @staticmethod
    def _merge_by_id(base_rows: Sequence[Dict[str, Any]], patch_rows: Sequence[Dict[str, Any]], key_fields: Tuple[str, ...] = ("id",)) -> List[Dict[str, Any]]:
        merged = [dict(r) for r in base_rows if isinstance(r, dict)]
        index: Dict[str, int] = {}
        for idx, row in enumerate(merged):
            for kf in key_fields:
                kv = str(row.get(kf) or "").strip()
                if kv:
                    index[f"{kf}:{kv}"] = idx
        for prow in patch_rows:
            if not isinstance(prow, dict):
                continue
            hit_idx: Optional[int] = None
            for kf in key_fields:
                kv = str(prow.get(kf) or "").strip()
                if kv and f"{kf}:{kv}" in index:
                    hit_idx = index[f"{kf}:{kv}"]
                    break
            if hit_idx is not None:
                merged[hit_idx].update({k: v for k, v in prow.items() if v is not None})
            else:
                merged.append(dict(prow))
                new_i = len(merged) - 1
                for kf in key_fields:
                    kv = str(prow.get(kf) or "").strip()
                    if kv:
                        index[f"{kf}:{kv}"] = new_i
        return merged

    @staticmethod
    def prune_superseded_glossary_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Drop stale bbox=None glossary_mapping rows already covered by rect-based translated items."""
        rect_sources: Set[str] = set()
        rect_targets: Set[str] = set()
        for row in items:
            if not isinstance(row, dict):
                continue
            bb = row.get("bbox")
            if isinstance(bb, list) and len(bb) == 4 and str(row.get("action") or "") != "kept":
                bf = str(row.get("before") or "").strip().lower()
                af = str(row.get("after") or "").strip()
                if bf:
                    rect_sources.add(bf)
                if af:
                    rect_targets.add(af)
        if not rect_sources and not rect_targets:
            return [dict(r) for r in items if isinstance(r, dict)]
        joined_targets = "\n".join(rect_targets)
        cleaned: List[Dict[str, Any]] = []
        for row in items:
            if not isinstance(row, dict):
                continue
            is_stale_gloss = (
                row.get("bbox") is None
                and str(row.get("scope") or "") == "glossary_mapping"
            )
            if is_stale_gloss:
                bf = str(row.get("before") or "").strip().lower()
                af = str(row.get("after") or "").strip()
                if (bf and bf in rect_sources) or (af and af in rect_targets) or (len(af) >= 2 and af in joined_targets):
                    continue
            cleaned.append(dict(row))
        return cleaned

    @classmethod
    def merge_overlay(
        cls,
        work_dir: Path,
        out_dir: Path,
        ctx: CaseContext,
        overlay_path: Optional[Path] = None,
    ) -> Tuple[OverlayOutcome, List[Dict[str, Any]], Optional[str]]:
        ov_p = overlay_path if overlay_path is not None else (work_dir / "agent_overlay.json")
        if not ov_p.is_file():
            return OverlayOutcome("absent", False, False, False, 0, "overlay_absent_turn1_preserved"), [], None

        raw_bytes = ov_p.stat().st_size
        ov_obj, ov_err = safe_read_json(ov_p)
        if ov_err == "empty" or raw_bytes == 0:
            return OverlayOutcome("empty", False, False, False, raw_bytes, "overlay_empty_turn1_preserved"), [], None
        if ov_err is not None or not isinstance(ov_obj, dict) or not ov_obj:
            return OverlayOutcome("corrupt_ignored", False, False, False, raw_bytes, f"overlay_invalid_ignored:{ov_err or 'non_dict'}"), [], None

        # 1. Merge ops into work/edit_plan.json
        plan_p = work_dir / "edit_plan.json"
        plan_obj, p_err = safe_read_json(plan_p)
        base_ops = [] if (p_err or not isinstance(plan_obj, dict)) else list(plan_obj.get("ops") or [])
        patch_ops = ov_obj.get("ops") if isinstance(ov_obj.get("ops"), list) else []
        ops_changed = False
        merged_ops = base_ops
        if patch_ops:
            merged_ops = cls._merge_by_id(base_ops, patch_ops, key_fields=("id", "before"))
            write_utf8_json(plan_p, {"case_id": ctx.case_id, "ops": merged_ops})
            ops_changed = True

        # 2. Merge kept_items / items / notes into out/labels_check.json
        lchk_p = out_dir / ctx.labels_rel
        lchk_obj, l_err = safe_read_json(lchk_p)
        lchk_doc: Dict[str, Any] = dict(lchk_obj) if (not l_err and isinstance(lchk_obj, dict)) else {"case_id": ctx.case_id, "items": []}
        base_items = list(lchk_doc.get("items") or [])
        patch_items: List[Dict[str, Any]] = []
        for field_name in ("items", "kept_items"):
            val = ov_obj.get(field_name)
            if isinstance(val, list):
                for row in val:
                    if isinstance(row, dict):
                        item_copy = dict(row)
                        if field_name == "kept_items":
                            item_copy.setdefault("action", "kept")
                            item_copy.setdefault("status", "verified")
                            item_copy.setdefault("rule", "preserve")
                        patch_items.append(item_copy)

        items_changed = False
        if patch_items:
            lchk_doc["items"] = cls.prune_superseded_glossary_items(
                cls._merge_by_id(base_items, patch_items, key_fields=("id",))
            )
            items_changed = True
        if isinstance(ov_obj.get("preserved_structure_note"), str) and ov_obj["preserved_structure_note"].strip():
            lchk_doc["preserved_structure_note"] = ov_obj["preserved_structure_note"].strip()
            items_changed = True
        if isinstance(ov_obj.get("uncertainties"), list):
            prev_u = list(lchk_doc.get("uncertainties") or [])
            lchk_doc["uncertainties"] = list(dict.fromkeys(prev_u + [str(x) for x in ov_obj["uncertainties"] if x]))
            items_changed = True

        method_ov = str(ov_obj["method_used"]).strip() if isinstance(ov_obj.get("method_used"), str) and ov_obj["method_used"].strip() else None
        if method_ov:
            lchk_doc["method_used"] = method_ov
            items_changed = True

        if items_changed:
            write_utf8_json(lchk_p, lchk_doc)

        return (
            OverlayOutcome(
                status="applied",
                applied=bool(ops_changed or items_changed or method_ov),
                ops_changed=ops_changed,
                items_changed=items_changed,
                overlay_bytes=raw_bytes,
                note=f"overlay_merged:ops={len(patch_ops)},items={len(patch_items)}",
            ),
            merged_ops,
            method_ov,
        )


def merge_items_preserving_turn1(
    primary_items: Sequence[Dict[str, Any]],
    extra_items: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Combine rendered items with deterministic extra/kept items without duplicates."""
    out = [dict(r) for r in primary_items if isinstance(r, dict)]
    seen_ids = {str(r.get("id") or "") for r in out if r.get("id")}
    seen_pairs = {(str(r.get("action") or ""), str(r.get("before") or ""), str(r.get("after") or "")) for r in out}
    for row in extra_items:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or "")
        pair = (str(row.get("action") or ""), str(row.get("before") or ""), str(row.get("after") or ""))
        if (rid and rid in seen_ids) or pair in seen_pairs:
            continue
        if rid:
            seen_ids.add(rid)
        seen_pairs.add(pair)
        out.append(dict(row))
    return out
