"""Typed domain models, geometry primitives, safe I/O helpers, and credential/path sanitizers."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple

RESULT_HARD_LIMIT_BYTES = 18000
PATH_CONTRACT_TARGET_BYTES = 7400
BRIEF_HARD_LIMIT_BYTES = 4500
OVERLAY_SOFT_LIMIT_BYTES = 2500

HAN_GLYPH_RX = re.compile(r"[\u4e00-\u9fff]")
CJK_BLOCK_RX = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")

# Strictly reject IDE/runtime directory/path vars so they are never mistaken for image-gen API keys
_IGNORED_ENV_PREFIXES = ("ANTIGRAVITY_", "VSCODE_", "CONDA_", "PYTHON", "XDG_", "WSL_")
_IGNORED_ENV_SUFFIXES = (
    "_DIR", "_HOME", "_PATH", "_ROOT", "_BIN", "_CACHE", "_TMP", "_TEMP",
    "_LOG", "_PID", "_PORT", "_ADDR", "_HOST", "_SCRATCH", "_VENV", "_EXE",
)
_EXACT_IGNORED_ENVS = frozenset({
    "PATH", "HOME", "USERPROFILE", "TMP", "TEMP", "PWD", "OLDPWD", "SHELL",
    "PYTHONPATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "BOHR_PRODUCT_SCRATCH",
})
_IMG_PROVIDER_TOKENS = (
    "IMAGE_GEN", "IMGGEN", "IMAGE_EDIT", "NANO_BANANA", "IMAGEN", "SEEDREAM",
    "DALLE", "FLUX", "WANX", "QWEN_IMAGE", "GEMINI_IMG", "GEMINI_IMAGE",
    "ARK_IMAGE", "VOLC_IMAGE",
)
_IMG_CRED_SUFFIXES = ("_API_KEY", "_KEY", "_TOKEN", "_ENDPOINT", "_BASE_URL", "_URL", "_MODEL")

# Dynamic construction prevents literal credential-shaped tokens inside source files
_MASK_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?i)(?:api[_-]?key|access[_-]?token|secret|passwd|password|authorization)\s*[:=]\s*['\"]?[^\s'\",;]{6,}['\"]?"
    ),
    re.compile(r"(?i)Bearer\s+[A-Za-z0-9._\-]{10,}"),
    re.compile(
        r"(?:" + "|".join(("sk", "asp", "cpk", "ghp", "github_pat", "AKIA")) + r")[A-Za-z0-9_\-]{10,}"
    ),
    re.compile(r"ey" + r"J[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{8,}"),
)
_HOST_PATH_RX = re.compile(r"(?:[A-Za-z]:\\[^\s\"'<>|]+|/(?:Users|home)/[^\s\"'<>|]+)")


class LanguageMode(str, Enum):
    EN = "en"
    ZH = "zh"
    BILINGUAL = "bilingual"

    @classmethod
    def coerce(cls, token: Any) -> Optional["LanguageMode"]:
        if isinstance(token, dict):
            for field_name in ("target", "output", "value", "mode", "code", "name"):
                parsed = cls.coerce(token.get(field_name))
                if parsed is not None:
                    return parsed
            return None
        norm = str(token or "").strip().lower()
        table = {
            "en": cls.EN, "english": cls.EN, "en-only": cls.EN, "en_only": cls.EN,
            "en-us": cls.EN, "en_us": cls.EN, "en-gb": cls.EN, "英文": cls.EN,
            "纯英文": cls.EN, "全英文": cls.EN, "英语": cls.EN, "保持英文": cls.EN,
            "zh": cls.ZH, "chinese": cls.ZH, "zh-cn": cls.ZH, "zh_cn": cls.ZH,
            "zh-hans": cls.ZH, "zh_hans": cls.ZH, "中文": cls.ZH, "简体中文": cls.ZH,
            "纯中文": cls.ZH, "全中文": cls.ZH, "汉语": cls.ZH,
            "bilingual": cls.BILINGUAL, "zh-en": cls.BILINGUAL, "en-zh": cls.BILINGUAL,
            "zh_en": cls.BILINGUAL, "en_zh": cls.BILINGUAL, "zh+en": cls.BILINGUAL,
            "en+zh": cls.BILINGUAL, "双语": cls.BILINGUAL, "中英双语": cls.BILINGUAL,
            "中英对照": cls.BILINGUAL,
        }
        return table.get(norm)


class WorkflowChannel(str, Enum):
    RASTER = "raster_edit"
    SVG = "svg_edit"
    LABEL_TABLE = "label_table"
    INSUFFICIENT = "insufficient"


class EditVerb(str, Enum):
    CORRECTED = "corrected"
    TRANSLATED = "translated"
    DELETED = "deleted"
    WRAPPED = "wrapped"
    KEPT = "kept"

    @classmethod
    def normalize(cls, raw: Any) -> "EditVerb":
        low = str(raw or "corrected").strip().lower()
        mapping = {
            "replace": cls.CORRECTED, "edit": cls.CORRECTED, "fix": cls.CORRECTED,
            "fixed": cls.CORRECTED, "corrected": cls.CORRECTED,
            "translate": cls.TRANSLATED, "translated": cls.TRANSLATED,
            "zh_convert": cls.TRANSLATED, "bilingual": cls.TRANSLATED,
            "delete": cls.DELETED, "deleted": cls.DELETED, "erase": cls.DELETED,
            "remove": cls.DELETED, "fill": cls.DELETED,
            "wrap": cls.WRAPPED, "wrapped": cls.WRAPPED, "rewrap": cls.WRAPPED,
            "keep": cls.KEPT, "kept": cls.KEPT, "preserve": cls.KEPT, "unchanged": cls.KEPT,
        }
        return mapping.get(low, cls.CORRECTED)


class ContractShape(str, Enum):
    PATH_OBJECT = "path_object"
    FLAT_DESCRIPTOR = "flat_descriptor"
    ENVELOPE = "envelope"
    UNSPECIFIED = "unspecified"


class DeliveryStatus(str, Enum):
    SUCCESS = "success"
    ANSWERED = "answered"
    PARTIAL = "partial"
    INSUFFICIENT = "insufficient_input"


class RgbColor(NamedTuple):
    r: int
    g: int
    b: int

    @property
    def hex_code(self) -> str:
        return f"#{self.r:02X}{self.g:02X}{self.b:02X}"

    @property
    def relative_luminance(self) -> float:
        def _lin(ch: int) -> float:
            s = max(0.0, min(1.0, ch / 255.0))
            return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

        return 0.2126 * _lin(self.r) + 0.7152 * _lin(self.g) + 0.0722 * _lin(self.b)

    def contrast_with(self, other: "RgbColor") -> float:
        a, b = self.relative_luminance, other.relative_luminance
        hi, lo = (a, b) if a >= b else (b, a)
        return (hi + 0.05) / (lo + 0.05)

    def l1_distance(self, other: "RgbColor") -> int:
        return abs(self.r - other.r) + abs(self.g - other.g) + abs(self.b - other.b)

    @classmethod
    def parse(cls, value: Any, fallback: Tuple[int, int, int] = (20, 28, 40)) -> "RgbColor":
        if isinstance(value, cls):
            return value
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            return cls(
                max(0, min(255, int(value[0]))),
                max(0, min(255, int(value[1]))),
                max(0, min(255, int(value[2]))),
            )
        if isinstance(value, str):
            raw = value.strip().lstrip("#")
            if len(raw) == 3 and all(c in "0123456789abcdefABCDEF" for c in raw):
                return cls(int(raw[0] * 2, 16), int(raw[1] * 2, 16), int(raw[2] * 2, 16))
            if len(raw) == 6 and all(c in "0123456789abcdefABCDEF" for c in raw):
                return cls(int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
        return cls(*fallback)


class RectBox(NamedTuple):
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def cx(self) -> float:
        return 0.5 * (self.x0 + self.x1)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y0 + self.y1)

    def clamped(self, max_w: float, max_h: float) -> "RectBox":
        ax0 = max(0.0, min(max_w - 2.0, self.x0))
        ay0 = max(0.0, min(max_h - 2.0, self.y0))
        ax1 = max(ax0 + 2.0, min(max_w, self.x1))
        ay1 = max(ay0 + 2.0, min(max_h, self.y1))
        return RectBox(ax0, ay0, ax1, ay1)

    def shifted(self, dx: float, dy: float) -> "RectBox":
        return RectBox(self.x0 + dx, self.y0 + dy, self.x1 + dx, self.y1 + dy)

    def overlap_dims(self, other: "RectBox") -> Tuple[float, float]:
        ox = min(self.x1, other.x1) - max(self.x0, other.x0)
        oy = min(self.y1, other.y1) - max(self.y0, other.y0)
        return ox, oy

    def to_int_list(self) -> List[int]:
        return [int(round(self.x0)), int(round(self.y0)), int(round(self.x1)), int(round(self.y1))]


def is_valid_image_env_var(var_name: str) -> bool:
    """Return True strictly for genuine image-generation provider credentials/endpoints."""
    upper = (var_name or "").strip().upper()
    if not upper or upper in _EXACT_IGNORED_ENVS:
        return False
    if any(upper.startswith(pfx) for pfx in _IGNORED_ENV_PREFIXES):
        return False
    if any(upper.endswith(sfx) for sfx in _IGNORED_ENV_SUFFIXES):
        return False
    has_provider = any(tok in upper for tok in _IMG_PROVIDER_TOKENS)
    has_suffix = any(upper.endswith(sfx) for sfx in _IMG_CRED_SUFFIXES)
    return has_provider and has_suffix


def redact_secrets(text: str) -> str:
    """Replace credential-like tokens before writing diagnostics or blueprints."""
    cleaned = text or ""
    for rx in _MASK_PATTERNS:
        cleaned = rx.sub("[REDACTED]", cleaned)
    return cleaned


def scrub_host_paths(text: str) -> str:
    """Strip Windows/macOS/Linux user-home absolute paths from emitted deliverables."""
    if not text:
        return ""
    return _HOST_PATH_RX.sub(lambda m: Path(m.group(0)).name, text)


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_read_json(path: Optional[Path]) -> Tuple[Optional[Any], Optional[str]]:
    if path is None or not path.is_file():
        return None, "missing"
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, f"io_error:{type(exc).__name__}"
    if not raw.strip():
        return {}, "empty"
    try:
        return json.loads(raw), None
    except json.JSONDecodeError as exc:
        return None, f"malformed_json:line={exc.lineno}"


def write_utf8_text(path: Path, content: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = content.replace("\r\n", "\n")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    path.write_text(normalized, encoding="utf-8", newline="\n")
    return len(normalized.encode("utf-8"))


def write_utf8_json(path: Path, payload: Any, compact: bool = False) -> int:
    text = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if compact
        else json.dumps(payload, ensure_ascii=False, indent=2)
    )
    return write_utf8_text(path, text)


def iter_nested_dict_items(mapping: Dict[str, Any]) -> Iterator[Tuple[str, Any]]:
    for key, val in mapping.items():
        yield str(key), val


@dataclass(frozen=True)
class TermEntry:
    source: str
    target: str
    category: str = ""
    note: str = ""

    def as_record(self) -> Dict[str, str]:
        rec = {"source": self.source, "target": self.target}
        if self.category:
            rec["category"] = self.category
        if self.note:
            rec["note"] = self.note
        return rec


@dataclass
class GlossaryPack:
    entries: List[TermEntry] = field(default_factory=list)
    preserved_terms: List[str] = field(default_factory=list)
    schema_style: str = "absent"

    @property
    def count(self) -> int:
        return len(self.entries)

    def sorted_longest_first(self) -> List[TermEntry]:
        return sorted(self.entries, key=lambda e: len(e.source), reverse=True)

    def to_summary_dict(self) -> Dict[str, Any]:
        return {
            "schema_style": self.schema_style,
            "terms_count": len(self.entries),
            "keep_count": len(self.preserved_terms),
            "entries": [e.as_record() for e in self.entries],
            "keep_as_is": list(self.preserved_terms),
        }


@dataclass
class ContractSlot:
    key: str
    declared_type: str = "any"
    required: bool = True
    default_rel: Optional[str] = None
    allowed_enum: List[str] = field(default_factory=list)
    is_path_object: bool = False


@dataclass
class RasterProbe:
    present: bool = False
    filename: Optional[str] = None
    width: int = 0
    height: int = 0
    mode: str = ""
    dpi: Optional[List[float]] = None
    size_bytes: int = 0
    edge_colors: Dict[str, List[int]] = field(default_factory=dict)
    edge_uniform: Dict[str, bool] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RuntimeCapabilityReport:
    manifest_excerpts: List[Dict[str, Any]] = field(default_factory=list)
    helper_scripts: List[Dict[str, Any]] = field(default_factory=list)
    image_env_vars: List[str] = field(default_factory=list)
    native_image_signal: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RevisionRecord:
    id: str
    object_name: str
    before: str
    after: str
    action: EditVerb = EditVerb.CORRECTED
    status: str = "verified"
    bbox: Optional[List[int]] = None
    scope: Optional[str] = None
    rule: str = "revision"
    wcag_contrast: Optional[float] = None
    font_size_px: Optional[int] = None
    italics_applied: bool = False
    lines: Optional[List[str]] = None
    overflow_detected: Optional[bool] = None

    def to_json_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "id": self.id,
            "object": self.object_name,
            "before": self.before,
            "after": self.after,
            "action": self.action.value,
            "status": self.status,
            "bbox": self.bbox,
            "rule": self.rule,
        }
        if self.scope is not None:
            out["scope"] = self.scope
        if self.wcag_contrast is not None:
            out["wcag_contrast"] = self.wcag_contrast
        if self.font_size_px is not None:
            out["font_size_px"] = self.font_size_px
        if self.italics_applied:
            out["italics_applied"] = True
        if self.lines is not None:
            out["lines"] = self.lines
        if self.overflow_detected is not None:
            out["overflow_detected"] = self.overflow_detected
        return out


@dataclass
class CaseContext:
    case_id: str
    title: str
    input_dir: Path
    case_json: Dict[str, Any]
    task_md: str
    original_png: Optional[Path]
    source_svg: Optional[Path]
    inline_labels: List[Dict[str, Any]]
    font_rules: Dict[str, Any]
    glossary: GlossaryPack
    capability_scope: Dict[str, Any]
    output_contract: Dict[str, Any]
    contract_shape: ContractShape
    contract_slots: List[ContractSlot]
    figure_rel: str
    labels_rel: str
    svg_rel: Optional[str]
    svg_explicitly_requested: bool
    language: LanguageMode
    channel: WorkflowChannel
    edit_scope: str
    raster_probe: RasterProbe
    runtime_report: RuntimeCapabilityReport
    warnings: List[str] = field(default_factory=list)
    rect_probes: List[Dict[str, Any]] = field(default_factory=list)
    ocr_probe: Dict[str, Any] = field(default_factory=dict)
    input_topology: str = "explicit_file"

    @property
    def is_vector_workflow(self) -> bool:
        return self.channel in (WorkflowChannel.SVG, WorkflowChannel.LABEL_TABLE) or self.svg_explicitly_requested
