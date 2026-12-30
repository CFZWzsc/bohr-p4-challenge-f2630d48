"""Clean-room bilingual scientific figure typography, layout, and contract audit studio."""
from __future__ import annotations

from .schema_models import (
    CaseContext,
    ContractShape,
    ContractSlot,
    DeliveryStatus,
    EditVerb,
    GlossaryPack,
    LanguageMode,
    RectBox,
    RevisionRecord,
    RgbColor,
    RuntimeCapabilityReport,
    TermEntry,
    WorkflowChannel,
)
from .auto_planner import (
    DeterministicTypographyPlanner,
    InputTopologyResolver,
    OverlayMergeCoordinator,
    OverlayOutcome,
    PlannedBundle,
    merge_items_preserving_turn1,
)
from .intake_scanner import CaseIntakeEngine
from .typeface_metrics import (
    AabbRepulsionSolver,
    FontRegistry,
    JournalHierarchyChecker,
    ScientificLineBreaker,
)
from .figure_pipeline import (
    CompanionArtifactBuilder,
    NativeImageInspector,
    RasterTypesetEngine,
    RegionCompositeLocker,
)
from .svg_vector_engine import VectorSvgTypesetter
from .audit_deliverables import DeliverableFinalizer

__all__ = [
    "AabbRepulsionSolver",
    "CaseContext",
    "CaseIntakeEngine",
    "CompanionArtifactBuilder",
    "ContractShape",
    "ContractSlot",
    "DeliverableFinalizer",
    "DeliveryStatus",
    "DeterministicTypographyPlanner",
    "EditVerb",
    "FontRegistry",
    "GlossaryPack",
    "InputTopologyResolver",
    "JournalHierarchyChecker",
    "LanguageMode",
    "NativeImageInspector",
    "OverlayMergeCoordinator",
    "OverlayOutcome",
    "PlannedBundle",
    "RasterTypesetEngine",
    "RectBox",
    "RegionCompositeLocker",
    "RevisionRecord",
    "RgbColor",
    "RuntimeCapabilityReport",
    "ScientificLineBreaker",
    "TermEntry",
    "VectorSvgTypesetter",
    "WorkflowChannel",
    "merge_items_preserving_turn1",
]
