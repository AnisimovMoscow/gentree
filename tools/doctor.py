#!/usr/bin/env python3
"""Проверка проекта GenTree перед стартом — одна команда, ничего не изменяет.

Запуск: python3 tools/doctor.py

Проверяет: версию Python, наличие файлов шаблона, gentree.json, режим (A/B),
личные файлы в git; показывает, что делать дальше.
Код возврата 1 — есть ошибки (окружение, файлы шаблона, личные файлы в git).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_PYTHON = (3, 9)

CORE_DIRS = [
    "docs", "research", "research/cards", "research/findings",
    "research/data", "research/scans", "tools",
]
CORE_FILES = [
    "README.md", "AGENTS.md", "CLAUDE.md", "PROMPT.md",
    "docs/01-goals.md", "docs/02-structure.md", "docs/03-sources.md",
    "docs/agent-guide.md",
    "research/state.md", "research/changes.md", "research/gap-map.md",
    "research/cards/_шаблон.md", "research/findings/_шаблон.md",
    "tools/state.py", "tools/tree_report.py", "tools/check_tree.py", "tools/make_gedcom.py",
]


def fmt_list(items: list[str], limit: int = 4) -> str:
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" … ещё {len(items) - limit}"


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 14:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def read_ged(path: Path) -> dict:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    ids = set(re.findall(r"(?m)^0\s+@([^@\r\n]+)@\s+INDI\b", text))
    families = len(re.findall(r"(?m)^0\s+@[^@\r\n]+@\s+FAM\b", text))
    head = text.lstrip("\ufeff \t\r\n").startswith("0 HEAD")
    return {"size": len(raw), "ids": ids, "families": families, "head": head}


def read_draft(path: Path) -> tuple[dict | None, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        return None, f"не читается: {e}"
    if not isinstance(data, dict) or not isinstance(data.get("people"), list):
        return None, "в JSON нет массива people"
    fam = data.get("families")
    return {"people": len(data["people"]), "families": len(fam) if isinstance(fam, list) else 0}, None


def read_config() -> tuple[dict, str | None]:
    path = ROOT / "gentree.json"
    if not path.exists():
        return {}, "файл не найден"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        return {}, f"не читается: {e}"
    if not isinstance(data, dict):
        return {}, "ожидается JSON-объект"
    return data, None


def git_files() -> tuple[list[str] | None, str | None]:
    if not (ROOT / ".git").exists():
        return None, "не git-репозиторий"
    git = shutil.which("git")
    if not git:
        return None, "git не найден в PATH"
    try:
        res = subprocess.run(
            [git, "-C", str(ROOT), "ls-files", "-z"],
            capture_output=True, timeout=15,
        )
    except Exception as e:  # noqa: BLE001
        return None, f"git ls-files: {e}"
    if res.returncode != 0:
        return None, "git ls-files завершился с ошибкой"
    return [p for p in res.stdout.decode("utf-8", errors="replace").split("\0") if p], None


def is_private_tracked(p: str) -> bool:
    """Файлы, которые должны быть в .gitignore и не должны отслеживаться."""
    if Path(p).name == ".gitkeep":
        return False
    if p in ("tree.ged", "tree-draft.ged", "research/tree-draft.json"):
        return True
    if p.endswith(".ged.bak"):
        return True
    if p.startswith(("research/data/", "research/scans/")):
        return True
    if p.startswith("research/") and p.endswith("-check.md"):
        return True
    return False


def is_archive_tracked(p: str) -> bool:
    return p.startswith("research/archive/") and Path(p).name != ".gitkeep"


def is_personal_tracked(p: str) -> bool:
    """Отслеживаемые файлы, где обычно появляются личные данные."""
    if p.startswith("research/cards/") and Path(p).name != "_шаблон.md":
        return True
    if p.startswith("research/findings/") and Path(p).name != "_шаблон.md":
        return True
    return False


def main() -> int:
    errors: list[str] = []
    warnings: list[str] = []

    print("=" * 60)
    print("DOCTOR — проверка проекта GenTree перед стартом")
    print("=" * 60)
    print(f"Проект: {ROOT}")

    ver = sys.version_info
    py_ok = (ver.major, ver.minor) >= MIN_PYTHON
    print(f"Python: {ver.major}.{ver.minor}.{ver.micro} — {'ok' if py_ok else 'НУЖЕН 3.9+'}")
    if not py_ok:
        errors.append("Python устарел — нужен 3.9+")

    missing = [p for p in CORE_DIRS + CORE_FILES if not (ROOT / p).exists()]
    if missing:
        print(f"Файлы шаблона: не хватает {len(missing)}:")
        for p in missing[:12]:
            print(f"  - {p}")
        if len(missing) > 12:
            print(f"  ... ещё {len(missing) - 12}")
        errors.append("не хватает файлов/каталогов шаблона: " + fmt_list(missing, 6))
    else:
        print("Файлы шаблона: ok (docs/, research/, tools/, AGENTS.md)")

    cfg, cfg_err = read_config()
    proband = str(cfg.get("proband") or "").strip().lstrip("@")
    editor = str(cfg.get("editor") or "").strip()
    print("\nНастройки (gentree.json):")
    if cfg_err:
        print(f"  [!] {cfg_err}")
        warnings.append(f"gentree.json: {cfg_err}")
    print(f"  proband: {proband or 'не задан'}")
    print(f"  editor:  {editor or 'не задан'}")

    tree_path = ROOT / "tree.ged"
    draft_path = ROOT / "research" / "tree-draft.json"
    overview_path = ROOT / "docs" / "05-tree-overview.md"
    ged = read_ged(tree_path) if tree_path.exists() else None
    draft = None
    draft_err = None
    if draft_path.exists():
        draft, draft_err = read_draft(draft_path)

    print()
    if tree_path.exists():
        print("Режим: A — дерево уже есть")
        if ged:
            print(f"  tree.ged: {ged['size'] / 1024:.1f} КБ, {len(ged['ids'])} чел., "
                  f"{ged['families']} {plural(ged['families'], 'семья', 'семьи', 'семей')}")
            if not ged["head"] or not ged["ids"]:
                warnings.append("tree.ged не похож на GEDCOM или пуст — проверьте экспорт")
        print(f"  черновик research/tree-draft.json: {'есть' if draft_path.exists() else 'нет'}")
        proband_ok = bool(proband and ged and proband in ged["ids"])
        if not proband:
            warnings.append("пробанд не задан в gentree.json")
        elif ged and ged["ids"] and proband not in ged["ids"]:
            warnings.append(f"пробанд {proband} не найден в tree.ged — проверьте gentree.json")
        built = bool(
            overview_path.exists()
            and "Обзор ещё не построен" not in overview_path.read_text(encoding="utf-8", errors="replace")
        )
        print(f"  обзор docs/05-tree-overview.md: {'построен' if built else 'ещё не построен'}")
        print("\nСледующий шаг:")
        print("  1. python3 tools/tree_report.py")
        print("  2. python3 tools/check_tree.py")
        if not proband_ok:
            print("  3. Укажите пробанда в gentree.json "
                  "(найти: python3 tools/tree_report.py --find Фамилия)")
        if not built:
            warnings.append("обзор ещё не построен — запустите python3 tools/tree_report.py")
    elif draft_path.exists():
        print("Режим: B — интервью с нуля (черновик есть)")
        if draft:
            print(f"  research/tree-draft.json: {draft['people']} чел., "
                  f"{draft['families']} {plural(draft['families'], 'семья', 'семьи', 'семей')}")
            if draft["people"] == 0:
                warnings.append("в research/tree-draft.json пока 0 персон")
        else:
            print(f"  research/tree-draft.json: [!] {draft_err}")
            warnings.append(f"research/tree-draft.json: {draft_err}")
        print("\nСледующий шаг:")
        print("  1. Продолжите интервью в агенте (скажите «продолжи» или «начни»).")
        print("  2. Собрать и проверить дерево:")
        print("     python3 tools/make_gedcom.py")
        print("     python3 tools/check_tree.py --ged tree-draft.ged")
    else:
        print("Режим: B — интервью с нуля (черновика пока нет)")
        print("\nСледующий шаг:")
        print("  1. Откройте проект в агенте и напишите «начни» (или вставьте текст из PROMPT.md).")
        print("  2. Агент начнёт интервью и создаст research/tree-draft.json.")

    print("\nПроверка git:")
    files, git_err = git_files()
    if files is None:
        print(f"  (пропущено: {git_err})")
    else:
        if not (ROOT / ".gitignore").exists():
            print("  [!] нет файла .gitignore — личные файлы могут попасть в git")
            warnings.append("нет файла .gitignore")
        forbidden = [p for p in files if is_private_tracked(p)]
        archive = [p for p in files if is_archive_tracked(p)]
        personal = [p for p in files if is_personal_tracked(p)]
        if overview_path.exists() and "docs/05-tree-overview.md" in files:
            if "Обзор ещё не построен" not in overview_path.read_text(encoding="utf-8", errors="replace"):
                personal.append("docs/05-tree-overview.md")
        if forbidden:
            print(f"  [x] в git отслеживаются личные файлы ({len(forbidden)}): {fmt_list(forbidden)}")
            print("      уберите из индекса: git rm --cached <файл>; подробнее — README «Приватность и публикация»")
            errors.append("в git отслеживаются личные файлы: " + fmt_list(forbidden, 6))
        else:
            print("  [ok] личные файлы (tree.ged, tree-draft.json, data/, scans/, *-check.md) не отслеживаются")
        if archive:
            print(f"  [!] отслеживаются файлы research/archive/ ({len(archive)}): {fmt_list(archive)} — "
                  "проверьте на личные данные")
            warnings.append("в git есть файлы research/archive/* — проверьте, нет ли личных данных")
        if personal:
            print(f"  [!] в git есть файлы с возможными личными данными ({len(personal)}): "
                  f"{fmt_list(personal)} — публикуйте только после проверки")
            warnings.append("в git есть файлы с возможными личными данными — проверьте перед публикацией")

    print("\n" + "=" * 60)
    if errors:
        print(f"ИТОГ: ошибок {len(errors)}, предупреждений {len(warnings)}")
        for e in errors:
            print(f"  [x] {e}")
    elif warnings:
        print(f"ИТОГ: ошибок нет, предупреждений {len(warnings)}")
    else:
        print("ИТОГ: всё в порядке — ошибок и предупреждений нет")
    for w in warnings:
        print(f"  [!] {w}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
