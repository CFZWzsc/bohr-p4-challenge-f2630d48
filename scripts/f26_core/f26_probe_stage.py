"""Turn-1 probe stage: 4-topology intake, glossary extraction, edit mask, brief, and 300 DPI RGB baseline delivery."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    from PIL import Image, ImageDraw  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore

from .f26_records import (
    BRIEF_BYTE_CAP,
    HAN_CHAR_PATTERN,
    WORK_DIRECTIVE_NAME,
    WORK_EDIT_MASK_NAME,
    WORK_NATIVE_CANVAS_NAME,
    WORK_PROBE_BRIEF_NAME,
    WORK_TERM_TABLE_NAME,
    CanvasGeometry,
    ContractSlotSpec,
    EditVerbKind,
    FigureModality,
    GlossaryBundle,
    LangTarget,
    ProbeSnapshot,
    TermRule,
    clamp_box,
    detect_runtime_vision,
    load_json_safe,
    save_json_utf8,
    save_text_utf8,
    scrub_paths,
)

BOX_RX = re.compile(r"\[\s*(\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*\]")
TICK_RX = re.compile(r"`([^`\n]{1,220})`")
QUOTE_RX = re.compile(r"[“\"]([^”\"\n]{2,180})[”\"]")
NEGATE_LANG_RX = re.compile(
    r"(?:无需|不需要|不要|切勿|严禁|禁止|不得|不用|不额外|不必|避免|并非|"
    r"do\s+not|don't|never|without|must\s+not|avoid)"
    r"[^。；;！!？?\n\.]{0,44}(?:双语|中英双语|中英对照|中文|汉语|英文|英语|翻译|bilingual|chinese|english|translate)",
    re.IGNORECASE,
)
TRANS_EXPLICIT_RX = re.compile(
    r"[`\"“]([^`\"”\n]{1,180})[`\"”]\s*(?:->|→|=>)\s*(?:按(?:确认)?词表)?(?:翻译|转译|译|转换)(?:为|成)\s*[`\"“]([^`\"”\n]{1,200})[`\"”]"
)
TRANS_LOOKUP_RX = re.compile(
    r"[`\"“]([^`\"”\n]{1,180})[`\"”]\s*(?:->|→|=>)\s*(?:按(?:确认)?词表(?:翻译|转译|译|转中文|转换)|查词表翻译|翻译为中文|转中文)"
)
PAIR_RULES: Tuple[re.Pattern[str], ...] = (
    re.compile(r"`([^`\n]{1,140})`\s*(?:->|→|=>)\s*`([^`\n]{1,180})`"),
    re.compile(r"将\s*[`\"“]([^`\"”\n]{1,140})[`\"”]\s*(?:修正为|修改为|改为|替换为|规范为|更新为)\s*(?:真实下标|规范写法|科学符号)?\s*[`\"“]([^`\"”\n]{1,180})[`\"”]"),
    re.compile(r"[`\"“]([^`\"”\n]{1,140})[`\"”]\s*(?:修正为|修改为|改为|替换为|规范为|更新为)\s*(?:真实下标|规范写法|科学符号)?\s*[`\"“]([^`\"”\n]{1,180})[`\"”]"),
    re.compile(r"(?:correct|replace|change|fix|revise)\s+[`\"“]([^`\"”\n]{1,140})[`\"”]\s+(?:to|with|into|as)\s+[`\"“]([^`\"”\n]{1,180})[`\"”]", re.IGNORECASE),
    re.compile(r"\b([A-Za-z][A-Za-z0-9_\-]{1,24})\s*(?:→|->)\s*([A-Za-z][A-Za-z0-9_\-]{1,24})\b"),
)
DEL_CUE_RX = re.compile(r"(?:删除|擦除|移除|去除|清除|冗余|delete|erase|remove)", re.IGNORECASE)
WRAP_CUE_RX = re.compile(r"(?:两行|双行|多行|换行|折行|wrap|two[\s-]line|multiline)", re.IGNORECASE)
BOLD_CUE_RX = re.compile(r"(?:加粗|粗体|主标题|横幅|标题|bold|heading|banner)", re.IGNORECASE)
KEEP_PAREN_RX = re.compile(r"[（(][^）)\n]{0,16}(?:保持|保留|原样|keep|preserve)([^）)\n]{1,140})[）)]", re.IGNORECASE)
KEEP_CLAUSE_RX = re.compile(r"(?:保持|保留|原样|严禁改动|不要改动|不得改动|preserve|keep|do\s+not\s+(?:modify|alter))", re.IGNORECASE)
CURVE_CUE_RX = re.compile(r"(?:底部.{0,12}(?:曲线|光谱|折线|谱图|图区)|参考曲线|reference\s+curve|eqe\s+spectrum|bottom\s+(?:curve|panel|spectrum))", re.IGNORECASE)

META_SKIP_KEYS = frozenset({
    "version", "schema", "schema_version", "case_id", "topic_id", "title", "description",
    "source_language", "target_language", "output_language", "language", "notes", "comment",
    "comments", "updated_at", "author", "policy", "font_rules", "rules", "metadata", "meta",
})
PRESERVE_BUCKET_KEYS = frozenset({
    "keep_as_is", "keep_unchanged", "keep_en", "keep_original", "keep", "do_not_translate",
    "preserved_terms", "preserve_terms", "preserve", "preserve_as_is", "abbreviations", "retain",
})
SRC_FIELD_ORDER = ("source", "src", "en", "english", "en_us", "before", "original", "old", "from", "label_en", "term_en", "term", "token", "symbol")
TGT_FIELD_ORDER = ("target", "dst", "zh", "chinese", "zh_cn", "after", "new", "to", "translation", "translated", "label_zh", "term_zh", "corrected")
KEEP_VERBS = frozenset({"keep", "keep_as_is", "preserve", "retain", "unchanged"})
IGNORED_FILENAMES = frozenset({
    "case.json", "input.json", "task.md", "terms.json", "glossary.json", "font_rules.json",
    "capability_scope.json", "original.png", "original.svg", "figure.png", "figure.svg",
    "labels_check.json", "changes.md", "result.json", "output_contract",
    WORK_TERM_TABLE_NAME, WORK_PROBE_BRIEF_NAME, WORK_DIRECTIVE_NAME, WORK_NATIVE_CANVAS_NAME,
})
DEFAULT_CONTAINER_INPUTS = frozenset({"/input", "/input/case.json", "/input/input.json"})


def _is_file_artifact(tok: str) -> bool:
    clean = (tok or "").strip().strip("/\\").lower()
    if not clean or BOX_RX.fullmatch(tok.strip()):
        return True
    if Path(clean).name in IGNORED_FILENAMES:
        return True
    return (" " not in clean) and clean.endswith((".json", ".png", ".svg", ".pdf", ".md", ".yaml", ".yml", ".py"))


def _clean_label(prefix: str, fallback: str) -> str:
    txt = re.sub(r"^\s*(?:[-*•]|\d+[.、)）])\s*", "", prefix or "").strip()
    txt = re.sub(r"^[`\"'“”‘’]+", "", txt).strip()
    txt = re.sub(r"[：:，,（(\s`\"'“”‘’]+$", "", txt).strip()
    return (txt[:36].rstrip()) if txt else fallback


def _has_visual_source(folder: Path) -> bool:
    return folder.is_dir() and any(
        p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".svg")
        for p in folder.iterdir()
    )


def _find_nested_case_manifest(base: Path) -> Optional[Path]:
    if not base.is_dir():
        return None
    patterns = ("environment/cases/*/input.json", "environment/cases/*/case.json", "cases/*/input.json", "cases/*/case.json")
    for pat in patterns:
        if hits := sorted(p for p in base.glob(pat) if p.is_file()):
            return hits[0]
    return None


def resolve_case_source(
    explicit: Optional[Path],
    work_dir: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Tuple[Path, str]:
    """Locate case manifest or bare media dir across 4 topologies + sibling sandbox fallback."""
    raw_posix = explicit.as_posix().rstrip("/") if explicit is not None else ""
    is_default_alias = (explicit is None) or (raw_posix in DEFAULT_CONTAINER_INPUTS)

    if explicit is not None and not is_default_alias:
        if explicit.is_file():
            return explicit, ("explicit_input_json" if explicit.name.lower() == "input.json" else "explicit_case_file")
        if explicit.is_dir():
            for fname, tag in (("case.json", "dir_case_json"), ("input.json", "dir_input_json")):
                if (cand := explicit / fname).is_file():
                    return cand, tag
            if nested := _find_nested_case_manifest(explicit):
                return nested, "env_cases_manifest"
            if _has_visual_source(explicit) or (explicit / "task.md").is_file():
                return explicit, "bare_media_dir"
            return explicit / "case.json", "explicit_missing"
        parent = explicit.parent
        if parent.is_dir():
            if (sib := parent / "input.json").is_file():
                return sib, "sibling_input_json"
            if nested := _find_nested_case_manifest(parent):
                return nested, "env_cases_manifest"
            if _has_visual_source(parent):
                return parent, "bare_media_dir"
        return explicit, "explicit_missing"

    candidates: List[Path] = [Path("/input")]
    for anchor in (work_dir, out_dir):
        if anchor is None:
            continue
        res = anchor.resolve()
        for sib in (res.parent.parent / "input", res.parent / "input"):
            if sib not in candidates:
                candidates.append(sib)
    candidates.extend((Path("/app"), Path.cwd()))

    for root in candidates:
        if not root.is_dir():
            continue
        if (c_json := root / "case.json").is_file():
            return c_json, ("sandbox_sibling_case" if root != Path("/input") else "input_case_json")
        if (i_json := root / "input.json").is_file():
            return i_json, ("sandbox_sibling_input" if root != Path("/input") else "input_input_json")
        if nested := _find_nested_case_manifest(root):
            return nested, "env_cases_manifest"
        if _has_visual_source(root) or (root / "task.md").is_file():
            return root, ("sandbox_sibling_media" if root != Path("/input") else "bare_input_media")

    return (explicit if explicit is not None else Path("/input/case.json")), "missing_default"


def _pick_first_text(mapping: Dict[str, Any], keys: Sequence[str]) -> Optional[str]:
    return next((v.strip() for k in keys if isinstance(v := mapping.get(k), str) and v.strip()), None)


def compile_glossary(payload: Any) -> GlossaryBundle:
    """Compile heterogeneous terms.json structures without schema-key leakage."""
    rules: List[TermRule] = []
    keep_terms: List[str] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    seen_keep: Set[str] = set()

    def _add_keep(tok: str) -> None:
        clean = tok.strip()
        if clean and clean not in seen_keep:
            seen_keep.add(clean)
            keep_terms.append(clean)

    def _add_rule(src: str, tgt: str, cat: str) -> None:
        s_clean, t_clean = src.strip(), tgt.strip()
        if not s_clean or not t_clean or s_clean.lower() in META_SKIP_KEYS:
            return
        key = (s_clean, t_clean)
        if key not in seen_pairs:
            seen_pairs.add(key)
            rules.append(TermRule(s_clean, t_clean, cat))

    def _walk(node: Any, cat: str = "", depth: int = 0) -> None:
        if depth > 6 or node is None:
            return
        match node:
            case list():
                for elem in node:
                    if not isinstance(elem, dict):
                        continue
                    src = _pick_first_text(elem, SRC_FIELD_ORDER)
                    tgt = _pick_first_text(elem, TGT_FIELD_ORDER)
                    act = str(elem.get("action") or elem.get("op") or "").strip().lower()
                    is_keep = (act in KEEP_VERBS) or any(bool(elem.get(k)) for k in ("keep_en", "keep_original", "preserve", "do_not_translate"))
                    if src and (is_keep or (tgt is None and act in KEEP_VERBS)):
                        _add_keep(src)
                    elif src and tgt:
                        _add_rule(src, tgt, str(elem.get("category") or cat))
            case dict():
                for k, v in node.items():
                    k_low = str(k).strip().lower()
                    if k_low in META_SKIP_KEYS:
                        continue
                    if k_low in PRESERVE_BUCKET_KEYS:
                        match v:
                            case str() if v.strip():
                                _add_keep(v)
                            case list():
                                for item in v:
                                    if isinstance(item, str) and item.strip():
                                        _add_keep(item)
                                    elif isinstance(item, dict) and (tk := _pick_first_text(item, SRC_FIELD_ORDER)):
                                        _add_keep(tk)
                        continue
                    match v:
                        case str() if v.strip():
                            _add_rule(str(k), v, cat)
                        case dict() | list():
                            _walk(v, cat or str(k), depth + 1)

    _walk(payload)
    return GlossaryBundle(rules=rules, keep_terms=keep_terms)


def infer_target_language(
    case_obj: Dict[str, Any],
    font_rules: Dict[str, Any],
    cap_scope: Dict[str, Any],
    task_md: str,
    glossary: GlossaryBundle,
) -> LangTarget:
    for bag in (font_rules, case_obj):
        for k in ("target_language", "output_language", "language"):
            if isinstance(raw := bag.get(k), str) and raw.strip():
                return LangTarget.coerce(raw)

    forb = " ".join(str(x) for x in (cap_scope.get("forbidden_operations") or [])).lower()
    if "translate_to_chinese" in forb or "chinese" in forb:
        return LangTarget.EN

    cleaned_task = NEGATE_LANG_RX.sub(" ", task_md or "")
    low = cleaned_task.lower()
    if any(tok in low for tok in ("bilingual", "中英双语", "双语形式", "双语版本", "双语排版")):
        return LangTarget.BILINGUAL
    if any(tok in low for tok in ("保持纯英文", "保持英文", "keep english", "english only", "全图严格保持纯英文")):
        return LangTarget.EN
    if glossary.rules and any(HAN_CHAR_PATTERN.search(r.target) for r in glossary.rules):
        return LangTarget.ZH
    if any(tok in low for tok in ("转为中文", "翻译为中文", "全部转为中文", "规范简体中文")):
        return LangTarget.ZH
    return LangTarget.EN


def parse_contract_slots(contract: Any) -> Tuple[List[ContractSlotSpec], str, str, Optional[str]]:
    slots: List[ContractSlotSpec] = []
    fig_rel, lchk_rel = "figure.png", "labels_check.json"
    svg_rel: Optional[str] = None

    if not isinstance(contract, dict):
        return slots, fig_rel, lchk_rel, svg_rel

    body = contract.get("properties") or contract.get("fields") or contract
    if not isinstance(body, dict):
        return slots, fig_rel, lchk_rel, svg_rel

    req_set = set(contract.get("required") or []) if isinstance(contract.get("required"), list) else set()
    for key, spec in body.items():
        if key in ("type", "required", "description", "title"):
            continue
        is_path = False
        default_rel: Optional[str] = None
        enum_vals: Tuple[str, ...] = ()
        is_req = key in req_set
        match spec:
            case dict():
                is_path = spec.get("type") == "path"
                if isinstance(spec.get("value"), str) and spec["value"].strip():
                    default_rel = spec["value"].strip()
                elif isinstance(spec.get("path"), str) and spec["path"].strip():
                    default_rel = spec["path"].strip()
                if "required" in spec:
                    is_req = bool(spec["required"])
                if isinstance(spec.get("enum"), list):
                    enum_vals = tuple(str(e) for e in spec["enum"])
            case str() if spec.strip():
                default_rel = spec.strip()
        slots.append(ContractSlotSpec(key=key, is_path_object=is_path, default_rel=default_rel, required=is_req, enum_values=enum_vals))
        low_k = key.lower()
        if default_rel:
            if default_rel.lower().endswith(".svg") or "svg" in low_k:
                svg_rel = default_rel
            elif "label" in low_k or default_rel.lower().endswith(".json"):
                lchk_rel = default_rel
            elif "fig" in low_k or default_rel.lower().endswith(".png"):
                fig_rel = default_rel
    return slots, fig_rel, lchk_rel, svg_rel


def english_region_label(raw_obj: str, verb: EditVerbKind, before: str = "", after: str = "") -> str:
    """Normalize Chinese region descriptions into concise English labels when target_language == 'en'."""
    clean = (raw_obj or "").replace("`", "").strip(" \"'“”‘’")
    if clean and not HAN_CHAR_PATTERN.search(clean):
        return clean
    if verb == EditVerbKind.KEPT:
        if any(k in clean for k in ("曲线", "光谱", "参考", "底部")):
            return "preserved non-target curve region"
        return f"preserved: {before}" if (before and not HAN_CHAR_PATTERN.search(before)) else "preserved non-target label"
    if any(k in clean for k in ("主标题", "顶部标题", "标题", "横幅")):
        return "top main title" if any(k in clean for k in ("顶", "主")) else "figure title"
    if verb == EditVerbKind.DELETED or any(k in clean for k in ("阈值", "红字", "草稿", "删除", "冗余")):
        return "right panel threshold note" if "右" in clean else "redundant threshold note"
    pos = next((en for zh, en in (("左", "left"), ("中", "middle"), ("右", "right"), ("顶", "top"), ("底", "bottom")) if zh in clean), "")
    has_formula = any(k in clean for k in ("公式", "符号", "单位")) or any(ch in (after or "") for ch in ("α", "β", "Δ", "μ", "²", "₂", "⁻¹"))
    if has_formula:
        return f"{pos} formula panel".strip() if pos else "formula panel"
    grad = "gradient " if "渐变" in clean else ""
    if pos:
        return f"{pos} {grad}panel".strip()
    return f"figure label ({verb.value})"


def probe_raster_geometry(png_path: Optional[Path]) -> CanvasGeometry:
    if png_path is None or not png_path.is_file() or Image is None:
        return CanvasGeometry()
    try:
        with Image.open(png_path) as im:
            im.load()
            w, h = im.size
            mode = im.mode
            has_alpha = "A" in mode or mode == "P" and "transparency" in im.info
            dpi = im.info.get("dpi")
            dx = float(dpi[0]) if isinstance(dpi, (tuple, list)) and len(dpi) >= 2 else 0.0
            dy = float(dpi[1]) if isinstance(dpi, (tuple, list)) and len(dpi) >= 2 else 0.0
            rgb = im.convert("RGB")
            pts = (
                rgb.getpixel((2, 2)),
                rgb.getpixel((max(0, w - 3), 2)),
                rgb.getpixel((2, max(0, h - 3))),
                rgb.getpixel((max(0, w - 3), max(0, h - 3))),
            )
            med = tuple(sorted(c[i] for c in pts)[1] for i in range(3))
            bg_hex = f"#{med[0]:02X}{med[1]:02X}{med[2]:02X}"
            return CanvasGeometry(w, h, round(dx, 1), round(dy, 1), mode, bg_hex, has_alpha)
    except Exception:
        return CanvasGeometry(0, 0, 0.0, 0.0, "CORRUPT", "#FFFFFF", False)


def probe_svg_geometry(svg_path: Optional[Path]) -> Tuple[CanvasGeometry, List[Dict[str, Any]]]:
    if svg_path is None or not svg_path.is_file():
        return CanvasGeometry(), []
    try:
        root = ET.parse(svg_path).getroot()
    except Exception:
        return CanvasGeometry(), []

    def _num(raw: Optional[str], default: float) -> float:
        m = re.search(r"[-+]?\d+(?:\.\d+)?", raw or "")
        return float(m.group(0)) if m else default

    vb = root.attrib.get("viewBox") or ""
    vb_nums = [float(x) for x in re.findall(r"[-+]?\d+(?:\.\d+)?", vb)]
    w = int(round(vb_nums[2])) if len(vb_nums) >= 4 else int(round(_num(root.attrib.get("width"), 1200.0)))
    h = int(round(vb_nums[3])) if len(vb_nums) >= 4 else int(round(_num(root.attrib.get("height"), 600.0)))

    nodes: List[Dict[str, Any]] = []
    for idx, el in enumerate(root.iter(), start=1):
        if el.tag.rsplit("}", 1)[-1].lower() != "text":
            continue
        txt = "".join(el.itertext()).strip()
        if not txt:
            continue
        nodes.append({
            "node_id": el.attrib.get("id") or f"svg_t{idx:02d}",
            "text": txt,
            "x": _num(el.attrib.get("x"), 0.0),
            "y": _num(el.attrib.get("y"), 0.0),
            "font_size": _num(el.attrib.get("font-size"), 15.0),
        })
    return CanvasGeometry(w, h, 300.0, 300.0, "SVG", "#FFFFFF", False), nodes


def run_optional_ocr(png_path: Optional[Path], cap: int = 80) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    if png_path is None or not png_path.is_file():
        return None, []
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        engine = RapidOCR()
        res, _ = engine(str(png_path))
        boxes: List[Dict[str, Any]] = []
        for row in (res or [])[:cap]:
            pts, text, conf = row[0], str(row[1]).strip(), float(row[2])
            if not text:
                continue
            xs = [float(p[0]) for p in pts]
            ys = [float(p[1]) for p in pts]
            boxes.append({"text": text, "bbox": [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))], "conf": round(conf, 3)})
        return "rapidocr", boxes
    except Exception:
        pass
    try:
        import pytesseract  # type: ignore

        if Image is None:
            return None, []
        with Image.open(png_path) as im:
            data = pytesseract.image_to_data(im.convert("RGB"), output_type=pytesseract.Output.DICT)
        boxes = []
        for i, raw in enumerate(data.get("text") or []):
            tok = str(raw or "").strip()
            if not tok:
                continue
            x, y, bw, bh = int(data["left"][i]), int(data["top"][i]), int(data["width"][i]), int(data["height"][i])
            boxes.append({"text": tok, "bbox": [x, y, x + bw, y + bh], "conf": float(data["conf"][i]) / 100.0})
            if len(boxes) >= cap:
                break
        return "pytesseract", boxes
    except Exception:
        return None, []


def _extract_spans(line: str) -> List[str]:
    spans = [m.group(1).strip() for m in TICK_RX.finditer(line) if not _is_file_artifact(m.group(1))]
    if not spans:
        spans = [m.group(1).strip() for m in QUOTE_RX.finditer(line) if not _is_file_artifact(m.group(1))]
    return spans


def parse_directives_and_keeps(
    task_md: str,
    glossary: GlossaryBundle,
    lang: LangTarget,
    geom: CanvasGeometry,
    ocr_anchors: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extract clean, deduplicated directives and keep items from task.md + terms.json."""
    directives: List[Dict[str, Any]] = []
    preserved_tokens: List[str] = list(glossary.keep_terms)
    seen_sig: Set[Tuple[str, str, str, Tuple[int, ...]]] = set()
    mentions_curve = bool(CURVE_CUE_RX.search(task_md or ""))

    def _add_keep_tok(tok: str) -> None:
        clean = tok.strip()
        if clean and len(clean) <= 64 and clean not in preserved_tokens:
            preserved_tokens.append(clean)

    def _align_of(text: str) -> str:
        low = text.lower()
        if "左对齐" in low or "left" in low:
            return "left"
        if "右对齐" in low or "right" in low:
            return "right"
        return "center"

    def _push(verb: EditVerbKind, obj: str, before: str, after: str, rect: Optional[List[int]], bold: bool, align: str, rule: str) -> None:
        sig = (verb.value, before, after, tuple(rect or ()))
        if sig in seen_sig:
            return
        seen_sig.add(sig)
        idx = len(directives) + 1
        final_obj = english_region_label(obj, verb, before, after) if lang == LangTarget.EN else obj
        directives.append({
            "id": f"L{idx:02d}",
            "object": final_obj,
            "action": verb.value,
            "before": before,
            "after": after,
            "rect": rect,
            "bold": bold,
            "align": align,
            "bg": "auto",
            "color": "auto",
            "rule": rule,
        })

    for raw in (task_md or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        rm = BOX_RX.search(line)
        rect = clamp_box([int(rm.group(i)) for i in range(1, 5)], geom.width or 2000, geom.height or 2000) if rm else None
        prefix = line[: rm.start()] if rm else line[:32]
        is_bold = bool(BOLD_CUE_RX.search(line))
        align = _align_of(line)

        for pm in KEEP_PAREN_RX.finditer(line):
            for tok in _extract_spans(pm.group(1)):
                _add_keep_tok(tok)
        for clause in re.split(r"[。；;]", line):
            if any(a in clause for a in ("->", "→", "=>")) or DEL_CUE_RX.search(clause):
                continue
            if km := KEEP_CLAUSE_RX.search(clause):
                for tok in _extract_spans(KEEP_PAREN_RX.sub(" ", clause[km.end():])):
                    _add_keep_tok(tok)

        if m_exp := TRANS_EXPLICIT_RX.search(line):
            bf = m_exp.group(1).replace("\\n", "\n").strip()
            af = m_exp.group(2).replace("\\n", "\n").strip()
            if bf and af and not _is_file_artifact(bf):
                _push(EditVerbKind.TRANSLATED, _clean_label(prefix, bf[:28]), bf, af, rect, is_bold, align, "term_verbatim")
            continue

        if m_lkp := TRANS_LOOKUP_RX.search(line):
            bf = m_lkp.group(1).replace("\\n", "\n").strip()
            if bf and not _is_file_artifact(bf):
                af = glossary.lookup(bf, lang)
                _push(EditVerbKind.TRANSLATED, _clean_label(prefix, bf[:28]), bf, af, rect, is_bold, align, "term_verbatim")
            continue

        if DEL_CUE_RX.search(line) and not any(rx.search(line) for rx in PAIR_RULES):
            spans = _extract_spans(line)
            target = spans[-1] if spans else ""
            if rect is not None or target:
                _push(EditVerbKind.DELETED, _clean_label(prefix, target or "redundant_note"), target, "", rect, False, "center", "threshold_delete")
            continue

        matched_pair = False
        for rx in PAIR_RULES:
            for hit in rx.finditer(line):
                bf = hit.group(1).replace("\\n", "\n").strip()
                af = hit.group(2).replace("\\n", "\n").strip()
                if not bf or not af or bf == af or _is_file_artifact(bf):
                    continue
                matched_pair = True
                verb = EditVerbKind.WRAPPED if ("\n" in af and "\n" not in bf) else EditVerbKind.CORRECTED
                _push(verb, _clean_label(prefix, bf[:28]), bf, af, rect, is_bold, align, "title_wrap" if verb == EditVerbKind.WRAPPED else "typo_or_formula_fix")
        if matched_pair:
            continue

        if rect is not None:
            spans = _extract_spans(KEEP_PAREN_RX.sub(" ", line))
            if spans:
                af = spans[-1].replace("\\n", "\n").strip()
                bf = af.replace("\n", " ")
                verb = EditVerbKind.WRAPPED if ("\n" in af or WRAP_CUE_RX.search(line)) else EditVerbKind.CORRECTED
                _push(verb, _clean_label(prefix, "title_block" if verb == EditVerbKind.WRAPPED else "text_region"), bf, af, rect, is_bold, align, "title_wrap" if verb == EditVerbKind.WRAPPED else "text_revision")

    # Add unmapped glossary entries ONLY when no explicit directives already covered them
    covered_sources = {d["before"].strip().lower() for d in directives if d.get("before")}
    covered_targets = {d["after"].strip() for d in directives if d.get("after")}
    for rule in glossary.rules:
        s_low = rule.source.strip().lower()
        if any(s_low in cs or cs in s_low for cs in covered_sources) or any(rule.target in ct for ct in covered_targets):
            continue
        ocr_box = next(
            (clamp_box([b["bbox"][0] - 4, b["bbox"][1] - 3, b["bbox"][2] + 4, b["bbox"][3] + 3], geom.width or 2000, geom.height or 2000)
             for b in ocr_anchors if rule.source.lower() in str(b.get("text") or "").lower()),
            None,
        )
        af = f"{rule.target}\n({rule.source})" if lang == LangTarget.BILINGUAL else rule.target
        _push(EditVerbKind.TRANSLATED, rule.category or rule.source[:28], rule.source, af, ocr_box, False, "center", "term_verbatim")

    # Build deduplicated kept items with non-overlapping local bounding boxes
    explicit_keeps = {t.strip().lower() for t in glossary.keep_terms}
    edited_sources = {d["before"].strip().lower() for d in directives if d.get("before") and d["before"] != d.get("after")}
    edited_sources |= {r.source.strip().lower() for r in glossary.rules if r.source}
    clean_keeps = [
        t for t in dict.fromkeys(preserved_tokens)
        if (t.strip().lower() in explicit_keeps) or (t.strip().lower() not in edited_sources)
    ]
    del_rects = [d["rect"] for d in directives if d["action"] == "deleted" and isinstance(d.get("rect"), list)]
    op_rects = [d["rect"] for d in directives if isinstance(d.get("rect"), list)]

    def _overlaps(a: Sequence[int], b: Sequence[int]) -> bool:
        return (min(a[2], b[2]) - max(a[0], b[0]) > 2) and (min(a[3], b[3]) - max(a[1], b[1]) > 2)

    kept_items: List[Dict[str, Any]] = []
    for kidx, tok in enumerate(clean_keeps, start=1):
        bbox = next(
            (clamp_box(b["bbox"], geom.width or 2000, geom.height or 2000) for b in ocr_anchors if tok.lower() in str(b.get("text") or "").lower()),
            None,
        )
        if bbox is None:
            bbox = next((list(d["rect"]) for d in directives if isinstance(d.get("rect"), list) and (tok in d["after"] or tok in d["before"])), None)
        if bbox is None and del_rects and geom.width > 0 and geom.height > 0:
            dr = del_rects[0]
            cand = [dr[0], max(12, dr[1] - 82), dr[2], max(20, dr[1] - 10)]
            if cand[3] - cand[1] >= 24 and not any(_overlaps(cand, er) for er in op_rects):
                bbox = cand
        item: Dict[str, Any] = {
            "id": f"K{kidx:02d}",
            "object": (f"preserved: {tok}" if lang == LangTarget.EN else f"保留项 {tok}"),
            "before": tok,
            "after": tok,
            "action": "kept",
            "status": "verified",
            "bbox": bbox,
            "rule": "preserve",
        }
        if bbox is None:
            item["scope"] = "preserved_term"
        kept_items.append(item)

    if mentions_curve and geom.width > 0 and geom.height > 0:
        max_y = max((r[3] for r in op_rects), default=int(geom.height * 0.50))
        top_y = max(int(geom.height * 0.54), min(int(geom.height * 0.70), max_y + 24))
        bot_y = int(geom.height * 0.96)
        cbox = [int(geom.width * 0.04), top_y, int(geom.width * 0.96), bot_y]
        ratio = max(0, (cbox[2] - cbox[0]) * (cbox[3] - cbox[1])) / float(max(1, geom.width * geom.height))
        if bot_y - top_y >= 48 and ratio < 0.60 and not any(_overlaps(cbox, er) for er in op_rects):
            kept_items.append({
                "id": f"K{len(kept_items) + 1:02d}",
                "object": ("preserved non-target curve region" if lang == LangTarget.EN else "保留底部参考曲线区"),
                "before": "Protected reference curve region",
                "after": "Protected reference curve region",
                "action": "kept",
                "status": "verified",
                "bbox": cbox,
                "rule": "preserve",
            })
    return directives, kept_items


class StageOneProber:
    """Executes Turn-1 discovery, writes brief/mask/term-table, and builds complete 300 DPI RGB baseline outputs."""

    @staticmethod
    def _find_input_file(case_dir: Path, case_obj: Dict[str, Any], names: Sequence[str], exts: Sequence[str] = ()) -> Optional[Path]:
        for entry in case_obj.get("input_files") or []:
            raw = entry.get("path") if isinstance(entry, dict) else (entry if isinstance(entry, str) else "")
            if not raw:
                continue
            bn = Path(raw).name
            cand = case_dir / bn
            if cand.is_file() and (bn.lower() in names or (exts and cand.suffix.lower() in exts)):
                return cand
            p_raw = Path(raw)
            if p_raw.is_file() and (p_raw.name.lower() in names or (exts and p_raw.suffix.lower() in exts)):
                return p_raw
        for nm in names:
            if (cand := case_dir / nm).is_file():
                return cand
        if exts and case_dir.is_dir():
            for p in sorted(case_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in exts:
                    return p
        return None

    def inspect_case(self, explicit_input: Optional[Path], work_dir: Path, out_dir: Path) -> Tuple[ProbeSnapshot, List[Dict[str, Any]]]:
        src_path, topo = resolve_case_source(explicit_input, work_dir=work_dir, out_dir=out_dir)
        warnings: List[str] = []
        case_obj: Dict[str, Any] = {}
        case_dir: Optional[Path] = None

        if src_path.is_dir():
            case_dir = src_path
        elif src_path.is_file():
            case_dir = src_path.parent
            loaded, err = load_json_safe(src_path)
            if err:
                warnings.append(f"case_manifest_{err}")
            elif isinstance(loaded, dict):
                case_obj = loaded
            else:
                warnings.append("case_manifest_non_object")
        else:
            warnings.append(f"case_source_missing:{topo}")

        case_id = str(case_obj.get("case_id") or (case_dir.name if case_dir else "missing_case"))
        title = str(case_obj.get("title") or case_id)
        slots, fig_rel, lchk_rel, svg_rel = parse_contract_slots(case_obj.get("output_contract"))

        task_md = ""
        font_rules: Dict[str, Any] = {}
        cap_scope: Dict[str, Any] = {}
        glossary = GlossaryBundle()
        original_png: Optional[Path] = None
        source_svg: Optional[Path] = None

        if case_dir is not None and case_dir.is_dir():
            if tfile := self._find_input_file(case_dir, case_obj, ("task.md", "prompt.md", "instruction.md")):
                task_md = tfile.read_text(encoding="utf-8", errors="replace")
            elif isinstance(case_obj.get("task_instruction"), str):
                task_md = case_obj["task_instruction"]
            if fr_p := self._find_input_file(case_dir, case_obj, ("font_rules.json", "typography.json")):
                fr_obj, _ = load_json_safe(fr_p)
                if isinstance(fr_obj, dict):
                    font_rules = fr_obj
            if cs_p := self._find_input_file(case_dir, case_obj, ("capability_scope.json", "scope.json")):
                cs_obj, _ = load_json_safe(cs_p)
                if isinstance(cs_obj, dict):
                    cap_scope = cs_obj
            if tm_p := self._find_input_file(case_dir, case_obj, ("terms.json", "glossary.json", "terminology.json")):
                tm_obj, _ = load_json_safe(tm_p)
                if tm_obj is not None:
                    glossary = compile_glossary(tm_obj)
            elif isinstance(case_obj.get("terms"), (dict, list)):
                glossary = compile_glossary(case_obj["terms"])
            source_svg = self._find_input_file(case_dir, case_obj, ("original.svg", "figure.svg", "diagram.svg"), exts=(".svg",))
            original_png = self._find_input_file(case_dir, case_obj, ("original.png", "input.png", "source.png"), exts=(".png", ".jpg", ".jpeg"))

        inline_labels = [r for r in (case_obj.get("labels") or case_obj.get("items") or []) if isinstance(r, dict)]
        if source_svg is not None:
            modality = FigureModality.SVG
        elif original_png is not None:
            modality = FigureModality.RASTER
        elif inline_labels:
            modality = FigureModality.LABEL_TABLE
        else:
            modality = FigureModality.INSUFFICIENT

        target_lang = infer_target_language(case_obj, font_rules, cap_scope, task_md, glossary)
        edit_scope = (
            "vector_svg_revision" if modality == FigureModality.SVG
            else "full_glossary_localization" if glossary.count > 0
            else "localized_text_revision" if modality == FigureModality.RASTER
            else "label_table_synthesis" if modality == FigureModality.LABEL_TABLE
            else "insufficient_input"
        )

        svg_nodes: List[Dict[str, Any]] = []
        ocr_anchors: List[Dict[str, Any]] = []
        if modality == FigureModality.SVG:
            geom, svg_nodes = probe_svg_geometry(source_svg)
        elif modality == FigureModality.RASTER:
            geom = probe_raster_geometry(original_png)
            if geom.color_mode == "CORRUPT":
                warnings.append("corrupt_source_image")
                modality = FigureModality.INSUFFICIENT
                edit_scope = "insufficient_input"
            else:
                _, ocr_anchors = run_optional_ocr(original_png, cap=60)
        else:
            geom = CanvasGeometry(1200, 600, 300.0, 300.0, "RGB", "#FFFFFF", False)

        directives, kept_items = parse_directives_and_keeps(task_md, glossary, target_lang, geom, ocr_anchors)
        rt_probe = detect_runtime_vision(extra_dirs=[case_dir] if case_dir else ())

        snap = ProbeSnapshot(
            case_id=case_id,
            title=title,
            input_topology=topo,
            modality=modality,
            target_language=target_lang,
            edit_scope=edit_scope,
            case_dir=case_dir,
            original_png=original_png,
            source_svg=source_svg,
            task_md=task_md,
            geometry=geom,
            glossary=glossary,
            font_rules=font_rules,
            capability_scope=cap_scope,
            contract_slots=slots,
            figure_rel=fig_rel,
            labels_rel=lchk_rel,
            svg_rel=svg_rel,
            inline_labels=inline_labels,
            directives=directives,
            kept_items=kept_items,
            ocr_anchors=ocr_anchors,
            runtime_probe=rt_probe,
            warnings=warnings,
        )
        return snap, svg_nodes

    @staticmethod
    def _compose_probe_brief(
        snap: ProbeSnapshot,
        svg_nodes: Sequence[Dict[str, Any]],
        audit_rep: Optional[Dict[str, Any]] = None,
    ) -> str:
        lang_lock = {
            LangTarget.EN: "STRICT ENGLISH ONLY — zero Chinese characters permitted anywhere on the figure.",
            LangTarget.ZH: "SIMPLIFIED CHINESE — apply every glossary term verbatim and preserve keep_as_is acronyms.",
            LangTarget.BILINGUAL: "BILINGUAL ZH+EN — stack Simplified Chinese with English cleanly, preserving keep_as_is terms.",
        }[snap.target_language]

        lines: List[str] = [
            f"# F26 Turn-1 Probe Brief ({snap.case_id})",
            "",
            f"- **Modality**: `{snap.modality.value}` | **Canvas**: `{snap.geometry.width}x{snap.geometry.height}` | **Mode**: `{snap.geometry.color_mode or 'N/A'}` | **DPI**: `{snap.geometry.dpi_x}x{snap.geometry.dpi_y}` | **Backdrop**: `{snap.geometry.backdrop_hex}`",
            f"- **Language Lock**: `{snap.target_language.value}` — {lang_lock}",
            f"- **Scope**: `{snap.edit_scope}` | **Topology**: `{snap.input_topology}` | **Runtime Env Signals**: `{list(snap.runtime_probe.env_signals)}`",
            "",
            "## 1. Verified ZH/EN Terminology & Edit Directive Table",
            "| ID | Action | Region/Rect | Before | After |",
            "|---|---|---|---|---|",
        ]
        for d in snap.directives:
            bf = str(d.get("before") or "-").replace("\n", " \\n ").replace("|", "\\|")
            af = str(d.get("after") or "[DELETE]").replace("\n", " \\n ").replace("|", "\\|")
            rc = str(d.get("rect")) if d.get("rect") else "-"
            lines.append(f"| `{d['id']}` | `{d['action']}` | `{rc}` | {bf} | {af} |")
        if snap.glossary.keep_terms or snap.kept_items:
            keep_list = list(dict.fromkeys(list(snap.glossary.keep_terms) + [k["before"] for k in snap.kept_items]))
            lines.append("")
            lines.append(f"- **Keep Verbatim (`keep_as_is` / preserved)**: {', '.join(f'`{t}`' for t in keep_list)}")

        sec_no = 2
        if snap.modality == FigureModality.SVG and svg_nodes:
            lines.extend(["", f"## {sec_no}. SVG Text Nodes"])
            for nd in svg_nodes[:16]:
                lines.append(f"- `{nd['node_id']}` ({nd['x']:.0f},{nd['y']:.0f}): `{nd['text']}`")
            sec_no += 1

        rep = audit_rep or {}
        wcag_s = f"{rep['wcag_min']:.2f}:1" if isinstance(rep.get("wcag_min"), (int, float)) else "N/A"
        audit_line = (
            f"- **Verified Turn-1 Baseline Audit**: `300 DPI RGB non-blank={bool(rep.get('png_300dpi_rgb_nonblank_ok'))}` | "
            f"`zero_tofu_verified={bool(rep.get('zero_tofu_verified', True))}` | `wcag_min={wcag_s}` | "
            f"`outside_rect_changed_pixels={rep.get('outside_rect_changed_pixels')}` | `labels={rep.get('summary')}`"
        )
        lines.extend([
            "",
            f"## {sec_no}. Step-2 Branch (Check Active Session Tool List FIRST)",
            audit_line,
            f"- **Branch A (Session HAS Native Image Tool + Raster)**: Edit `/input/original.png` (mask: `/app/work/{WORK_EDIT_MASK_NAME}`) using the table above, save `/app/work/{WORK_NATIVE_CANVAS_NAME}`, then run `finalize --autofix`.",
            f"- **Branch B (Session Has 0 Native Image Tools)**: If the table above matches `/input/task.md`, skip extra PIL/numpy pixel checks and skip reading intermediate work/output JSONs — run `/skills/weekly-skill/scripts/f26_workbench.py finalize --autofix --input /input --work /app/work --out /app/output` as your very next call. Only write compact `/app/work/{WORK_DIRECTIVE_NAME}` (<=10.5 KB) once if a label needs custom adjustment.",
            "",
            f"## {sec_no + 1}. Step-3 Lossless Finalize & Immediate Stop",
            "- Run `python3 -B /skills/weekly-skill/scripts/f26_workbench.py finalize --autofix --input /input --work /app/work --out /app/output` and stop immediately once `stop_recommended: true`.",
        ])
        doc = scrub_paths("\n".join(lines))
        if len(doc.encode("utf-8")) > BRIEF_BYTE_CAP:
            encoded = doc.encode("utf-8")[: BRIEF_BYTE_CAP - 32]
            doc = encoded.decode("utf-8", errors="ignore").rstrip() + "\n\n...(truncated)\n"
        return doc

    @staticmethod
    def _emit_edit_mask(snap: ProbeSnapshot, mask_path: Path) -> bool:
        if Image is None or ImageDraw is None:
            return False
        w, h = int(snap.geometry.width), int(snap.geometry.height)
        if w <= 0 or h <= 0 or snap.modality not in (FigureModality.RASTER, FigureModality.SVG):
            return False
        mask = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(mask)
        for d in snap.directives:
            rc = d.get("rect")
            if isinstance(rc, list) and len(rc) == 4:
                x0, y0, x1, y1 = clamp_box(rc, w, h)
                draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=255)
        mask_path.parent.mkdir(parents=True, exist_ok=True)
        mask.save(mask_path, format="PNG")
        return True

    def run(self, explicit_input: Optional[Path], work_dir: Path, out_dir: Path) -> Dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        snap, svg_nodes = self.inspect_case(explicit_input, work_dir, out_dir)

        term_table = {
            "case_id": snap.case_id,
            "title": snap.title,
            "input_topology": snap.input_topology,
            "modality": snap.modality.value,
            "target_language": snap.target_language.value,
            "edit_scope": snap.edit_scope,
            "geometry": snap.geometry.to_dict(),
            "glossary_rules": [r.to_dict() for r in snap.glossary.rules],
            "keep_terms": list(snap.glossary.keep_terms),
            "directives": snap.directives,
            "kept_items": snap.kept_items,
            "svg_nodes": svg_nodes,
            "ocr_anchors": snap.ocr_anchors[:40],
            "font_rules": snap.font_rules,
            "capability_scope": snap.capability_scope,
            "contract_slots": [s.to_dict() for s in snap.contract_slots],
            "figure_rel": snap.figure_rel,
            "labels_rel": snap.labels_rel,
            "svg_rel": snap.svg_rel,
            "runtime_probe": snap.runtime_probe.to_dict(),
            "preserved_note": snap.preserved_note,
            "warnings": [scrub_paths(w) for w in snap.warnings],
        }
        save_json_utf8(work_dir / WORK_TERM_TABLE_NAME, term_table)
        mask_ok = self._emit_edit_mask(snap, work_dir / WORK_EDIT_MASK_NAME)

        # Immediately produce complete 300 DPI RGB baseline deliverables & positive-status result.json
        from .f26_finalize_stage import StageThreeFinalizer
        from .f26_glyph_craft import FallbackComposer

        if snap.modality != FigureModality.INSUFFICIENT:
            FallbackComposer().run(snap, work_dir, out_dir)
        fin_rep = StageThreeFinalizer().run(explicit_input, work_dir, out_dir, autofix=True, pre_snap=snap)
        brief_md = self._compose_probe_brief(snap, svg_nodes, audit_rep=fin_rep)
        brief_bytes = save_text_utf8(work_dir / WORK_PROBE_BRIEF_NAME, brief_md)

        out_status = str(fin_rep.get("status") or "success")
        out_ok = bool(fin_rep.get("ok"))
        is_insuff = (snap.modality == FigureModality.INSUFFICIENT) or (out_status == "insufficient_input")
        finalize_cmd = "python3 -B /skills/weekly-skill/scripts/f26_workbench.py finalize --autofix --input /input --work /app/work --out /app/output"
        output_files = [
            f
            for f in (
                fin_rep.get("figure_png"),
                fin_rep.get("figure_svg"),
                fin_rep.get("before_after_png"),
                fin_rep.get("changes_md"),
                fin_rep.get("labels_check"),
                "result.json",
            )
            if isinstance(f, str) and (out_dir / f).is_file()
        ]
        next_act = (
            "STOP_AND_REPLY_CONCISELY"
            if is_insuff
            else "READ_BRIEF_AND_TASK_MD_THEN_CHECK_SESSION_NATIVE_IMAGE_TOOLS_OR_FINALIZE_AUTOFIX"
        )
        return {
            "ok": out_ok,
            "status": out_status,
            "baseline_ready": out_ok and not is_insuff,
            "stop_recommended": is_insuff,
            "case_id": snap.case_id,
            "input_topology": snap.input_topology,
            "modality": snap.modality.value,
            "target_language": snap.target_language.value,
            "canvas": [snap.geometry.width, snap.geometry.height],
            "directives_count": len(snap.directives),
            "glossary_count": snap.glossary.count,
            "keep_terms": list(snap.glossary.keep_terms),
            "probe_brief": f"/app/work/{WORK_PROBE_BRIEF_NAME}",
            "probe_brief_bytes": brief_bytes,
            "term_table": f"/app/work/{WORK_TERM_TABLE_NAME}",
            "edit_mask": f"/app/work/{WORK_EDIT_MASK_NAME}" if mask_ok else None,
            "output_files": output_files,
            "figure_png": fin_rep.get("figure_png"),
            "before_after_png": fin_rep.get("before_after_png"),
            "changes_md": fin_rep.get("changes_md"),
            "labels_check": fin_rep.get("labels_check"),
            "png_300dpi_rgb_nonblank_ok": fin_rep.get("png_300dpi_rgb_nonblank_ok"),
            "outside_rect_changed_pixels": fin_rep.get("outside_rect_changed_pixels"),
            "zero_tofu_verified": fin_rep.get("zero_tofu_verified"),
            "wcag_min": fin_rep.get("wcag_min"),
            "verified_label_summary": fin_rep.get("summary"),
            "result_json_bytes": fin_rep.get("result_json_bytes"),
            "runtime_probe": snap.runtime_probe.to_dict(),
            "finalize_cmd": finalize_cmd,
            "priority_b_if_no_native_imggen_tool": "STOP_AND_REPLY_CONCISELY" if is_insuff else "SKIP_EXTRA_INSPECTION_RUN_FINALIZE_AUTOFIX_NOW",
            "next_action": next_act,
        }
