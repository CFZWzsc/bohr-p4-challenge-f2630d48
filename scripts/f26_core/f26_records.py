"""Domain dataclasses, enums, safe UTF-8 I/O, sanitization, and dynamic vision-tool detection."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Package-unique /app/work/* filenames (zero collision with sibling variants)
WORK_TERM_TABLE_NAME = "f26_term_table.json"
WORK_PROBE_BRIEF_NAME = "f26_probe_brief.md"
WORK_DIRECTIVE_NAME = "f26_edit_directive.json"
WORK_NATIVE_CANVAS_NAME = "f26_native_canvas.png"
WORK_VECTOR_CANVAS_NAME = "f26_vector_canvas.svg"
WORK_FALLBACK_LOG_NAME = "f26_fallback_trace.json"
WORK_OCR_AUDIT_NAME = "f26_ocr_audit.json"
WORK_EDIT_MASK_NAME = "f26_edit_mask.png"

BRIEF_BYTE_CAP = 4400
DIRECTIVE_BYTE_CAP = 10500
RESULT_BYTE_CAP = 18500

HAN_CHAR_PATTERN = re.compile(r"[\u4e00-\u9fff]")
HOST_PATH_PATTERN = re.compile(
    r"(?:[A-Za-z]:(?:\\\\|\\|/)[^\s\"',;)}\]]+|"
    r"/(?:home|Users)/[^\s\"',;)}\]]+)",
    re.IGNORECASE,
)
SECRET_TOKEN_PATTERN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_\-]{12,}|asp_[A-Za-z0-9_\-]{10,}|cpk_[A-Za-z0-9_\-]{10,}|"
    r"ghp_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_\-]{20,}|eyJ[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{10,})\b"
)
IGNORED_ENV_PREFIXES = ("ANTIGRAVITY_", "PYTHON", "CONDA_", "VIRTUAL_ENV", "BOHR_PRODUCT_")
IGNORED_ENV_SUFFIXES = ("_DIR", "_PATH", "_HOME", "_ROOT", "_BIN", "_EXE", "_TMP", "_TEMP", "_CACHE")
MULTIMODAL_API_KEYS = frozenset({"GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"})
MULTIMODAL_ENV_PREFIXES = ("BOHR_IMGGEN_", "IMAGE_GEN_")
IMAGE_ENV_HINTS = ("IMAGE", "IMGGEN", "FLUX", "SDXL", "DALLE", "IMAGEN", "REPLICATE", "STABILITY", "IDEOGRAM", "SEEDREAM", "WANX", "VISION_EDIT")


class LangTarget(str, Enum):
    EN = "en"
    ZH = "zh"
    BILINGUAL = "bilingual"

    @classmethod
    def coerce(cls, raw: Optional[str]) -> "LangTarget":
        tok = (raw or "").strip().lower()
        match tok:
            case "zh" | "zh-cn" | "zh_cn" | "cn" | "chinese" | "简体中文" | "中文":
                return cls.ZH
            case "bilingual" | "zh-en" | "en-zh" | "zh_en" | "en_zh" | "dual" | "中英双语" | "双语":
                return cls.BILINGUAL
            case "en" | "en-us" | "en_us" | "english" | "英文" | "英语":
                return cls.EN
            case _:
                return cls.EN


class FigureModality(str, Enum):
    RASTER = "raster"
    SVG = "svg"
    LABEL_TABLE = "label_table"
    INSUFFICIENT = "insufficient"


class EditVerbKind(str, Enum):
    CORRECTED = "corrected"
    TRANSLATED = "translated"
    WRAPPED = "wrapped"
    DELETED = "deleted"
    KEPT = "kept"

    @classmethod
    def parse(cls, raw: Optional[str]) -> "EditVerbKind":
        tok = (raw or "").strip().lower()
        match tok:
            case "translate" | "translated" | "localize" | "localized" | "glossary" | "term":
                return cls.TRANSLATED
            case "delete" | "deleted" | "erase" | "erased" | "remove" | "removed":
                return cls.DELETED
            case "wrap" | "wrapped" | "reflow" | "multiline" | "title_wrap":
                return cls.WRAPPED
            case "keep" | "kept" | "preserve" | "preserved" | "unchanged" | "retain":
                return cls.KEPT
            case _:
                return cls.CORRECTED


@dataclass(frozen=True, slots=True)
class CanvasGeometry:
    width: int = 0
    height: int = 0
    dpi_x: float = 0.0
    dpi_y: float = 0.0
    color_mode: str = ""
    backdrop_hex: str = "#FFFFFF"
    has_alpha: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class TermRule:
    source: str
    target: str
    category: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"source": self.source, "target": self.target, "category": self.category}


@dataclass(slots=True)
class GlossaryBundle:
    rules: List[TermRule] = field(default_factory=list)
    keep_terms: List[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.rules)

    def ordered_by_length(self) -> List[TermRule]:
        return sorted(self.rules, key=lambda r: len(r.source), reverse=True)

    def lookup(self, text: str, lang: LangTarget) -> str:
        needle = re.sub(r"\s+", " ", (text or "").strip())
        if not needle or not self.rules:
            return text
        needle_low = needle.lower()
        exact = next(
            (r.target for r in self.rules if re.sub(r"\s+", " ", r.source.strip()).lower() == needle_low),
            None,
        )
        if exact is not None:
            return f"{exact}\n({needle})" if lang == LangTarget.BILINGUAL else exact
        mutated = needle
        hit = False
        for rule in self.ordered_by_length():
            if rule.source and rule.source in mutated:
                mutated = mutated.replace(rule.source, rule.target)
                hit = True
        if not hit:
            return text
        return f"{mutated}\n({needle})" if lang == LangTarget.BILINGUAL else mutated


@dataclass(frozen=True, slots=True)
class ContractSlotSpec:
    key: str
    is_path_object: bool = False
    default_rel: Optional[str] = None
    required: bool = True
    enum_values: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "is_path_object": self.is_path_object,
            "default_rel": self.default_rel,
            "required": self.required,
            "enum_values": list(self.enum_values),
        }


@dataclass(frozen=True, slots=True)
class RuntimeVisionProbe:
    env_signals: Tuple[str, ...] = ()
    resource_hints: Tuple[str, ...] = ()
    ocr_backend: Optional[str] = None
    svg_raster_backends: Tuple[str, ...] = ()
    image_tool_policy: str = "prefer_runtime_native_image_tool_when_exposed"

    @property
    def env_detected(self) -> bool:
        return bool(self.env_signals or self.resource_hints)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "env_signals": list(self.env_signals),
            "resource_hints": list(self.resource_hints),
            "env_image_signal_detected": self.env_detected,
            "gemini_api_key_detected": "GEMINI_API_KEY" in self.env_signals,
            "ocr_backend": self.ocr_backend,
            "svg_raster_backends": list(self.svg_raster_backends),
            "image_tool_policy": self.image_tool_policy,
        }


@dataclass(slots=True)
class ProbeSnapshot:
    case_id: str
    title: str
    input_topology: str
    modality: FigureModality
    target_language: LangTarget
    edit_scope: str
    case_dir: Optional[Path] = None
    original_png: Optional[Path] = None
    source_svg: Optional[Path] = None
    task_md: str = ""
    geometry: CanvasGeometry = field(default_factory=CanvasGeometry)
    glossary: GlossaryBundle = field(default_factory=GlossaryBundle)
    font_rules: Dict[str, Any] = field(default_factory=dict)
    capability_scope: Dict[str, Any] = field(default_factory=dict)
    contract_slots: List[ContractSlotSpec] = field(default_factory=list)
    figure_rel: str = "figure.png"
    labels_rel: str = "labels_check.json"
    svg_rel: Optional[str] = None
    inline_labels: List[Dict[str, Any]] = field(default_factory=list)
    directives: List[Dict[str, Any]] = field(default_factory=list)
    kept_items: List[Dict[str, Any]] = field(default_factory=list)
    ocr_anchors: List[Dict[str, Any]] = field(default_factory=list)
    runtime_probe: RuntimeVisionProbe = field(default_factory=RuntimeVisionProbe)
    preserved_note: str = "All non-target curves, illustrations, color coding, arrows, and original canvas margins are preserved verbatim."
    warnings: List[str] = field(default_factory=list)


def scrub_paths(text: str) -> str:
    if not text:
        return ""
    cleaned = HOST_PATH_PATTERN.sub("[REDACTED_PATH]", text)
    return SECRET_TOKEN_PATTERN.sub("[REDACTED_TOKEN]", cleaned)


def redact_env_secrets(text: str) -> str:
    return scrub_paths(text)


def clamp_box(box: Sequence[float], width: int, height: int) -> List[int]:
    max_w = max(int(width), 16)
    max_h = max(int(height), 16)
    x0 = max(0, min(max_w - 2, int(round(float(box[0])))))
    y0 = max(0, min(max_h - 2, int(round(float(box[1])))))
    x1 = max(x0 + 2, min(max_w, int(round(float(box[2])))))
    y1 = max(y0 + 2, min(max_h, int(round(float(box[3])))))
    return [x0, y0, x1, y1]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def load_json_safe(path: Optional[Path]) -> Tuple[Optional[Any], Optional[str]]:
    if path is None or not path.is_file():
        return None, "missing_file"
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
        if not raw:
            return None, "empty_file"
        return json.loads(raw), None
    except Exception as exc:
        return None, f"json_error:{type(exc).__name__}"


def save_text_utf8(path: Path, content: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = content if content.endswith("\n") else (content + "\n")
    path.write_text(text, encoding="utf-8", newline="\n")
    return len(text.encode("utf-8"))


def save_json_utf8(path: Path, payload: Any, compact: bool = False) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if compact
        else json.dumps(payload, ensure_ascii=False, indent=2)
    ) + "\n"
    path.write_text(rendered, encoding="utf-8", newline="\n")
    return len(rendered.encode("utf-8"))


def is_credible_imggen_env(name: str, value: str) -> bool:
    up = (name or "").strip().upper()
    val = (value or "").strip()
    if not up or not val:
        return False
    if up.startswith(IGNORED_ENV_PREFIXES) or up.endswith(IGNORED_ENV_SUFFIXES):
        return False
    if up in MULTIMODAL_API_KEYS or up.startswith(MULTIMODAL_ENV_PREFIXES):
        return True
    return any(tok in up for tok in IMAGE_ENV_HINTS)


def detect_runtime_vision(extra_dirs: Iterable[Path] = ()) -> RuntimeVisionProbe:
    env_hits = tuple(sorted(k for k, v in os.environ.items() if is_credible_imggen_env(k, v)))
    res_hits: List[str] = []
    for base in (*extra_dirs, Path("/app/environment"), Path("/input")):
        ry = base / "resources.yaml"
        if not ry.is_file():
            continue
        try:
            body = ry.read_text(encoding="utf-8", errors="replace").lower()
        except OSError:
            continue
        if any(k in body for k in ("edit_image", "generate_image", "image_edit", "img2img", "inpaint", "flux", "imagen")):
            res_hits.append(ry.name)

    ocr_name: Optional[str] = None
    for mod_name, label in (("rapidocr_onnxruntime", "rapidocr"), ("pytesseract", "pytesseract")):
        try:
            __import__(mod_name)
            ocr_name = label
            break
        except ImportError:
            continue

    raster_backends: List[str] = []
    for mod_name, label in (("cairosvg", "cairosvg"), ("fitz", "fitz")):
        try:
            __import__(mod_name)
            raster_backends.append(label)
        except ImportError:
            continue
    if any(Path(p).is_file() for p in ("/usr/bin/rsvg-convert", "/usr/local/bin/rsvg-convert")):
        raster_backends.append("rsvg-convert")
    try:
        __import__("PIL")
        raster_backends.append("pillow")
    except ImportError:
        pass

    return RuntimeVisionProbe(
        env_signals=env_hits,
        resource_hints=tuple(dict.fromkeys(res_hits)),
        ocr_backend=ocr_name,
        svg_raster_backends=tuple(raster_backends),
    )
