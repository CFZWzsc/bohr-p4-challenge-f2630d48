"""Dual-channel case intake, multi-schema glossary compiler, contract parser, and runtime probe."""
from __future__ import annotations

import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple

try:
    from PIL import Image, ImageChops  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageChops = None  # type: ignore

try:
    import yaml as _yaml  # type: ignore
except ImportError:  # pragma: no cover
    _yaml = None  # type: ignore

from .auto_planner import InputTopologyResolver
from .schema_models import (
    CaseContext,
    ContractShape,
    ContractSlot,
    GlossaryPack,
    HAN_GLYPH_RX,
    LanguageMode,
    RasterProbe,
    RectBox,
    RgbColor,
    RuntimeCapabilityReport,
    TermEntry,
    WorkflowChannel,
    is_valid_image_env_var,
    redact_secrets,
    safe_read_json,
    write_utf8_json,
    write_utf8_text,
)

RECT_COORD_RX = re.compile(r"\[\s*(\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*\]")
NEGATED_SPAN_RX = re.compile(
    r"(?:无需|不需要|不要|切勿|严禁|禁止|不得|不用|不额外|不必|避免|无须|并非|非|切忌|"
    r"do\s+not|don't|never|without|no\s+need\s+to|must\s+not|avoid|not\s+required\s+to)"
    r"[^。；;！!？?\n\.]{0,44}(?:双语|中英双语|中英对照|中文|汉语|英文|英语|翻译|bilingual|chinese|english|translate)",
    re.IGNORECASE,
)

_META_KEYS = frozenset({
    "version", "schema", "schema_version", "case_id", "topic_id", "title",
    "description", "source_language", "target_language", "output_language",
    "language", "notes", "comment", "comments", "updated_at", "author",
    "policy", "font_rules", "rules", "metadata", "meta",
})
_CONTAINER_FIELDS = (
    "terms", "glossary", "terminology", "mappings", "pairs", "translations",
    "items", "entries", "labels", "replacements", "dictionary", "term_map",
    "bilingual", "en_to_zh", "zh_to_en", "data", "rows", "records",
    "categories", "groups", "sections",
)
_PRESERVE_FIELDS = frozenset({
    "keep_as_is", "keep_unchanged", "keep_en", "keep_original", "keep",
    "do_not_translate", "preserved_terms", "preserve_terms", "preserve",
    "preserve_as_is", "abbreviations", "retain", "retain_terms", "unchanged",
})
_SRC_KEYS = (
    "term", "token", "symbol",
    "en", "english", "en_us", "en_US", "source", "src", "from",
    "original", "before", "old", "label_en", "term_en", "orig",
)
_TGT_KEYS = (
    "zh", "chinese", "zh_cn", "zh_CN", "target", "dst", "to", "cn",
    "translation", "translated", "after", "new", "label_zh", "term_zh", "corrected",
)
_KEEP_ACTION_TOKENS = frozenset({"keep", "keep_as_is", "preserve", "retain", "unchanged"})
_SCHEMA_RECORD_KEYS = frozenset({
    "action", "op", "term", "token", "symbol", "source", "src", "en", "english",
    "before", "target", "dst", "zh", "chinese", "after", "note", "notes", "category",
})


def extract_task_edit_hints(task_md: str) -> Dict[str, List[str]]:
    """Extract conservative before/after/delete phrase hints from task markdown for OCR QA."""
    if not task_md:
        return {"before": [], "after": [], "delete": []}
    before_list: List[str] = []
    after_list: List[str] = []
    delete_list: List[str] = []

    pair_rx_list = (
        re.compile(r"`([^`\n]{2,64})`\s*(?:->|→|=>)\s*`([^`\n]{2,96})`"),
        re.compile(r"将\s*[`\"“]([^`\"”\n]{2,64})[`\"”]\s*(?:修正为|修改为|改为|替换为|规范为)\s*[`\"“]([^`\"”\n]{2,96})[`\"”]"),
        re.compile(r"[`\"“]([^`\"”\n]{2,64})[`\"”]\s*(?:修正为|修改为|改为|替换为|规范为)\s*[`\"“]([^`\"”\n]{2,96})[`\"”]"),
    )
    for rx in pair_rx_list:
        for hit in rx.finditer(task_md):
            b_tok, a_tok = hit.group(1).strip(), hit.group(2).strip()
            if b_tok and a_tok and b_tok != a_tok:
                if b_tok not in before_list:
                    before_list.append(b_tok)
                if a_tok not in after_list:
                    after_list.append(a_tok)

    del_rx = re.compile(r"(?:删除|擦除|移除|去除|delete|erase|remove)[^。\n]{0,30}[`\"“]([^`\"”\n]{2,64})[`\"”]", re.I)
    for hit in del_rx.finditer(task_md):
        tok = hit.group(1).strip()
        if tok and tok not in delete_list:
            delete_list.append(tok)

    return {"before": before_list[:16], "after": after_list[:16], "delete": delete_list[:8]}


class GlossaryCompiler:
    """Normalizes heterogeneous terms.json layouts into a canonical GlossaryPack."""

    @staticmethod
    def _first_str(obj: Dict[str, Any], keys: Sequence[str]) -> Optional[str]:
        for k in keys:
            val = obj.get(k)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None

    def _iter_preserved(self, payload: Any) -> Iterator[str]:
        if isinstance(payload, str) and payload.strip():
            yield payload.strip()
        elif isinstance(payload, list):
            for elem in payload:
                if isinstance(elem, str) and elem.strip():
                    yield elem.strip()
                elif isinstance(elem, dict):
                    tok = self._first_str(elem, ("term", "en", "source", "text", "name"))
                    if tok:
                        yield tok

    def _iter_records(self, node: Any, cat: str = "", depth: int = 0) -> Iterator[Tuple[str, Any]]:
        if depth > 5 or node is None:
            return
        if isinstance(node, list):
            for elem in node:
                if isinstance(elem, dict):
                    src = self._first_str(elem, _SRC_KEYS)
                    tgt = self._first_str(elem, _TGT_KEYS)
                    act_tok = str(elem.get("action") or elem.get("op") or "").strip().lower()
                    keep_flag = (act_tok in _KEEP_ACTION_TOKENS) or any(
                        bool(elem.get(fk)) for fk in ("keep_en", "keep_original", "preserve", "do_not_translate")
                    )
                    if keep_flag and src:
                        yield ("keep", src)
                    elif src and tgt:
                        note = str(elem.get("note") or elem.get("notes") or "")
                        ecat = str(elem.get("category") or cat)
                        yield ("entry", TermEntry(source=src, target=tgt, category=ecat, note=note))
                    elif any(str(k).lower() in _SCHEMA_RECORD_KEYS for k in elem.keys()):
                        # Never fall through schema-record dicts to dict.items() (prevents 'term'->'CNN'/'action'->'keep' leaks)
                        for ck in _CONTAINER_FIELDS:
                            if isinstance(elem.get(ck), (list, dict)):
                                yield from self._iter_records(elem[ck], cat=cat or ck, depth=depth + 1)
                    else:
                        yield from self._iter_records(elem, cat=cat, depth=depth + 1)
                elif isinstance(elem, (list, tuple)) and len(elem) >= 2:
                    if isinstance(elem[0], str) and isinstance(elem[1], str):
                        yield ("entry", TermEntry(source=elem[0].strip(), target=elem[1].strip(), category=cat))
            return

        if isinstance(node, dict):
            for pk in _PRESERVE_FIELDS:
                if pk in node:
                    for item in self._iter_preserved(node[pk]):
                        yield ("keep", item)

            act_tok = str(node.get("action") or node.get("op") or "").strip().lower()
            direct_src = self._first_str(node, _SRC_KEYS)
            direct_tgt = self._first_str(node, _TGT_KEYS)
            if (act_tok in _KEEP_ACTION_TOKENS) and direct_src:
                yield ("keep", direct_src)
                return
            if direct_src and direct_tgt:
                yield ("entry", TermEntry(source=direct_src, target=direct_tgt, category=cat))
                return

            visited_containers: Set[str] = set()
            for ck in _CONTAINER_FIELDS:
                if isinstance(node.get(ck), (list, dict)):
                    visited_containers.add(ck)
                    yield from self._iter_records(node[ck], cat=cat or ck, depth=depth + 1)

            for raw_k, raw_v in node.items():
                ks = str(raw_k).strip()
                k_low = ks.lower()
                if not ks or ks in visited_containers or k_low in _META_KEYS or k_low in _PRESERVE_FIELDS:
                    continue
                if isinstance(raw_v, str) and raw_v.strip():
                    if k_low not in _SCHEMA_RECORD_KEYS:
                        yield ("entry", TermEntry(source=ks, target=raw_v.strip(), category=cat))
                elif isinstance(raw_v, dict):
                    sub_act = str(raw_v.get("action") or raw_v.get("op") or "").strip().lower()
                    if (sub_act in _KEEP_ACTION_TOKENS) or any(bool(raw_v.get(fk)) for fk in ("keep_en", "keep_original", "do_not_translate")):
                        yield ("keep", ks)
                    else:
                        nested_tgt = self._first_str(raw_v, _TGT_KEYS + ("en",))
                        if nested_tgt:
                            yield ("entry", TermEntry(source=ks, target=nested_tgt, category=cat, note=str(raw_v.get("note") or "")))
                        else:
                            yield from self._iter_records(raw_v, cat=ks, depth=depth + 1)
                elif isinstance(raw_v, list):
                    yield from self._iter_records(raw_v, cat=ks, depth=depth + 1)

    def compile(self, raw_payload: Any) -> GlossaryPack:
        if raw_payload is None:
            return GlossaryPack(schema_style="absent")
        style = (
            "list_schema" if isinstance(raw_payload, list)
            else ("nested_schema" if isinstance(raw_payload, dict) and any(isinstance(v, (dict, list)) for v in raw_payload.values()) else "flat_map")
        )
        entries: List[TermEntry] = []
        keep_list: List[str] = []
        seen_pairs: Set[Tuple[str, str]] = set()
        seen_keep: Set[str] = set()

        for kind, val in self._iter_records(raw_payload):
            if kind == "keep":
                if val and val not in seen_keep:
                    seen_keep.add(val)
                    keep_list.append(val)
            elif kind == "entry":
                ent: TermEntry = val
                if not ent.source or not ent.target:
                    continue
                if ent.source == ent.target:
                    if ent.source not in seen_keep:
                        seen_keep.add(ent.source)
                        keep_list.append(ent.source)
                elif (ent.source, ent.target) not in seen_pairs:
                    seen_pairs.add((ent.source, ent.target))
                    entries.append(ent)

        return GlossaryPack(entries=entries, preserved_terms=keep_list, schema_style=style)


class ContractInterpreter:
    """Interprets path_object, flat_descriptor, and envelope output_contract specifications."""

    def parse(self, contract: Dict[str, Any]) -> Tuple[ContractShape, List[ContractSlot], str, str, Optional[str], bool]:
        if not isinstance(contract, dict) or not contract:
            return ContractShape.UNSPECIFIED, [], "figure.png", "labels_check.json", None, False

        is_envelope = any(k in contract and isinstance(contract[k], dict) for k in ("properties", "fields"))
        flat_map: Dict[str, Any] = {}
        req_set = set(contract.get("required") or []) if isinstance(contract.get("required"), list) else set()

        if is_envelope:
            for holder in ("properties", "fields"):
                sub = contract.get(holder)
                if isinstance(sub, dict):
                    for sk, sv in sub.items():
                        flat_map.setdefault(str(sk), sv)
        for k, v in contract.items():
            if k not in ("properties", "fields", "type", "required", "additionalProperties", "description"):
                flat_map.setdefault(str(k), v)

        slots: List[ContractSlot] = []
        saw_path_obj = False
        saw_flat = False
        fig_rel = "figure.png"
        lbl_rel = "labels_check.json"
        svg_rel: Optional[str] = None
        svg_req = False

        for key, spec in flat_map.items():
            if isinstance(spec, dict):
                dtype = str(spec.get("type") or "any")
                is_pobj = dtype == "path"
                saw_path_obj = saw_path_obj or is_pobj
                rel_val = spec.get("value") or spec.get("path") or (spec.get("default") if isinstance(spec.get("default"), str) else None)
                rel_str = str(rel_val).strip() if rel_val else None
                raw_enum = spec.get("enum") or spec.get("allowed") or spec.get("values") or []
                enum_list = [str(x) for x in raw_enum] if isinstance(raw_enum, list) else []
                req_flag = bool(spec.get("required", key in req_set or True))
                slots.append(ContractSlot(key=key, declared_type=dtype, required=req_flag, default_rel=rel_str, allowed_enum=enum_list, is_path_object=is_pobj))
            elif isinstance(spec, str):
                saw_flat = True
                rel_str = spec.strip() if "." in spec else None
                slots.append(ContractSlot(key=key, declared_type="string", required=(key in req_set or True), default_rel=rel_str, is_path_object=False))
            else:
                slots.append(ContractSlot(key=key, declared_type="any", required=False))

            cur_rel = slots[-1].default_rel or ""
            low = cur_rel.lower()
            if cur_rel:
                if key in ("figure", "updated_figure", "output_figure", "image") or low.endswith(".png"):
                    fig_rel = cur_rel
                elif key in ("labels_check", "label_check", "text_changes") or low.endswith(".json"):
                    lbl_rel = cur_rel
                elif key in ("editable_svg", "corrected_svg", "figure_svg", "svg") or low.endswith(".svg"):
                    svg_rel = cur_rel
                    svg_req = True

        shape = (
            ContractShape.ENVELOPE if is_envelope
            else (ContractShape.PATH_OBJECT if saw_path_obj else (ContractShape.FLAT_DESCRIPTOR if saw_flat else ContractShape.UNSPECIFIED))
        )
        return shape, slots, fig_rel, lbl_rel, svg_rel, svg_req


class LanguageResolver:
    """Determines output language while guarding against Chinese prompts for English-only figures."""

    @staticmethod
    def resolve(
        task_md: str,
        title: str,
        font_rules: Dict[str, Any],
        cap_scope: Dict[str, Any],
        glossary: GlossaryPack,
        case_json: Dict[str, Any],
    ) -> LanguageMode:
        for src in (font_rules, cap_scope, case_json):
            for field_name in ("target_language", "output_language", "language", "output_version", "target_version", "lang", "locale", "language_mode"):
                coerced = LanguageMode.coerce(src.get(field_name))
                if coerced is not None:
                    return coerced

        forbidden = [str(x).lower() for x in (cap_scope.get("forbidden_operations") or [])]
        if any(tok in item for item in forbidden for tok in ("translate_to_chinese", "translate_to_zh", "chinese_translation", "翻译为中文", "译成中文")):
            return LanguageMode.EN
        if cap_scope.get("no_translation") is True or cap_scope.get("keep_english") is True:
            return LanguageMode.EN

        combined = f"{title}\n{task_md}"
        raw_low = combined.lower()
        stripped_low = NEGATED_SPAN_RX.sub(" ", combined).lower()

        # Anti-translation cues must be checked on raw text; positive language cues on negation-stripped text
        en_lock_cues = ("保持英文", "全英文", "仅英文", "纯英文", "不要翻译成中文", "严禁翻译", "严禁将图稿翻译", "请勿译为中文", "keep english", "do not translate into chinese")
        if any(cue in raw_low for cue in en_lock_cues) or any(cue in stripped_low for cue in ("english only", "english-only")):
            return LanguageMode.EN
        bi_cues = ("双语版本", "中英对照", "中英双语", "双语排版", "双语图", "bilingual")
        if any(cue in stripped_low for cue in bi_cues):
            return LanguageMode.BILINGUAL
        if glossary.entries and any(HAN_GLYPH_RX.search(e.target) for e in glossary.entries):
            return LanguageMode.ZH
        zh_cues = ("转为中文", "整图转中文", "按词表转中文", "按确认词表转中文", "中文版本", "改为中文", "translate to chinese")
        if any(cue in stripped_low for cue in zh_cues):
            return LanguageMode.ZH
        return LanguageMode.EN


class RuntimeEnvironmentScanner:
    """Inspects mounted runtime manifests and env hints with strict non-image filtering and redaction."""

    DEFAULT_MANIFEST_PATHS = (
        Path("/app/environment/resources.yaml"),
        Path("/workspace/environment/resources.yaml"),
        Path("/environment/resources.yaml"),
        Path("/input/environment/resources.yaml"),
        Path("/app/resources.yaml"),
    )

    def __init__(self, extra_roots: Optional[Sequence[Path]] = None) -> None:
        self.extra_roots = list(extra_roots or [])

    def _iter_manifest_candidates(self) -> Iterator[Path]:
        seen: Set[str] = set()
        for root in self.extra_roots:
            for rel in ("environment/resources.yaml", "resources.yaml"):
                cand = root / rel
                key = str(cand)
                if key not in seen:
                    seen.add(key)
                    yield cand
        for cand in self.DEFAULT_MANIFEST_PATHS:
            key = str(cand)
            if key not in seen:
                seen.add(key)
                yield cand

    def scan(self) -> RuntimeCapabilityReport:
        manifests: List[Dict[str, Any]] = []
        helpers: List[Dict[str, Any]] = []
        seen_helpers: Set[str] = set()

        for mpath in self._iter_manifest_candidates():
            if not mpath.is_file():
                continue
            raw = redact_secrets(mpath.read_text(encoding="utf-8", errors="replace"))
            parsed: Any = None
            if _yaml is not None:
                try:
                    parsed = _yaml.safe_load(raw)
                except Exception:
                    parsed = None
            manifests.append({
                "name": mpath.name,
                "parent": mpath.parent.name,
                "bytes": len(raw.encode("utf-8")),
                "excerpt": raw[:2800],
                "has_image_keyword": bool(re.search(r"(image_edit|image_gen|imggen|nano_banana|imagen|seedream|flux|dalle|wanx|生图|图像编辑)", raw, re.I)),
                "parsed_keys": sorted(parsed.keys()) if isinstance(parsed, dict) else [],
            })
            common_dir = mpath.parent / "common"
            if common_dir.is_dir():
                for script_p in sorted(common_dir.iterdir()):
                    if script_p.is_file() and script_p.suffix.lower() in (".py", ".sh") and script_p.name not in seen_helpers:
                        seen_helpers.add(script_p.name)
                        head = redact_secrets(script_p.read_text(encoding="utf-8", errors="replace")[:800])
                        helpers.append({
                            "name": script_p.name,
                            "is_image_helper": bool(re.search(r"(image|imggen|edit|gemini|imagen|seedream|flux|dalle)", script_p.name + " " + head, re.I)),
                            "preview": head[:300],
                        })

        img_envs = sorted(
            k for k, v in os.environ.items()
            if v and is_valid_image_env_var(k)
        )
        signal = (
            bool(img_envs)
            or any(m.get("has_image_keyword") for m in manifests)
            or any(h.get("is_image_helper") for h in helpers)
        )
        return RuntimeCapabilityReport(
            manifest_excerpts=manifests,
            helper_scripts=helpers,
            image_env_vars=img_envs,
            native_image_signal=signal,
        )


class OcrBackendAdapter:
    """Optional RapidOCR / Tesseract wrapper guarded strictly against missing runtime dependencies."""

    @staticmethod
    def scan_image(img_path: Path, max_boxes: int = 100) -> Dict[str, Any]:
        if not img_path.is_file():
            return {"available": False, "backend": None, "boxes": []}
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            engine = RapidOCR()
            rows, _ = engine(str(img_path))
            boxes = [
                {
                    "text": str(row[1]),
                    "bbox": [
                        int(min(pt[0] for pt in row[0])),
                        int(min(pt[1] for pt in row[0])),
                        int(max(pt[0] for pt in row[0])),
                        int(max(pt[1] for pt in row[0])),
                    ],
                    "score": round(float(row[2]), 3),
                }
                for row in (rows or [])[:max_boxes]
            ]
            return {"available": True, "backend": "rapidocr_onnxruntime", "boxes": boxes}
        except ImportError:
            pass
        except Exception:
            pass

        try:
            import pytesseract  # type: ignore

            if shutil.which("tesseract") and Image is not None:
                with Image.open(img_path) as raw_im:
                    rgb = raw_im.convert("RGB")
                table = pytesseract.image_to_data(rgb, output_type=pytesseract.Output.DICT)
                boxes = []
                for idx, txt in enumerate(table.get("text") or []):
                    clean = str(txt or "").strip()
                    if not clean:
                        continue
                    x, y = int(table["left"][idx]), int(table["top"][idx])
                    w, h = int(table["width"][idx]), int(table["height"][idx])
                    boxes.append({"text": clean, "bbox": [x, y, x + w, y + h], "score": round(float(table["conf"][idx]) / 100.0, 3)})
                    if len(boxes) >= max_boxes:
                        break
                return {"available": True, "backend": "pytesseract", "boxes": boxes}
        except ImportError:
            pass
        except Exception:
            pass
        return {"available": False, "backend": None, "boxes": []}


class CaseIntakeEngine:
    """Loads dual-channel inputs (original.png + task.md and/or case.json/SVG/terms/rules) and writes blueprints."""

    def __init__(self, extra_env_roots: Optional[Sequence[Path]] = None) -> None:
        self.glossary_compiler = GlossaryCompiler()
        self.contract_parser = ContractInterpreter()
        self.env_scanner = RuntimeEnvironmentScanner(extra_roots=extra_env_roots)

    @staticmethod
    def _locate_file(base_dir: Path, case_json: Dict[str, Any], candidates: Sequence[str]) -> Optional[Path]:
        wanted = {c.lower() for c in candidates}
        for name in candidates:
            direct = base_dir / name
            if direct.is_file():
                return direct
        for entry in case_json.get("input_files") or []:
            raw = entry.get("path") if isinstance(entry, dict) else (entry if isinstance(entry, str) else "")
            if not raw:
                continue
            fname = Path(raw).name
            if fname.lower() in wanted:
                for probe in (base_dir / fname, base_dir / raw.lstrip("/\\"), Path(raw)):
                    if probe.is_file():
                        return probe
        return None

    @staticmethod
    def _probe_raster(png_path: Optional[Path]) -> RasterProbe:
        if png_path is None or not png_path.is_file():
            return RasterProbe(present=False)
        size_b = png_path.stat().st_size
        if Image is None:
            return RasterProbe(present=True, filename=png_path.name, size_bytes=size_b)
        try:
            with Image.open(png_path) as im:
                w, h = im.size
                mode = im.mode
                dpi_raw = im.info.get("dpi")
                dpi = [round(float(dpi_raw[0]), 1), round(float(dpi_raw[1]), 1)] if isinstance(dpi_raw, (tuple, list)) and len(dpi_raw) >= 2 else None
                rgb = im.convert("RGB")
                edges = {
                    "top": [rgb.getpixel((x, 0)) for x in range(0, w, max(1, w // 40))],
                    "bottom": [rgb.getpixel((x, h - 1)) for x in range(0, w, max(1, w // 40))],
                    "left": [rgb.getpixel((0, y)) for y in range(0, h, max(1, h // 40))],
                    "right": [rgb.getpixel((w - 1, y)) for y in range(0, h, max(1, h // 40))],
                }
                edge_colors: Dict[str, List[int]] = {}
                edge_uniform: Dict[str, bool] = {}
                for side, samples in edges.items():
                    med = [sorted(p[ch] for p in samples)[len(samples) // 2] for ch in range(3)]
                    spread = max(abs(p[0] - med[0]) + abs(p[1] - med[1]) + abs(p[2] - med[2]) for p in samples)
                    edge_colors[side] = med
                    edge_uniform[side] = spread <= 24
                return RasterProbe(
                    present=True, filename=png_path.name, width=w, height=h, mode=mode,
                    dpi=dpi, size_bytes=size_b, edge_colors=edge_colors, edge_uniform=edge_uniform,
                )
        except Exception:
            return RasterProbe(present=True, filename=png_path.name, size_bytes=size_b)

    @staticmethod
    def _probe_rect_region(png_path: Path, box: RectBox) -> Dict[str, Any]:
        if Image is None or ImageChops is None or not png_path.is_file():
            return {"rect": box.to_int_list()}
        with Image.open(png_path) as raw_im:
            rgb = raw_im.convert("RGB")
        w, h = rgb.size
        cb = box.clamped(float(w), float(h))
        x0, y0, x1, y1 = cb.to_int_list()
        crop = rgb.crop((x0, y0, x1, y1))
        cw, ch = crop.size
        perimeter = (
            [crop.getpixel((x, 0)) for x in range(cw)]
            + [crop.getpixel((x, ch - 1)) for x in range(cw)]
            + [crop.getpixel((0, y)) for y in range(ch)]
            + [crop.getpixel((cw - 1, y)) for y in range(ch)]
        )
        bg = RgbColor(*(sorted(p[c] for p in perimeter)[len(perimeter) // 2] for c in range(3)))
        delta = ImageChops.difference(crop, Image.new("RGB", (cw, ch), tuple(bg))).convert("L")
        ink_bb = delta.point(lambda v: 255 if v >= 28 else 0).getbbox()
        inks = [RgbColor(*p) for p in crop.getdata() if bg.l1_distance(RgbColor(*p)) >= 75]
        if inks:
            top_slice = sorted(inks, key=lambda c: c.contrast_with(bg), reverse=True)[: max(1, len(inks) // 6)]
            chosen = Counter(top_slice).most_common(1)[0][0]
            if chosen.r >= 238 and chosen.g >= 238 and chosen.b >= 238 and RgbColor(255, 255, 255).contrast_with(bg) >= 4.5:
                chosen = RgbColor(255, 255, 255)
        else:
            chosen = RgbColor(255, 255, 255) if (bg.r + bg.g + bg.b) < 340 else RgbColor(20, 28, 40)
        est_px = max(10, min(34, int(round((ink_bb[3] - ink_bb[1]) * 1.15)))) if ink_bb else max(10, int(round(ch * 0.46)))
        return {
            "rect": [x0, y0, x1, y1],
            "tight_ink_bbox": [x0 + ink_bb[0], y0 + ink_bb[1], x0 + ink_bb[2], y0 + ink_bb[3]] if ink_bb else None,
            "perimeter_bg_hex": bg.hex_code,
            "dominant_ink_hex": chosen.hex_code,
            "wcag_contrast": round(chosen.contrast_with(bg), 2),
            "suggested_font_px": est_px,
        }

    def load(self, case_arg: Optional[Path] = None) -> CaseContext:
        resolved, topology = InputTopologyResolver.resolve(case_arg)
        if resolved.is_dir():
            in_dir = resolved
            cfile = in_dir / ("input.json" if (in_dir / "input.json").is_file() and not (in_dir / "case.json").is_file() else "case.json")
        else:
            in_dir = resolved.parent
            cfile = resolved

        raw_case, case_err = safe_read_json(cfile)
        warnings: List[str] = [f"case_json:{case_err}"] if case_err else []
        case_json = raw_case if isinstance(raw_case, dict) else {}

        case_id = str(case_json.get("case_id") or case_json.get("id") or in_dir.name or "unnamed_case")
        title = str(case_json.get("title") or "")

        task_path = None
        if isinstance(case_json.get("task_file"), str):
            tf = case_json["task_file"]
            for cand in (in_dir / Path(tf).name, in_dir / tf.lstrip("/\\"), Path(tf)):
                if cand.is_file():
                    task_path = cand
                    break
        if task_path is None:
            task_path = self._locate_file(in_dir, case_json, ("task.md", "prompt.md", "instruction.md"))
        task_md = task_path.read_text(encoding="utf-8-sig", errors="replace") if task_path else str(case_json.get("task_instruction") or "")

        orig_png = self._locate_file(
            in_dir, case_json,
            ("original.png", "input.png", "source.png", "current.png", "figure.png", "original.jpg", "original.jpeg"),
        )
        if orig_png is None and in_dir.is_dir():
            imgs = sorted(p for p in in_dir.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg"))
            orig_png = imgs[0] if imgs else None

        src_svg = None
        for skey in ("svg_path", "figure_path", "figure", "source_svg"):
            val = case_json.get(skey)
            if isinstance(val, str) and val.lower().endswith(".svg"):
                for cand in (in_dir / val, in_dir / Path(val).name, Path(val)):
                    if cand.is_file():
                        src_svg = cand
                        break
            if src_svg is not None:
                break
        if src_svg is None:
            src_svg = self._locate_file(in_dir, case_json, ("original.svg", "figure.svg", "labels.svg", "input.svg"))
        if src_svg is None and in_dir.is_dir():
            svgs = sorted(p for p in in_dir.iterdir() if p.is_file() and p.suffix.lower() == ".svg")
            src_svg = svgs[0] if svgs else None

        inline_labels: List[Dict[str, Any]] = []
        for lkey in ("labels", "texts", "strings", "items"):
            val = case_json.get(lkey)
            if isinstance(val, list) and val:
                inline_labels = [x for x in val if isinstance(x, dict)]
                break

        fp = self._locate_file(in_dir, case_json, ("font_rules.json", "typography.json"))
        fobj, _ = safe_read_json(fp)
        font_rules = fobj if isinstance(fobj, dict) else (case_json.get("font_rules") if isinstance(case_json.get("font_rules"), dict) else {})

        tp = self._locate_file(in_dir, case_json, ("terms.json", "glossary.json", "terminology.json", "bilingual_terms.json"))
        tobj, _ = safe_read_json(tp)
        if tobj is None:
            tobj = case_json.get("terms") or case_json.get("glossary") or case_json.get("terminology")
        glossary = self.glossary_compiler.compile(tobj)

        cp = self._locate_file(in_dir, case_json, ("capability_scope.json",))
        cobj, _ = safe_read_json(cp)
        cap_scope = cobj if isinstance(cobj, dict) else {}

        raw_contract = case_json.get("output_contract") if isinstance(case_json.get("output_contract"), dict) else {}
        cshape, cslots, fig_rel, lbl_rel, svg_rel, svg_req = self.contract_parser.parse(raw_contract)

        lang = LanguageResolver.resolve(task_md, title, font_rules, cap_scope, glossary, case_json)

        if orig_png is not None:
            channel = WorkflowChannel.RASTER
        elif src_svg is not None:
            channel = WorkflowChannel.SVG
        elif inline_labels:
            channel = WorkflowChannel.LABEL_TABLE
        else:
            channel = WorkflowChannel.INSUFFICIENT

        if channel == WorkflowChannel.RASTER:
            scope_blob = (title + " " + task_md).lower()
            trans_cues = ("整图翻译", "全图翻译", "整图转", "全图转", "按确认词表", "按词表转", "whole diagram")
            is_full_glossary = (
                glossary.count >= 4
                or (lang != LanguageMode.EN and any(w in scope_blob for w in trans_cues))
            )
            scope = "full_glossary_conversion" if is_full_glossary else "localized_text_edit"
        elif channel == WorkflowChannel.SVG:
            scope = "vector_svg_revision"
        elif channel == WorkflowChannel.LABEL_TABLE:
            scope = "structured_label_sheet"
        else:
            scope = "insufficient_input"

        # If case.json was absent but original.png + task.md exist (direct Wenyon dual-channel), clear missing warning!
        if channel != WorkflowChannel.INSUFFICIENT and case_err == "missing":
            warnings = [w for w in warnings if w != "case_json:missing"]

        rprobe = self._probe_raster(orig_png)
        rect_probes: List[Dict[str, Any]] = []
        ocr_probe: Dict[str, Any] = {"available": False, "backend": None, "boxes_count": 0, "sample": []}
        if orig_png is not None and orig_png.is_file():
            for hit in RECT_COORD_RX.finditer(task_md):
                box = RectBox(float(hit.group(1)), float(hit.group(2)), float(hit.group(3)), float(hit.group(4)))
                rect_probes.append(self._probe_rect_region(orig_png, box))
                if len(rect_probes) >= 16:
                    break
            ocr_raw = OcrBackendAdapter.scan_image(orig_png, max_boxes=80)
            ocr_probe = {
                "available": ocr_raw["available"],
                "backend": ocr_raw["backend"],
                "boxes_count": len(ocr_raw["boxes"]),
                "sample": ocr_raw["boxes"][:24],
            }

        return CaseContext(
            case_id=case_id,
            title=title,
            input_dir=in_dir,
            case_json=case_json,
            task_md=task_md,
            original_png=orig_png,
            source_svg=src_svg,
            inline_labels=inline_labels,
            font_rules=font_rules,
            glossary=glossary,
            capability_scope=cap_scope,
            output_contract=raw_contract,
            contract_shape=cshape,
            contract_slots=cslots,
            figure_rel=fig_rel,
            labels_rel=lbl_rel,
            svg_rel=svg_rel or ("figure.svg" if channel in (WorkflowChannel.SVG, WorkflowChannel.LABEL_TABLE) else None),
            svg_explicitly_requested=svg_req,
            language=lang,
            channel=channel,
            edit_scope=scope,
            raster_probe=rprobe,
            runtime_report=self.env_scanner.scan(),
            warnings=warnings,
            rect_probes=rect_probes,
            ocr_probe=ocr_probe,
            input_topology=topology,
        )

    def render_prompt_blueprint(self, ctx: CaseContext, font_summary: Dict[str, Any]) -> str:
        lock_note = {
            LanguageMode.EN: "严格锁定全图英文（English-only）：严禁因中文题面将任何图内标签译为中文，图稿与核对表均须保持零汉字。",
            LanguageMode.ZH: "严格锁定规范简体中文：逐条落实下方全部词表，完整保留科学缩写、化学式、数值单位与公式符号，不额外添加未要求的双语副标题。",
            LanguageMode.BILINGUAL: "严格执行中英双语对照排版：主次语种分行清晰（行距 >= 1.24），严禁截断或删减科学限定语。",
        }[ctx.language]

        sections: List[str] = [
            f"# 科研插图文字编辑与双语排版作业蓝图（{ctx.case_id} | {ctx.edit_scope}）",
            "",
            "## 1. 语种锁、字体层级与能力边界",
            f"- 目标语种：`{ctx.language.value}` — {lock_note}",
            f"- 输入字体规则：`{json.dumps(ctx.font_rules, ensure_ascii=False)}`",
            f"- 能力范围限制：`{json.dumps(ctx.capability_scope, ensure_ascii=False)}`",
            f"- 本机无缺字字体链：CJK=`{font_summary.get('cjk_name')}`, Latin=`{font_summary.get('latin_name')}`, Math=`{font_summary.get('math_name')}`",
            "- 期刊排版标准：正文 >= 7 pt（位图 >= 10 px）、面板标签加粗（a/b/c）、线宽 >= 0.5 pt、WCAG 对比度 >= 4.5:1、300 DPI 纯白底 RGB。",
            "",
            "## 2. 原始任务指令（完整无截断）",
            redact_secrets(ctx.task_md.strip()) if ctx.task_md.strip() else "（未检测到 task.md 文本）",
            "",
        ]
        if ctx.glossary.entries or ctx.glossary.preserved_terms:
            sections.append(f"## 3. 全量确认术语表（{ctx.glossary.count} 条映射 + {len(ctx.glossary.preserved_terms)} 条原样保留）")
            for idx, entry in enumerate(ctx.glossary.entries, start=1):
                tag = f" [{entry.category}]" if entry.category else ""
                note = f" — {entry.note}" if entry.note else ""
                sections.append(f"{idx}. `{entry.source}` -> `{entry.target}`{tag}{note}")
            if ctx.glossary.preserved_terms:
                sections.append("")
                sections.append("### 原样保留不翻译清单（keep_as_is）")
                sections.append(", ".join(f"`{t}`" for t in ctx.glossary.preserved_terms))
            sections.append("")

        sections.extend([
            "## 4. 科学符号、排版美学与非目标元素保真要求",
            "- 科学符号逐字准确：真实上下标与希腊字母（`ΔG`, `°C`, `μm`, `cm⁻¹`, `α`, `β`, `γ`, `CO₂`, `R²`, `≤`, `≥`, `±`），小数（如 `p = 0.05`）与数值单位严禁跨行拆分。",
            "- 变量与物种名（如 *p*, *n*, *E. coli*）在矢量模式下保持规范斜体，普通单位与化学元素保持正体。",
            "- 局部定点修改严守原图纵横比与画面构图，未列出的插画、坐标曲线、颜色编码、箭头连接及原生白边留白 100% 保持原样，不增加黑边或异色边框。",
            "",
            "## 5. 运行环境图像编辑能力探测（已脱敏）",
            f"- `native_image_signal`: `{ctx.runtime_report.native_image_signal}`",
            f"- 检出有效生图环境变量名：`{ctx.runtime_report.image_env_vars}`",
            f"- 容器辅助脚本：`{[h['name'] for h in ctx.runtime_report.helper_scripts]}`",
            "",
        ])
        return "\n".join(sections)

    def analyze_to_work(self, case_arg: Optional[Path], work_dir: Path, font_summary: Dict[str, Any]) -> Dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        ctx = self.load(case_arg)
        bp_text = self.render_prompt_blueprint(ctx, font_summary)
        bp_path = work_dir / "prompt_blueprint.md"
        write_utf8_text(bp_path, bp_text)

        manifest = {
            "case_id": ctx.case_id,
            "title": ctx.title,
            "input_topology": ctx.input_topology,
            "channel": ctx.channel.value,
            "edit_scope": ctx.edit_scope,
            "target_language": ctx.language.value,
            "contract_shape": ctx.contract_shape.value,
            "deliverable_paths": {
                "figure": ctx.figure_rel,
                "labels_check": ctx.labels_rel,
                "svg": ctx.svg_rel,
                "svg_requested": ctx.svg_explicitly_requested,
            },
            "raster_probe": ctx.raster_probe.to_dict(),
            "source_svg": ctx.source_svg.name if ctx.source_svg else None,
            "inline_labels_count": len(ctx.inline_labels),
            "font_rules": ctx.font_rules,
            "capability_scope": ctx.capability_scope,
            "glossary_counts": {"terms": ctx.glossary.count, "keep_as_is": len(ctx.glossary.preserved_terms)},
            "task_edit_hints": extract_task_edit_hints(ctx.task_md),
            "task_rect_probes": ctx.rect_probes,
            "ocr_probe": ctx.ocr_probe,
            "font_discovery": font_summary,
            "runtime_capabilities": ctx.runtime_report.to_dict(),
            "blueprint_file": bp_path.name,
            "warnings": ctx.warnings,
        }
        write_utf8_json(work_dir / "intake_manifest.json", manifest)
        return {
            "ok": True,
            "case_id": ctx.case_id,
            "channel": ctx.channel.value,
            "edit_scope": ctx.edit_scope,
            "target_language": ctx.language.value,
            "native_image_signal": ctx.runtime_report.native_image_signal,
            "terms_count": ctx.glossary.count,
            "keep_count": len(ctx.glossary.preserved_terms),
            "rect_probes_count": len(ctx.rect_probes),
            "blueprint_path": str(bp_path.name),
            "manifest_path": "intake_manifest.json",
            "deliverable_paths": manifest["deliverable_paths"],
            "font_discovery": font_summary,
            "warnings": ctx.warnings,
        }
