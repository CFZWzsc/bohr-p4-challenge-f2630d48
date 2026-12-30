#!/usr/bin/env python3
"""On-demand synthetic raster fixture builder for perovskite tandem figure testing (no committed PNGs)."""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

try:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore
except ImportError as exc:  # pragma: no cover
    raise SystemExit(f"Pillow is required to render the synthetic raster fixture: {exc}") from exc


@dataclass(frozen=True)
class CardSpec:
    box: Tuple[int, int, int, int]
    fill: Tuple[int, int, int]
    outline: Tuple[int, int, int]
    text_pos: Tuple[int, int]
    label: str
    ink: Tuple[int, int, int]


def _pick_ttf(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = (
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf")
        if bold
        else ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf")
    )
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size)
            except OSError:
                continue
    return ImageFont.load_default()


def generate_fixture(target_dir: Path) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    canvas = Image.new("RGB", (1480, 660), (255, 255, 255))
    painter = ImageDraw.Draw(canvas)
    f_hdr = _pick_ttf(21, bold=True)
    f_card = _pick_ttf(18, bold=True)
    f_sub = _pick_ttf(16, bold=False)

    # Dark navy banner testing WCAG auto white-ink preservation
    painter.rectangle([48, 24, 1432, 112], fill=(24, 62, 98), outline=(14, 38, 62), width=3)
    painter.text((76, 54), "Monolithic Perovskite-Silicon Tandem Photophysics and Defect Passivation Workflow", fill=(255, 255, 255), font=f_hdr)

    cards = (
        CardSpec((64, 168, 456, 336), (235, 245, 252), (31, 78, 121), (104, 238), "FAPbI3 Defect Passivation", (20, 28, 40)),
        CardSpec((544, 168, 996, 336), (232, 248, 242), (17, 120, 100), (576, 238), "dG=-14.8, 85C, 1640 cm-1, p=0.05", (20, 28, 40)),
        CardSpec((1084, 168, 1420, 336), (254, 248, 224), (154, 125, 10), (1132, 206), "EQE Spectral Match", (20, 28, 40)),
    )
    for spec in cards:
        painter.rectangle(spec.box, fill=spec.fill, outline=spec.outline, width=3)
        painter.text(spec.text_pos, spec.label, fill=spec.ink, font=f_card)

    # Red redundant threshold inside right card
    painter.text((1128, 282), "Draft cutoff < 18%", fill=(170, 28, 28), font=f_sub)

    # Arrows connecting cards
    for x_a, x_b in ((456, 534), (996, 1074)):
        painter.line([(x_a, 252), (x_b, 252)], fill=(31, 78, 121), width=4)
        painter.polygon([(x_b + 10, 252), (x_b - 6, 243), (x_b - 6, 261)], fill=(31, 78, 121))

    # Protected bottom EQE spectrum curve panel
    painter.rectangle([64, 404, 1420, 610], fill=(248, 250, 253), outline=(120, 136, 152), width=2)
    curve = [(120 + i * 56, 572 - int(112 * (1.0 - ((i - 11) / 12.0) ** 2))) for i in range(23)]
    painter.line(curve, fill=(0, 114, 178), width=4)
    painter.text((100, 424), "Protected EQE Spectrum (Do Not Alter)", fill=(44, 58, 72), font=f_sub)

    canvas.save(target_dir / "original.png", format="PNG", dpi=(150, 150))

    (target_dir / "font_rules.json").write_text(
        json.dumps({"target_language": "en", "latin_font": "DejaVu Sans, Arial", "cjk_font": "Noto Sans CJK SC", "min_size": 10, "line_spacing": 1.25}, indent=2) + "\n",
        encoding="utf-8",
    )
    (target_dir / "capability_scope.json").write_text(
        json.dumps({"allowed_operations": ["symbol_fix", "title_wrap", "threshold_delete"], "forbidden_operations": ["translate_to_chinese"]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (target_dir / "task.md").write_text(
        "# 叠层太阳电池图稿英文局部修订（严格保持全图英文）\n\n"
        "请基于 `/input/original.png` 完成以下修订，严禁翻译为中文，底部 EQE 光谱区保持不变：\n"
        "1. 顶部深蓝横幅 `[56, 30, 1424, 106]` 过长，改为清晰两行白字排版：`Monolithic Perovskite-Silicon Tandem Photophysics\\nand Defect Passivation Workflow`。\n"
        "2. 左侧卡片 `[84, 218, 436, 286]` 将 `FAPbI3 Defect Passivation` 规范为真实下标 `FAPbI₃ Defect Passivation`。\n"
        "3. 中间卡片 `[560, 218, 980, 286]` 将 `dG=-14.8, 85C, 1640 cm-1, p=0.05` 规范为 `ΔG = -14.8, 85 °C, 1640 cm⁻¹, p = 0.05`。\n"
        "4. 右侧卡片下方 `[1108, 268, 1396, 322]` 冗余红字 `Draft cutoff < 18%` 彻底擦除并补全米黄色背景。\n",
        encoding="utf-8",
    )
    case_path = target_dir / "case.json"
    case_path.write_text(
        json.dumps({
            "case_id": "demo-perovskite-raster-en-02",
            "title": "钙钛矿叠层图稿深底白字与公式符号局部修订（保持英文）",
            "task_file": "/input/task.md",
            "input_files": [
                {"path": "/input/original.png"},
                {"path": "/input/font_rules.json"},
                {"path": "/input/capability_scope.json"},
                {"path": "/input/task.md"},
            ],
            "output_contract": {
                "figure": {"type": "path", "required": True, "value": "figure.png"},
                "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
            },
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return case_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Build synthetic raster test fixture")
    ap.add_argument("out_dir", type=Path)
    print(str(generate_fixture(ap.parse_args().out_dir)))
