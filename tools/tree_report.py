#!/usr/bin/env python3
"""Обзор дерева из GEDCOM -> docs/05-tree-overview.md

Запуск из корня проекта:
    python3 tools/tree_report.py                  # tree.ged -> docs/05-tree-overview.md
    python3 tools/tree_report.py --stdout         # вывести отчёт в консоль, файл не писать
    python3 tools/tree_report.py --ged examples/demo.ged
    python3 tools/tree_report.py --person I1 --stdout   # другой пробанд
    python3 tools/tree_report.py --all            # плюс полный список персон
    python3 tools/tree_report.py --who I1         # краткая карточка персоны
    python3 tools/tree_report.py --find Иванов    # поиск персон по имени/фамилии/ID

Пробанд берётся из --person, затем из gentree.json ("proband"); если не задан —
определяется автоматически. Скрипт ничего не меняет в GEDCOM.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GED_PATH = ROOT / "tree.ged"
CONFIG_PATH = ROOT / "gentree.json"
OUT_PATH = ROOT / "docs" / "05-tree-overview.md"

MONTHS = {
    "JAN": "01", "FEB": "02", "MAR": "03", "APR": "04", "MAY": "05", "JUN": "06",
    "JUL": "07", "AUG": "08", "SEP": "09", "OCT": "10", "NOV": "11", "DEC": "12",
}
# GEDCOM-месяцы -> русские короткие (для «фев. 1986»)
MONTHS_RU = {
    "JAN": "янв.", "FEB": "фев.", "MAR": "мар.", "APR": "апр.", "MAY": "май",
    "JUN": "июн.", "JUL": "июл.", "AUG": "авг.", "SEP": "сен.", "OCT": "окт.",
    "NOV": "ноя.", "DEC": "дек.",
}


# --------------------------------------------------------------------------
# GEDCOM
# --------------------------------------------------------------------------
class Node:
    __slots__ = ("level", "xref", "tag", "value", "children")

    def __init__(self, level, xref, tag, value):
        self.level = level
        self.xref = xref
        self.tag = tag
        self.value = value or ""
        self.children: list["Node"] = []

    def child(self, tag):
        for c in self.children:
            if c.tag == tag:
                return c
        return None

    def kids(self, tag):
        return [c for c in self.children if c.tag == tag]

    def value_of(self, tag):
        c = self.child(tag)
        return c.value.strip() if c else ""


def parse_gedcom(path: Path):
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    roots: list[Node] = []
    stack: list[Node] = []
    # GEDCOM: LEVEL [XREF] TAG [VALUE]
    pattern = re.compile(r"^(\d+)\s+(?:(@[^@]+@)\s+)?([A-Za-z0-9_]+)(?:\s(.*))?$")
    for raw in lines:
        if not raw.strip():
            continue
        m = pattern.match(raw)
        if not m:
            # продолжение значения (например, перенос строки в NOTE)
            if stack and raw.strip():
                stack[-1].value += "\n" + raw.strip()
            continue
        level = int(m.group(1))
        xref = m.group(2)
        tag = m.group(3)
        value = (m.group(4) or "").strip()
        node = Node(level, xref, tag, value)
        while stack and stack[-1].level >= level:
            stack.pop()
        if stack:
            stack[-1].children.append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots


def norm_id(xref: str) -> str:
    return xref.strip().strip("@") if xref else ""


def load_config(path: Path = CONFIG_PATH) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as e:  # noqa: BLE001
        print(f"Внимание: не удалось прочитать {path}: {e}", file=sys.stderr)
        return {}


# --------------------------------------------------------------------------
# Модель
# --------------------------------------------------------------------------
class Person:
    def __init__(self, node: Node):
        self.node = node
        self.id = norm_id(node.xref)
        name = node.value_of("NAME")
        # «Имя Отчество /Фамилия (Девичья)/»
        m = re.match(r"^(.*?)\s*/(.*)/\s*$", name) if name else None
        full = (m.group(1).strip() if m else name).strip()
        surname_raw = (m.group(2).strip() if m else "")
        surname = surname_raw.split("(")[0].strip()
        alt = ""
        am = re.search(r"\(([^)]*)\)", surname_raw)
        if am:
            alt = am.group(1).strip()
        self.given = full or "?"
        self.surname = node.value_of("SURN") or surname
        self.marnm = node.value_of("_MARNM") or (alt if surname and alt and alt != surname else "")
        # В GEDCOM из внешнего редактора NAME = «Имя Отчество /Фамилия (Девичья)/»,
        # поэтому SURN/_MARNM точнее. Если SURN нет — берём из строки NAME.
        name_node = node.child("NAME")
        sn = name_node.child("SURN") if name_node else None
        mn = name_node.child("_MARNM") if name_node else None
        if sn and sn.value.strip():
            self.surname = sn.value.strip()
        if mn and mn.value.strip():
            self.marnm = mn.value.strip()
        if alt and not self.marnm:
            self.marnm = alt
        self.sex = node.value_of("SEX")
        self.birth = date_of(node, "BIRT")
        self.death = date_of(node, "DEAT")
        self.birth_place = place_of(node, "BIRT")
        self.death_place = place_of(node, "DEAT")
        self.burial = place_of(node, "BURI")
        self.note = node.value_of("NOTE")
        self.famc = [norm_id(f.value) for f in node.kids("FAMC")]
        self.fams = [norm_id(f.value) for f in node.kids("FAMS")]
        self._uid = node.value_of("_UID")

    @property
    def display_surname(self) -> str:
        if self.marnm and self.surname and self.marnm != self.surname:
            return f"{self.marnm} ({self.surname})"
        return self.surname or self.marnm

    @property
    def label(self) -> str:
        sn = self.display_surname
        return f"{self.given} {sn}".strip()

    def __repr__(self):
        return f"<{self.id} {self.label}>"


def date_of(node: Node, event_tag):
    ev = node.child(event_tag)
    if not ev:
        return ""
    raw = ev.value_of("DATE")
    return fmt_date(raw) if raw else ""


def place_of(node: Node, event_tag):
    ev = node.child(event_tag)
    if not ev:
        return ""
    raw = ev.value_of("PLAC")
    return short_place(raw) if raw else ""


def fmt_date(raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    prefix = ""
    m = re.match(r"^(ABT|EST|CAL|BEF|AFT)\s+(.*)$", s)
    if m:
        prefix = {
            "ABT": "ок. ", "EST": "ок. ", "CAL": "ок. ",
            "BEF": "до ", "AFT": "после ",
        }[m.group(1)]
        s = m.group(2)
    parts = s.split()
    if len(parts) == 3 and parts[1].upper() in MONTHS:
        try:
            d = int(parts[0])
            return f"{prefix}{d:02d}.{MONTHS[parts[1].upper()]}.{parts[2]}"
        except ValueError:
            pass
    if len(parts) == 2 and parts[0].upper() in MONTHS:
        return f"{prefix}{MONTHS_RU[parts[0].upper()]} {parts[1]}"
    return prefix + s


def short_place(raw: str) -> str:
    """Сокращает длинные административные места из GEDCOM для таблиц."""
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    keep = []
    skip_re = re.compile(
        r"^(городское поселение|сельское поселение|муниципальный район|муниципальный округ|"
        r"город федерального значения|городской округ|сельсовет|поссовет)\b",
        re.I,
    )
    for p in parts:
        low = p.lower()
        if skip_re.match(low):
            continue
        p = re.sub(r"\bмуниципальный район\b", "р-н", p, flags=re.I)
        keep.append(p)
    return ", ".join(keep) if keep else raw


# --------------------------------------------------------------------------
# Разбор
# --------------------------------------------------------------------------
class Tree:
    def __init__(self, roots):
        self.people: dict[str, Person] = {}
        self.families: dict[str, dict] = {}
        for r in roots:
            if r.tag == "INDI" and r.xref:
                p = Person(r)
                self.people[p.id] = p
            elif r.tag == "FAM" and r.xref:
                f = {
                    "id": norm_id(r.xref),
                    "husb": norm_id(r.value_of("HUSB")) or None,
                    "wife": norm_id(r.value_of("WIFE")) or None,
                    "chil": [norm_id(c.value) for c in r.kids("CHIL")],
                    "marr": fmt_date(r.child("MARR").value_of("DATE")) if r.child("MARR") else "",
                }
                self.families[f["id"]] = f

    def person(self, pid):
        return self.people.get(pid)

    # родители
    def parents(self, pid):
        p = self.person(pid)
        if not p:
            return []
        out = []
        for fid in p.famc:
            f = self.families.get(fid)
            if not f:
                continue
            for pid2 in (f["husb"], f["wife"]):
                if pid2 and pid2 in self.people:
                    out.append(pid2)
        return out

    def children(self, pid):
        p = self.person(pid)
        if not p:
            return []
        out = []
        for fid in p.fams:
            f = self.families.get(fid)
            if not f:
                continue
            out.extend(c for c in f["chil"] if c in self.people)
        return out

    def ancestors(self, pid):
        """{generation: [ids]}"""
        gens = defaultdict(list)
        seen = set()
        frontier = [pid]
        g = 0
        while frontier:
            nxt = []
            for x in frontier:
                if x in seen:
                    continue
                seen.add(x)
                gens[g].append(x)
                nxt.extend(self.parents(x))
            frontier = nxt
            g += 1
            if g > 30:
                break
        return gens

    def brick_walls(self, pid):
        """Предки (без пробанда), у которых в дереве нет родителей."""
        gens = self.ancestors(pid)
        out = []
        for g, ids in gens.items():
            if g == 0:
                continue
            for x in ids:
                if x in self.people and not self.parents(x):
                    out.append((g, self.people[x]))
        out.sort(key=lambda t: (t[0], t[1].id))
        return out


def num(pid: str) -> int:
    m = re.search(r"\d+", pid or "")
    return int(m.group()) if m else 0


def year_from_text(s: str) -> int:
    m = re.search(r"\b(\d{4})\b", s or "")
    return int(m.group(1)) if m else 0


def auto_proband_id(tree: Tree) -> str | None:
    """Автоопределение пробанда: максимум предков, затем более поздний год рождения."""
    best = None
    best_key = None
    for pid, p in tree.people.items():
        gens = tree.ancestors(pid)
        n_anc = sum(len(v) for g, v in gens.items() if g > 0)
        key = (n_anc, year_from_text(p.birth), num(pid))
        if best_key is None or key > best_key:
            best_key = key
            best = pid
    return best


# --------------------------------------------------------------------------
# Отчёт
# --------------------------------------------------------------------------
def pct(a, b):
    return f"{round(100 * a / b)}%" if b else "0%"


def build_report(tree: Tree, proband_id: str, show_all: bool = False,
                 ged_label: str = "tree.ged", proband_auto: bool = False) -> str:
    P = tree.people
    n = len(P)
    men = sum(1 for p in P.values() if p.sex == "M")
    women = sum(1 for p in P.values() if p.sex == "F")
    known = sum(1 for p in P.values() if p.sex not in ("M", "F"))
    with_b = sum(1 for p in P.values() if p.birth)
    with_d = sum(1 for p in P.values() if p.death)
    with_bp = sum(1 for p in P.values() if p.birth_place)
    with_dp = sum(1 for p in P.values() if p.death_place)

    gens = tree.ancestors(proband_id)
    anc_ids = [x for ids in gens.values() for x in ids]
    proband = P.get(proband_id)
    max_gen = max(gens) if gens else 0

    L = []
    a = L.append
    a("# Обзор дерева")
    a("")
    a(f"> Файл сгенерирован из `{ged_label}` скриптом `tools/tree_report.py`. "
      "Не редактируйте вручную: обновите GEDCOM (экспорт из вашего редактора) и перезапустите скрипт.")
    a("")
    a("## Сводка")
    a("")
    a(f"- Людей: **{n}**, семей: **{len(tree.families)}**")
    a(f"- Мужчин: {men}, женщин: {women}" + (f", пол не указан: {known}" if known else ""))
    a(f"- С датой рождения: {with_b} ({pct(with_b, n)}), с датой смерти: {with_d} ({pct(with_d, n)}), "
      f"с местом рождения: {with_bp} ({pct(with_bp, n)}), с местом смерти: {with_dp}")
    if proband:
        auto_note = " · определён автоматически, проверьте `gentree.json`" if proband_auto else ""
        a(f"- Точка отсчёта (пробанд): **{proband.label}** (`@{proband_id}@`)"
          + (f", {proband.birth}" if proband.birth else "") + auto_note)
    a(f"- Прямых предков в дереве: {len(anc_ids)}, глубина: {max_gen} поколений от пробанда")
    a("")

    # --- прямые предки -----------------------------------------------------
    a("## Прямые предки")
    a("")
    a("| Поколение | Персона | Рождение | Смерть | Место рождения |")
    a("|---:|---|---|---|---|")
    for g in sorted(gens):
        for x in sorted(gens[g], key=lambda i: P[i].label if i in P else i):
            p = P.get(x)
            if not p:
                continue
            mark = " · **пробанд**" if x == proband_id else ""
            a(f"| {g} | {p.label} `@{p.id}@`{mark} | {p.birth or '—'} | {p.death or '—'} | {p.birth_place or '—'} |")
    a("")

    # --- кирпичные стены ---------------------------------------------------
    walls = tree.brick_walls(proband_id)
    a("## Кирпичные стены (предки без известных родителей)")
    a("")
    if not walls:
        a("_Нет данных._")
    for g, p in walls:
        extra = []
        if p.birth or p.death:
            extra.append(f"{p.birth or '?'} – {p.death or '?'}")
        if p.birth_place:
            extra.append(p.birth_place)
        a(f"- **{g}-е поколение** — {p.label} (`@{p.id}@`)"
          + (f" — {'; '.join(extra)}" if extra else ""))
    a("")

    # --- пробелы у предков -------------------------------------------------
    a("## Пробелы в базовых данных у прямых предков")
    a("")
    miss_b = [P[x] for x in anc_ids if x in P and not P[x].birth]
    miss_d = [P[x] for x in anc_ids if x in P and not P[x].death]
    miss_bp = [P[x] for x in anc_ids if x in P and not P[x].birth_place]
    if miss_b:
        a("- Нет даты рождения: " + ", ".join(f"{p.label} (`@{p.id}@`)" for p in miss_b))
    if miss_d:
        a("- Нет даты смерти: " + ", ".join(f"{p.label} (`@{p.id}@`)" for p in miss_d))
    if miss_bp:
        a("- Нет места рождения: " + ", ".join(f"{p.label} (`@{p.id}@`)" for p in miss_bp))
    if not (miss_b or miss_d or miss_bp):
        a("_Пробелов нет._")
    a("")

    # --- география ---------------------------------------------------------
    a("## География (по полям PLAC)")
    a("")
    reg = Counter()
    dist = Counter()
    for p in P.values():
        for raw in filter(None, [p.birth_place, p.death_place, p.burial]):
            parts = [s.strip() for s in raw.split(",") if s.strip()]
            if not parts:
                continue
            reg[parts[0]] += 1
            if len(parts) > 1:
                dist[parts[1]] += 1
    if reg:
        a("| Регион (первая часть места) | Упоминаний |")
        a("|---|---:|")
        for k, v in reg.most_common():
            a(f"| {k} | {v} |")
        a("")
        a("<details><summary>Районы (вторая часть места)</summary>")
        a("")
        for k, v in dist.most_common(20):
            a(f"- {k} — {v}")
        a("")
        a("</details>")
        a("")

    a("## Не привязаны к семьям")
    a("")
    a("Персоны без родителей и без супругов в GEDCOM — возможно, заготовки или потерянные связи.")
    a("")
    orphans = [p for p in P.values() if not p.famc and not p.fams]
    if orphans:
        for p in sorted(orphans, key=lambda p: num(p.id)):
            a(f"- {p.label} (`@{p.id}@`)")
    else:
        a("_Нет._")
    a("")

    # --- фамилии -----------------------------------------------------------
    a("## Фамилии")
    a("")
    sn = Counter()
    for p in P.values():
        for s in {p.surname, p.marnm}:
            if s:
                sn[s] += 1
    a(", ".join(f"{k} ({v})" for k, v in sn.most_common()))
    a("")

    # --- полный список -----------------------------------------------------
    if show_all:
        a("## Все персоны")
        a("")
        a("| ID | Имя | Пол | Рождение | Смерть | Место рождения |")
        a("|---|---|---|---|---|---|")
        for p in sorted(P.values(), key=lambda p: num(p.id)):
            a(f"| `@{p.id}@` | {p.label} | {p.sex or '—'} | {p.birth or '—'} | {p.death or '—'} | {p.birth_place or '—'} |")
        a("")

    a("---")
    a("")
    a("См. также: [источники](03-sources.md), [география](04-geography.md), "
      "[журнал](../research/journal.md), [вопросы](../research/questions.md), "
      "[очередь изменений](../research/changes.md).")
    return "\n".join(L) + "\n"


def fmt_person_ref(p: Person) -> str:
    return f"@{p.id}@ {p.label}"


def build_who(tree: Tree, pid: str) -> str:
    """Компактная карточка одной персоны — без чтения GEDCOM целиком."""
    p = tree.person(pid)
    if not p:
        sys.exit(f"Персона @{pid}@ не найдена в дереве")
    L = [f"@{p.id}@ {p.label}"]
    if p.sex:
        L.append(f"Пол: {p.sex}")
    birth = p.birth or "—"
    if p.birth_place:
        birth += f", {p.birth_place}"
    death = p.death or "—"
    if p.death_place:
        death += f", {p.death_place}"
    L.append(f"Рождение: {birth}")
    L.append(f"Смерть: {death}")
    if p.burial:
        L.append(f"Погребение: {p.burial}")
    parents = [tree.people[x] for x in tree.parents(pid) if x in tree.people]
    L.append("Родители: " + ("; ".join(fmt_person_ref(x) for x in parents) if parents else "—"))
    spouses = []
    for fid in p.fams:
        f = tree.families.get(fid)
        if not f:
            continue
        other = f["wife"] if f["husb"] == pid else f["husb"]
        if other and other in tree.people:
            s = fmt_person_ref(tree.people[other])
            if f.get("marr"):
                s += f" (брак {f['marr']})"
            spouses.append(s)
    L.append("Супруг(и): " + ("; ".join(spouses) if spouses else "—"))
    kids = [tree.people[x] for x in tree.children(pid) if x in tree.people]
    if kids:
        L.append("Дети: " + "; ".join(f"{fmt_person_ref(x)} ({x.birth or 'дата ?'} – {x.death or '?'})" for x in kids))
    else:
        L.append("Дети: —")
    if p.note:
        note = p.note.replace("\n", " ").strip()
        L.append(f"Заметка: {note[:400]}")
    if p._uid:
        L.append(f"_UID: {p._uid}")
    return "\n".join(L)


def build_find(tree: Tree, query: str, limit: int = 50) -> str:
    q = query.lower().strip()
    hits = []
    for p in tree.people.values():
        hay = " ".join([p.id, p.label, p.surname, p.marnm, p.given, p.birth, p.death]).lower()
        if q in hay:
            hits.append(p)
    hits.sort(key=lambda p: (num(p.id), p.id))
    if not hits:
        return f"Не найдено: {query}"
    out = []
    for p in hits[:limit]:
        dates = f"{p.birth or '—'} – {p.death or '—'}"
        out.append(f"@{p.id}@ {p.label} — {dates}")
    if len(hits) > limit:
        out.append(f"... и ещё {len(hits) - limit} (уточните запрос)")
    return "\n".join(out)


def resolve_ged_path(raw: str) -> Path:
    p = Path(raw)
    if not p.is_absolute():
        p = ROOT / p
    return p


def display_path(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return str(p)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Обзор дерева из GEDCOM")
    ap.add_argument("--ged", default=str(DEFAULT_GED_PATH), help="путь к GEDCOM (по умолчанию tree.ged)")
    ap.add_argument("--person", default=None, help="ID пробанда (например, I1); по умолчанию из gentree.json")
    ap.add_argument("--out", default=str(OUT_PATH), help="куда записать обзор (по умолчанию docs/05-tree-overview.md)")
    ap.add_argument("--stdout", action="store_true", help="печатать в консоль, не писать файл")
    ap.add_argument("--all", action="store_true", help="включить полный список персон")
    ap.add_argument("--who", metavar="ID", help="краткая карточка персоны (события, родители, супруги, дети)")
    ap.add_argument("--find", metavar="TEXT", help="поиск персон по имени/фамилии/ID")
    args = ap.parse_args(argv)

    ged_path = resolve_ged_path(args.ged)
    if not ged_path.exists():
        sys.exit(
            f"Нет файла {ged_path}\n"
            "Положите экспорт дерева в tree.ged или укажите путь: --ged examples/demo.ged"
        )
    tree = Tree(parse_gedcom(ged_path))
    if args.who:
        print(build_who(tree, args.who.lstrip("@")))
        return
    if args.find:
        print(build_find(tree, args.find))
        return

    proband_id = None
    proband_auto = False
    source = ""
    if args.person:
        proband_id = args.person.strip().lstrip("@")
        source = "--person"
    else:
        cfg = load_config()
        cfg_proband = str(cfg.get("proband") or "").strip().lstrip("@")
        if cfg_proband:
            if cfg_proband in tree.people:
                proband_id = cfg_proband
                source = "gentree.json"
            else:
                print(f"Внимание: пробанд `{cfg_proband}` из gentree.json не найден в дереве", file=sys.stderr)
        if not proband_id:
            proband_id = auto_proband_id(tree)
            proband_auto = bool(proband_id)
            source = "автоопределение"
    if not proband_id or proband_id not in tree.people:
        sys.exit(
            "Не удалось определить пробанда. Укажите --person ID или заполните \"proband\" в gentree.json"
        )
    if proband_auto:
        print(
            f"Пробанд определён автоматически: @{proband_id}@ {tree.people[proband_id].label}. "
            "Проверьте и зафиксируйте в gentree.json.",
            file=sys.stderr,
        )

    ged_label = display_path(ged_path)
    text = build_report(tree, proband_id, show_all=args.all,
                        ged_label=ged_label, proband_auto=proband_auto)
    if args.stdout:
        print(text)
    else:
        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = ROOT / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"Записано: {out_path} ({len(text.splitlines())} строк); пробанд: @{proband_id}@ ({source})")


if __name__ == "__main__":
    main()
