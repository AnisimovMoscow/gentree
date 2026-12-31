#!/usr/bin/env python3
"""Сводка состояния проекта для старта шага (коротко, вместо чтения больших файлов).

Запуск: python3 tools/state.py
Печатает: research/state.md, открытые вопросы, последнюю запись журнала,
очередь изменений (ожидающие строки) и последнюю ошибку источников.
"""
from pathlib import Path
import json
import re

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "research"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def section(text: str, start: str, stop_prefixes=("## ",)) -> list[str]:
    lines = text.splitlines()
    out = []
    inside = False
    for line in lines:
        if line.startswith(start):
            inside = True
            continue
        if inside:
            if any(line.startswith(p) for p in stop_prefixes):
                break
            out.append(line)
    return out


def trim_blank(lines: list[str]) -> list[str]:
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def print_state():
    print("=" * 60)
    print("СОСТОЯНИЕ (research/state.md)")
    print("=" * 60)
    print(read(RES / "state.md").strip() or "(нет файла state.md)")

    q = read(RES / "questions.md")
    open_q = trim_blank(section(q, "## Открытые", ("## ", "---")))
    print("\n" + "=" * 60)
    print("ОТКРЫТЫЕ ВОПРОСЫ (research/questions.md)")
    print("=" * 60)
    print("\n".join(open_q) if open_q else "(нет)")

    j = read(RES / "journal.md")
    entry = []
    for line in j.splitlines():
        if re.match(r"^## \d{4}-\d{2}-\d{2}", line):
            if entry:
                break
            entry = [line]
        elif entry:
            if line.startswith("## "):
                break
            entry.append(line)
    print("\n" + "=" * 60)
    print("ПОСЛЕДНЯЯ ЗАПИСЬ ЖУРНАЛА (research/journal.md)")
    print("=" * 60)
    print("\n".join(trim_blank(entry)) if entry else "(нет записей)")

    f = read(RES / "changes.md")
    pend = trim_blank(section(f, "## Ждёт внесения"))
    miss = trim_blank(section(f, "## Недостающие персоны"))
    print("\n" + "=" * 60)
    print("ОЧЕРЕДЬ ИЗМЕНЕНИЙ: ЖДЁТ ВНЕСЕНИЯ (полный файл — research/changes.md)")
    print("=" * 60)
    n = 0
    for line in pend:
        if not line.startswith("|") or line.startswith("|---"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 4 or cols[0] != "☐" or cols[1] in ("№", ""):
            continue
        n += 1
        # компактно: № | персона | поле -> внести
        no = cols[1] if len(cols) > 1 else ""
        person = cols[3] if len(cols) > 3 else ""
        field = cols[4] if len(cols) > 4 else ""
        value = cols[6] if len(cols) > 6 else ""
        compact = f"{no} | {person} | {field} -> {value}".replace("**", "")
        if len(compact) > 90:
            compact = compact[:87] + "..."
        print("- " + compact)
    if not n:
        print("(нет ожидающих строк)")

    # недостающие персоны: только ☐ (ещё не заведены)
    print("\nНЕДОСТАЮЩИЕ ПЕРСОНЫ (☐ = завести):")
    m = 0
    for line in miss:
        if not line.startswith("|"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 3 or cols[0] != "☐" or cols[1] in ("Персона", "№"):
            continue
        m += 1
        txt = f"{cols[1]} | {cols[2]}".replace("**", "")
        print("- " + txt[:90])
    if not m:
        print("(нет)")

    err = RES / "data" / "search-errors.log"
    print("\n" + "=" * 60)
    print("ПОСЛЕДНЯЯ ОШИБКА ИСТОЧНИКОВ (research/data/search-errors.log)")
    print("=" * 60)
    if err.exists():
        last = [line for line in err.read_text(encoding="utf-8").splitlines() if line.strip()]
        if last:
            try:
                d = json.loads(last[-1])
                print(f"{d.get('time','')} | {d.get('tool','')} | {d.get('query','')} | {d.get('message','')[:140]}")
                print(f"URL: {d.get('url','')[:160]}")
            except Exception:  # noqa: BLE001
                print(last[-1][:300])
        else:
            print("(пусто)")
    else:
        print("(нет файла)")


if __name__ == "__main__":
    print_state()
