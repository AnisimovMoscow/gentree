#!/usr/bin/env python3
"""Контроль лимитов размеров файлов проекта (AGENTS.md, docs/02-structure.md).

Запуск: python3 tools/lint_sizes.py [--all]
Печатает превышения (--all — все файлы); код возврата 1, если есть превышения.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent

FILE_LIMITS = [
    ("AGENTS.md", 10_240),
    ("research/gap-map.md", 25_600),
    ("research/gap-matrix.md", 8_192),
]
GLOB_LIMITS = [
    ("research/cards/*.md", 6_144, {"_шаблон.md"}),
    ("research/findings/*.md", 4_096, {"_шаблон.md"}),
]


def kb(n: int) -> float:
    return n / 1024.0


def main() -> int:
    show_all = "--all" in sys.argv
    targets: list[tuple[str, int, int]] = []
    for name, limit in FILE_LIMITS:
        p = ROOT / name
        if p.exists():
            targets.append((name, p.stat().st_size, limit))
    for pattern, limit, skip in GLOB_LIMITS:
        for p in sorted(ROOT.glob(pattern)):
            if p.name in skip:
                continue
            targets.append((str(p.relative_to(ROOT)), p.stat().st_size, limit))

    over = []
    for name, size, limit in targets:
        bad = size > limit
        if bad:
            over.append((name, size, limit))
        if bad or show_all:
            extra = f", +{kb(size - limit):.1f} КБ" if bad else ""
            flag = "ПРЕВЫШЕНИЕ" if bad else "ok"
            print(f"{flag:10} {name}: {kb(size):.1f} КБ (лимит {kb(limit):.1f} КБ{extra})")
    print(f"Проверено файлов: {len(targets)}; превышений: {len(over)}")
    return 1 if over else 0


if __name__ == "__main__":
    raise SystemExit(main())
