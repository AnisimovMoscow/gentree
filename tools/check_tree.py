#!/usr/bin/env python3
"""Линтер дерева после экспорта GEDCOM -> research/tree-check.md

Запуск из корня проекта:
    python3 tools/check_tree.py                    # tree.ged -> research/tree-check.md + краткий итог
    python3 tools/check_tree.py --stdout           # полный отчёт в консоль, файл не писать
    python3 tools/check_tree.py --no-snapshot      # не обновлять снимок дерева
    python3 tools/check_tree.py --ged tree-draft.ged   # проверить другой файл (например, черновик)

Что проверяет:
  - структуру GEDCOM: битые ссылки, пол, пустые имена, семьи без супругов/детей, циклы, дубли _UID;
  - дубли имён, персоны без связей;
  - хронологию: смерть раньше рождения, возраст родителей, дети после смерти родителя,
    супруги младше 14/16 лет на браке, дети одной пары с разницей менее 9 месяцев;
  - места: неполные (одна часть / без региона), варианты написания, сокращения;
  - «возможно, живые» (нет даты смерти и род. >= 1935 или дата рождения неизвестна);
  - источники: сколько персон/событий со SOUR в GEDCOM;
  - изменения с прошлого запуска (снимок research/data/tree-snapshot.json);
  - сверка ID из research/changes.md и research/cards/I*.md с деревом.

Код возврата: 1 — есть ошибки, 0 — ошибок нет (предупреждения не блокируют).
Скрипт не меняет tree.ged.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tree_report import MONTHS, ROOT, Tree, parse_gedcom  # noqa: E402

DEFAULT_GED_PATH = ROOT / "tree.ged"
OUT_PATH = ROOT / "research" / "tree-check.md"
SNAPSHOT_PATH = ROOT / "research" / "data" / "tree-snapshot.json"
CHANGES_PATH = ROOT / "research" / "changes.md"
CARDS_DIR = ROOT / "research" / "cards"
LIVING_FROM = date.today().year - 90

EVENTS_INDI = ("BIRT", "DEAT", "BURI")


# --------------------------------------------------------------------------
# Вспомогательное
# --------------------------------------------------------------------------
def raw_date(person, tag: str) -> str:
    ev = person.node.child(tag)
    return ev.value_of("DATE") if ev else ""


def raw_place(person, tag: str) -> str:
    ev = person.node.child(tag)
    return ev.value_of("PLAC") if ev else ""


def parse_date(raw: str) -> dict | None:
    """Разбирает дату GEDCOM: {year, month, day, qual, raw}."""
    if not raw:
        return None
    s = raw.strip()
    qual = None
    m = re.match(r"^(ABT|EST|CAL|BEF|AFT)\s+(.*)$", s)
    if m:
        qual = m.group(1)
        s = m.group(2).strip()
    year = month = day = None
    for tok in s.replace(",", " ").split():
        up = tok.upper()
        if tok.isdigit() and len(tok) == 4:
            year = int(tok)
        elif up in MONTHS:
            month = int(MONTHS[up])
        elif tok.isdigit() and month and day is None:
            day = int(tok)
    if year is None:
        return None
    return {"year": year, "month": month, "day": day, "qual": qual, "raw": raw}


def year_of(person, tag: str) -> int | None:
    d = parse_date(raw_date(person, tag))
    return d["year"] if d else None


def exact_date(d: dict | None) -> date | None:
    if d and d["year"] and d["month"] and d["day"]:
        try:
            return date(d["year"], d["month"], d["day"])
        except ValueError:
            return None
    return None


def num(pid: str) -> int:
    m = re.search(r"\d+", pid or "")
    return int(m.group()) if m else 0


def canonical_place(raw: str) -> str:
    s = raw.lower().strip()
    s = re.sub(r"\s+", " ", s)
    repl = [
        (r"\bг\.\s*", "город "),
        (r"\bобл\.\s*", "область "),
        (r"\bр-н\b", "район"),
        (r"\bс\.\s*", "село "),
        (r"\bд\.\s*", "деревня "),
        (r"\bмуниципальный район\b", "район"),
        (r"\bгородское поселение\b", ""),
        (r"\bсельское поселение\b", ""),
        (r"\bгород федерального значения\b", ""),
        (r"\bгородской округ\b", ""),
    ]
    for pat, rep in repl:
        s = re.sub(pat, rep, s)
    parts = [re.sub(r"\s+", " ", p).strip(" .") for p in s.split(",") if p.strip()]
    return ", ".join(parts)


# --------------------------------------------------------------------------
# Проверки
# --------------------------------------------------------------------------
class Report:
    def __init__(self):
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.info: list[str] = []
        self.sections: list[str] = []

    def err(self, s: str):
        self.errors.append(s)

    def warn(self, s: str):
        self.warnings.append(s)

    def note(self, s: str):
        self.info.append(s)


def check_structure(tree: Tree, rep: Report):
    P, F = tree.people, tree.families
    # битые ссылки в семьях
    for fid, f in F.items():
        for role, pid in (("муж", f["husb"]), ("жена", f["wife"])):
            if pid and pid not in P:
                rep.err(f"Семья `@{fid}@`: {role} `@{pid}@` не найден среди персон")
        for c in f["chil"]:
            if c not in P:
                rep.err(f"Семья `@{fid}@`: ребёнок `@{c}@` не найден среди персон")
        if not f["husb"] and not f["wife"]:
            rep.err(f"Семья `@{fid}@`: нет ни мужа, ни жены")
        if not f["chil"]:
            rep.note(f"Семья `@{fid}@`: нет детей")
        # пол супругов
        if f["husb"] and f["husb"] in P and P[f["husb"]].sex and P[f["husb"]].sex != "M":
            rep.warn(f"Семья `@{fid}@`: HUSB `@{f['husb']}@` — пол {P[f['husb']].sex}")
        if f["wife"] and f["wife"] in P and P[f["wife"]].sex and P[f["wife"]].sex != "F":
            rep.warn(f"Семья `@{fid}@`: WIFE `@{f['wife']}@` — пол {P[f['wife']].sex}")

    for pid, p in P.items():
        for fid in p.famc:
            if fid not in F:
                rep.err(f"`@{pid}@` {p.label}: FAMC `@{fid}@` не найдена")
            elif pid not in F[fid]["chil"]:
                rep.warn(f"`@{pid}@` {p.label}: указан в FAMC `@{fid}@`, но не в CHIL этой семьи")
        for fid in p.fams:
            if fid not in F:
                rep.err(f"`@{pid}@` {p.label}: FAMS `@{fid}@` не найдена")
            elif fid in F and pid not in (F[fid]["husb"], F[fid]["wife"]):
                rep.warn(f"`@{pid}@` {p.label}: указан в FAMS `@{fid}@`, но не HUSB/WIFE этой семьи")
        if not p.sex:
            rep.warn(f"`@{pid}@` {p.label}: не указан пол")
        if not p.given or p.given == "?" or not p.label.replace("?", "").strip():
            rep.warn(f"`@{pid}@`: не заполнено имя (`{p.given}` / `{p.surname}`)")
        elif p.surname in ("", "?"):
            rep.note(f"`@{pid}@` {p.given}: не указана фамилия")

    # дубли _UID
    uid = defaultdict(list)
    for pid, p in P.items():
        if p._uid:
            uid[p._uid].append(pid)
    for u, ids in uid.items():
        if len(ids) > 1:
            rep.err(f"Дублируется _UID {u}: " + ", ".join(f"`@{i}@`" for i in ids))

    # дубли имён
    by_name = defaultdict(list)
    for pid, p in P.items():
        label = p.label.strip().lower()
        if label and label not in ("?", "-", "—"):
            by_name[label].append(p)
    for name, ps in sorted(by_name.items()):
        if len(ps) > 1:
            desc = "; ".join(
                f"`@{x.id}@` {x.birth or '?'}–{x.death or '?'}" for x in sorted(ps, key=lambda x: num(x.id))
            )
            rep.warn(f"Одинаковое имя «{ps[0].label}»: {desc}")

    # несвязанные
    orphans = [p for p in P.values() if not p.famc and not p.fams]
    if orphans:
        rep.warn(
            "Не привязаны к семьям (нет родителей и супругов): "
            + ", ".join(f"`@{p.id}@` {p.label}" for p in sorted(orphans, key=lambda p: num(p.id)))
        )

    # циклы в родословной
    def has_cycle(pid, stack, done):
        if pid in stack:
            return True
        if pid in done:
            return False
        stack.add(pid)
        for par in tree.parents(pid):
            if has_cycle(par, stack, done):
                return True
        stack.discard(pid)
        done.add(pid)
        return False

    done: set[str] = set()
    for pid in P:
        if has_cycle(pid, set(), done):
            rep.err(f"Цикл в родительских связях (участвует `@{pid}@` {P[pid].label})")

    # CHIL в двух семьях
    childfam = defaultdict(list)
    for fid, f in F.items():
        for c in f["chil"]:
            childfam[c].append(fid)
    for c, fids in childfam.items():
        if len(fids) > 1:
            rep.warn(f"`@{c}@` указан ребёнком в нескольких семьях: " + ", ".join(f"`@{x}@`" for x in fids))


def check_chronology(tree: Tree, rep: Report):
    P, F = tree.people, tree.families
    today = date.today().year
    # личные даты
    for pid, p in P.items():
        b = parse_date(raw_date(p, "BIRT"))
        d = parse_date(raw_date(p, "DEAT"))
        if b and d:
            if d["year"] < b["year"]:
                rep.err(f"`@{pid}@` {p.label}: смерть ({d['raw']}) раньше рождения ({b['raw']})")
            else:
                ed, eb = exact_date(d), exact_date(b)
                if ed and eb and ed < eb:
                    rep.err(f"`@{pid}@` {p.label}: смерть ({d['raw']}) раньше рождения ({b['raw']})")
        if b and b["year"] > today:
            rep.warn(f"`@{pid}@` {p.label}: год рождения в будущем ({b['year']})")
        if b and b["year"] < 1600 and b["qual"] != "ABT":
            rep.warn(f"`@{pid}@` {p.label}: подозрительный год рождения ({b['year']})")
        if d and d["year"] > today:
            rep.warn(f"`@{pid}@` {p.label}: год смерти в будущем ({d['year']})")
        if p.birth and p.death and p.burial and False:
            pass

    # брак и дети
    for fid, f in F.items():
        husb = P.get(f["husb"]) if f["husb"] else None
        wife = P.get(f["wife"]) if f["wife"] else None
        m = re.search(r"(\d{4})", f.get("marr") or "")
        myear = int(m.group(1)) if m else None
        if myear and husb and wife:
            for role, sp in (("муж", husb), ("жена", wife)):
                by = year_of(sp, "BIRT")
                dy = year_of(sp, "DEAT")
                if by is not None:
                    age = myear - by
                    if myear < by:
                        rep.err(f"Семья `@{fid}@`: брак ({myear}) раньше рождения {role} `@{sp.id}@` ({by})")
                    elif age < 14:
                        rep.err(f"Семья `@{fid}@`: {role} `@{sp.id}@` {sp.label} вступил(а) в брак в {age} л. (брак {myear})")
                    elif age < 16:
                        rep.warn(f"Семья `@{fid}@`: {role} `@{sp.id}@` {sp.label} вступил(а) в брак в {age} л. (брак {myear})")
                if dy is not None and myear > dy + 1:
                    rep.warn(f"Семья `@{fid}@`: брак ({myear}) позже смерти {role} `@{sp.id}@` ({dy})")

        kids = [P[c] for c in f["chil"] if c in P]
        for c in kids:
            cy = year_of(c, "BIRT")
            cb = parse_date(raw_date(c, "BIRT"))
            if cy is None:
                continue
            for role, par in (("муж", husb), ("жена", wife)):
                if not par:
                    continue
                py = year_of(par, "BIRT")
                pd = year_of(par, "DEAT")
                if py is not None:
                    age = cy - py
                    if age < 0:
                        rep.err(f"Семья `@{fid}@`: ребёнок `@{c.id}@` ({cy}) родился раньше родителя ({role} `@{par.id}@`, {py})")
                    elif age < 13:
                        rep.err(f"Семья `@{fid}@`: {role} `@{par.id}@` {par.label} — возраст {age} л. при рождении `@{c.id}@` ({cy})")
                    elif age < 15:
                        rep.warn(f"Семья `@{fid}@`: {role} `@{par.id}@` {par.label} — возраст {age} л. при рождении `@{c.id}@` ({cy})")
                    elif role == "жена" and age > 50:
                        rep.warn(f"Семья `@{fid}@`: мать `@{par.id}@` {par.label} — возраст {age} л. при рождении `@{c.id}@` ({cy})")
                    elif role == "муж" and age > 65:
                        rep.warn(f"Семья `@{fid}@`: отец `@{par.id}@` {par.label} — возраст {age} л. при рождении `@{c.id}@` ({cy})")
                if pd is not None and cy > pd + 1:
                    rep.err(f"Семья `@{fid}@`: ребёнок `@{c.id}@` ({cy}) родился позже смерти {role} `@{par.id}@` ({pd}) более чем на год")
                elif pd is not None and cy == pd + 1:
                    rep.note(f"Семья `@{fid}@`: ребёнок `@{c.id}@` ({cy}) родился в год после смерти {role} `@{par.id}@` ({pd}) — проверить")
            if cb and cb["qual"]:
                pass

        # дети одной пары: разница менее 9 месяцев
        dated = []
        for c in kids:
            d = parse_date(raw_date(c, "BIRT"))
            if d and d["year"]:
                dated.append((c, d))
        dated.sort(key=lambda t: (t[1]["year"], t[1]["month"] or 0, t[1]["day"] or 0))
        for (c1, d1), (c2, d2) in zip(dated, dated[1:]):
            e1, e2 = exact_date(d1), exact_date(d2)
            if e1 and e2 and (e2 - e1).days < 270:
                rep.warn(
                    f"Семья `@{fid}@`: дети `@{c1.id}@` и `@{c2.id}@` рождены с разницей {(e2 - e1).days} дн. (< 9 мес.)"
                )
            elif d1["year"] == d2["year"] and d1["month"] and d2["month"] and d1["month"] == d2["month"]:
                rep.warn(
                    f"Семья `@{fid}@`: дети `@{c1.id}@` и `@{c2.id}@` — один месяц/год рождения ({d1['raw']} / {d2['raw']})"
                )

    # приблизительные даты
    approx = []
    for pid, p in P.items():
        for tag, name in (("BIRT", "рожд."), ("DEAT", "смерть")):
            d = parse_date(raw_date(p, tag))
            if d and d["qual"]:
                approx.append(f"`@{pid}@` {p.label}: {name} {d['raw']}")
    if approx:
        rep.note(f"Приблизительные/граничные даты (ABT/EST/CAL/BEF/AFT): {len(approx)}")
        rep.sections.append("### Приблизительные даты\n\n" + "\n".join(f"- {x}" for x in approx))


def check_places(tree: Tree, roots, rep: Report):
    P, F = tree.people, tree.families
    # события из персон
    events = []  # (pid, event, raw)
    for pid, p in P.items():
        for tag in EVENTS_INDI:
            raw = raw_place(p, tag)
            if raw:
                events.append((pid, tag, raw))
    # браки из FAM-узлов
    for r in roots:
        if r.tag != "FAM" or not r.xref:
            continue
        fid = r.xref.strip().strip("@")
        ev = r.child("MARR")
        if ev:
            raw = ev.value_of("PLAC")
            if raw:
                events.append((fid, "MARR", raw))

    vals = Counter(raw for _, _, raw in events)
    canon_groups = defaultdict(set)
    for raw in vals:
        canon_groups[canonical_place(raw)].add(raw)
    for canon, raws in canon_groups.items():
        if len(raws) > 1:
            rep.warn("Варианты написания одного места: " + " | ".join(f"«{r}»" for r in sorted(raws)))

    # неполные / стилевые
    incomplete = []
    for raw, cnt in sorted(vals.items(), key=lambda kv: (-kv[1], kv[0])):
        parts = [x.strip() for x in raw.split(",") if x.strip()]
        low = raw.lower()
        issues = []
        if len(parts) == 1:
            issues.append("одна часть (нет района/региона)")
        elif not re.search(r"область|край|республика|губерния|крым|москва|санкт-петербург|федерального значения", low):
            issues.append("не указан регион (первая часть не область/край/республика)")
        if re.search(r"\bг\.\s*[А-Яа-я]|\bс\.\s*[А-Яа-я]|\bд\.\s*[А-Яа-я]|\bобл\.|\bр-н\b", raw):
            issues.append("сокращения (г./с./д./обл./р-н)")
        if "муниципальный район" in low or "городское поселение" in low or "сельское поселение" in low:
            issues.append("длинная административная запись (муниципальный район/поселение)")
        if issues:
            incomplete.append((raw, cnt, issues))
    if incomplete:
        rep.warn(f"Места: неполные/нестандартные — {len(incomplete)} из {len(vals)} уникальных мест")
        lines = ["| Место (как в GEDCOM) | Упоминаний | Замечание |", "|---|---:|---|"]
        for raw, cnt, issues in incomplete:
            lines.append(f"| {raw} | {cnt} | {'; '.join(issues)} |")
        rep.sections.append("### Места: неполные и нестандартные\n\n" + "\n".join(lines))


def check_living(tree: Tree, rep: Report):
    P = tree.people
    likely = []
    unknown = []
    for pid, p in P.items():
        if p.death or p.burial:
            continue
        by = year_of(p, "BIRT")
        if by is not None and by >= LIVING_FROM:
            likely.append(p)
        elif by is None:
            unknown.append(p)
    likely.sort(key=lambda p: num(p.id))
    unknown.sort(key=lambda p: num(p.id))
    if likely:
        rep.warn(
            f"Возможно, живы (нет смерти/погребения, род. с {LIVING_FROM} г.): {len(likely)} чел. — "
            "не публиковать за пределами проекта"
        )
        lines = ["| ID | Имя | Рождение |", "|---|---|---|"]
        for p in likely:
            lines.append(f"| `@{p.id}@` | {p.label} | {p.birth or '—'} |")
        rep.sections.append("### Возможно, живые (нет даты смерти)\n\n" + "\n".join(lines))
    if unknown:
        rep.note(
            f"Без дат рождения и смерти (возможны живые/незаполненные): {len(unknown)} чел. — "
            + ", ".join(f"`@{p.id}@` {p.label}" for p in unknown[:15])
            + (" …" if len(unknown) > 15 else "")
        )


def check_sources(tree: Tree, rep: Report):
    P = tree.people
    with_sour = sum(1 for p in P.values() if p.node.child("SOUR") or any(c.tag == "SOUR" for c in p.node.children))
    # SOUR может быть вложен в события
    nested = 0
    for p in P.values():
        for ch in p.node.children:
            if ch.child("SOUR"):
                nested += 1
    with_note = sum(1 for p in P.values() if p.node.child("NOTE"))
    stats = f"SOUR у персон/событий: {with_sour + nested} (в т.ч. в событиях: {nested}); NOTE: {with_note}"
    rep.note("Источники в GEDCOM: " + stats + ". Источники ведутся в карточках/находках и вносятся в дерево вручную.")


def snapshot(tree: Tree) -> dict:
    """Снимок дерева, привязанный к стабильным идентификаторам (_UID персон и состав семей).

    XREF-ы (`@I..@`, `@F..@`) во внешнем редакторе при экспорте меняются; _UID персон и состав пары
    (муж + жена по _UID) — стабильны, поэтому сравнение снимков идёт по ним.
    """
    def uid_of(pid):
        if not pid:
            return None
        p = tree.people.get(pid)
        return (p._uid if p and p._uid else pid)

    # стабильный ключ семьи: _UID супругов (+ суффикс при повторе пары)
    fid_to_key = {}
    seen = {}
    families = {}
    for fid, f in sorted(tree.families.items(), key=lambda kv: num(kv[0])):
        base = f"{uid_of(f['husb']) or '-'}|{uid_of(f['wife']) or '-'}"
        n = seen.get(base, 0)
        seen[base] = n + 1
        key = base if n == 0 else f"{base}#{n + 1}"
        fid_to_key[fid] = key
        families[key] = {
            "id": fid,
            "husb": uid_of(f["husb"]),
            "wife": uid_of(f["wife"]),
            "chil": sorted(uid_of(c) for c in f["chil"]),
            "marr": f["marr"],
        }

    persons = {}
    for pid, p in sorted(tree.people.items(), key=lambda kv: num(kv[0])):
        key = p._uid or pid
        persons[key] = {
            "id": pid,
            "label": p.label,
            "sex": p.sex,
            "birth": p.birth,
            "birth_place": p.birth_place,
            "death": p.death,
            "death_place": p.death_place,
            "burial": p.burial,
            "note": p.note,
            "famc": sorted(fid_to_key.get(x, x) for x in p.famc),
            "fams": sorted(fid_to_key.get(x, x) for x in p.fams),
            "sour": bool(p.node.child("SOUR") or any(c.tag == "SOUR" for c in p.node.children)),
        }
    return {"persons": persons, "families": families}


def diff_snapshots(old: dict, new: dict) -> list[str]:
    out = []
    op, np_ = old.get("persons", {}), new.get("persons", {})
    if op and "id" not in next(iter(op.values())):
        return ["Снимок прежнего формата (без _UID) — сравнение пропущено; снимок перезаписан."]

    def pid(snap, key):
        return snap.get(key, {}).get("id", key)

    def label(snap, key):
        return snap.get(key, {}).get("label", key)

    # _UID стабилен; новые/исчезшие определяем по нему
    added = sorted((k for k in np_ if k not in op), key=lambda k: num(pid(np_, k)))
    removed = sorted((k for k in op if k not in np_), key=lambda k: num(pid(op, k)))
    if added:
        out.append(
            "Новые персоны: "
            + "; ".join(
                f"`@{pid(np_, i)}@` {label(np_, i)} ({np_[i]['birth'] or '?'}–{np_[i]['death'] or '?'})"
                for i in added
            )
        )
    if removed:
        out.append(
            "Исчезли из дерева: "
            + "; ".join(f"`@{pid(op, i)}@` {label(op, i)}" for i in removed)
        )

    def family_desc(snap, keys):
        if not keys:
            return "—"
        fams = snap.get("families", {})
        psnap = snap.get("persons", {})
        parts = []
        for k in keys:
            f = fams.get(k)
            if not f:
                parts.append(str(k))
                continue
            h = label(psnap, f["husb"]) if f.get("husb") else "—"
            w = label(psnap, f["wife"]) if f.get("wife") else "—"
            parts.append(f"{h} + {w}")
        return "; ".join(parts)

    renamed = []
    fields_ru = {
        "label": "имя",
        "sex": "пол",
        "birth": "рождение",
        "birth_place": "место рождения",
        "death": "смерть",
        "death_place": "место смерти",
        "burial": "погребение",
        "note": "заметка",
        "famc": "родительская семья",
        "fams": "своя семья",
        "sour": "источник",
    }
    for key in sorted(set(op) & set(np_), key=lambda k: num(pid(np_, k))):
        o, n = op[key], np_[key]
        if o.get("id") != n.get("id"):
            renamed.append((o.get("id"), n.get("id"), n["label"]))
        diffs = []
        for k in fields_ru:
            if o.get(k) != n.get(k):
                if k in ("famc", "fams") and isinstance(o.get(k), list) and isinstance(n.get(k), list):
                    desc = f"{family_desc(old, o.get(k))} → {family_desc(new, n.get(k))}"
                else:
                    desc = f"«{o.get(k) or '—'}» → «{n.get(k) or '—'}»"
                diffs.append(f"{fields_ru[k]}: {desc}")
        if diffs:
            out.append(f"`@{n['id']}@` {n['label']}: " + "; ".join(diffs))
    if renamed:
        if len(renamed) <= 30:
            pairs = ", ".join(f"`@{a}@`→`@{b}@`" for a, b, _ in renamed)
            out.append(
                f"ID персон изменились при экспорте (_UID тот же), {len(renamed)} чел.: {pairs}. "
                "Ссылки в карточках/находках/changes.md привязаны к ID — проверьте их актуальность."
            )
        else:
            sample = ", ".join(f"`@{a}@`→`@{b}@`" for a, b, _ in renamed[:3])
            out.append(
                f"ID персон изменились при экспорте (_UID тот же) у {len(renamed)} чел. "
                f"(например, {sample} …). Ссылки в карточках/находках/changes.md привязаны к ID — проверьте их актуальность."
            )

    of, nf = old.get("families", {}), new.get("families", {})

    def person_label(snap, uid, fallback=""):
        return label(snap, uid) if uid and uid in snap else fallback

    for key in sorted(set(of) | set(nf), key=str):
        if key not in of:
            nf_f = nf[key]
            names = person_label(np_, nf_f.get("husb")) + " + " + person_label(np_, nf_f.get("wife"))
            kids = ", ".join(f"`@{pid(np_, c)}@` {label(np_, c)}" for c in nf_f.get("chil") or [])
            out.append(
                f"Новая семья `@{nf_f['id']}@`: {names}"
                + (f", брак {nf_f['marr']}" if nf_f.get("marr") else "")
                + (f"; дети: {kids}" if kids else "")
            )
        elif key not in nf:
            of_f = of[key]
            names = person_label(op, of_f.get("husb")) + " + " + person_label(op, of_f.get("wife"))
            kids = ", ".join(f"`@{pid(op, c)}@` {label(op, c)}" for c in of_f.get("chil") or [])
            out.append(
                f"Семья `@{of_f['id']}@` исчезла ({names})"
                + (f"; дети: {kids}" if kids else "")
            )
        else:
            of_f, nf_f = of[key], nf[key]
            parts = []
            if of_f.get("marr") != nf_f.get("marr"):
                parts.append(f"брак: «{of_f.get('marr') or '—'}» → «{nf_f.get('marr') or '—'}»")
            if of_f.get("chil") != nf_f.get("chil"):
                oc, nc = set(of_f.get("chil") or []), set(nf_f.get("chil") or [])
                if nc - oc:
                    parts.append(
                        "добавлены дети: "
                        + ", ".join(f"`@{pid(np_, c)}@` {label(np_, c)}" for c in sorted(nc - oc, key=lambda x: num(pid(np_, x))))
                    )
                if oc - nc:
                    parts.append(
                        "убраны дети: "
                        + ", ".join(f"`@{pid(op, c)}@` {label(op, c)}" for c in sorted(oc - nc, key=lambda x: num(pid(op, x))))
                    )
            if parts:
                names = person_label(np_, nf_f.get("husb")) + " + " + person_label(np_, nf_f.get("wife"))
                out.append(f"Семья `@{nf_f['id']}@` ({names}): " + "; ".join(parts))
    if not out:
        out.append("Изменений с прошлого запуска нет.")
    return out


def check_references(tree: Tree, rep: Report):
    P = tree.people
    # ID из changes.md
    if CHANGES_PATH.exists():
        txt = CHANGES_PATH.read_text(encoding="utf-8")
        nums = sorted(set(re.findall(r"@I(\d+)@", txt)), key=int)
        ids = [f"I{i}" for i in nums]
        missing = [i for i in ids if i not in P]
        in_queue = 0
        for line in txt.splitlines():
            if line.startswith("|"):
                cols = [c.strip() for c in line.strip("|").split("|")]
                if cols and cols[0] == "☐" and len(cols) > 1 and cols[1] not in ("№", "Персона", ""):
                    in_queue += 1
        checkboxes = len(re.findall(r"^- \[ \]", txt, flags=re.M))
        rep.note(
            f"`research/changes.md`: строк с ☐ — {in_queue}, "
            f"пунктов чек-листа — {checkboxes}; ID упомянуто — {len(ids)}"
            + (f"; **нет в дереве**: " + ", ".join(f"`@{i}@`" for i in missing) if missing else "; все ID есть в дереве")
        )
    # карточки
    if CARDS_DIR.exists():
        bad = []
        for f in sorted(CARDS_DIR.glob("I*.md")):
            m = re.match(r"^(I\d+)-", f.name)
            if m and m.group(1) not in P:
                bad.append(f.name)
        if bad:
            rep.warn("Карточки с ID, которых нет в дереве: " + ", ".join(bad))


# --------------------------------------------------------------------------
# Отчёт
# --------------------------------------------------------------------------
def build_report(tree: Tree, roots, old_snap: dict | None, ged_label: str = "tree.ged") -> tuple[str, int]:
    rep = Report()
    check_structure(tree, rep)
    check_chronology(tree, rep)
    check_places(tree, roots, rep)
    check_living(tree, rep)
    check_sources(tree, rep)
    check_references(tree, rep)

    new_snap = snapshot(tree)
    changes = diff_snapshots(old_snap, new_snap) if old_snap else ["Снимок создан впервые — сравнение будет со следующего запуска."]

    L = []
    a = L.append
    a("# Проверка дерева (`tools/check_tree.py`)")
    a("")
    a(f"> Файл сгенерирован из `{ged_label}`. Не редактируйте вручную: обновите GEDCOM (экспорт из вашего редактора)")
    a("> и перезапустите `python3 tools/check_tree.py`.")
    a("")
    a("## Сводка")
    a("")
    a(f"- Людей: **{len(tree.people)}**, семей: **{len(tree.families)}**")
    a(f"- Ошибок: **{len(rep.errors)}**, предупреждений: **{len(rep.warnings)}**, инфо: {len(rep.info)}")
    a("")
    a("## Ошибки")
    a("")
    if rep.errors:
        L.extend(f"- {e}" for e in rep.errors)
    else:
        a("_Ошибок нет._")
    a("")
    a("## Предупреждения")
    a("")
    if rep.warnings:
        L.extend(f"- {w}" for w in rep.warnings)
    else:
        a("_Предупреждений нет._")
    a("")
    a("## Инфо")
    a("")
    if rep.info:
        L.extend(f"- {x}" for x in rep.info)
    else:
        a("_Нет._")
    a("")
    for s in rep.sections:
        a(s)
        a("")
    a("## Изменения с прошлого запуска")
    a("")
    L.extend(f"- {c}" for c in changes)
    a("")
    a("---")
    a("")
    a("См. также: [обзор дерева](../docs/05-tree-overview.md), [очередь изменений](changes.md).")
    return "\n".join(L) + "\n", len(rep.errors)


def paths_for_ged(ged_path: Path) -> tuple[Path, Path]:
    """Отчёт и снимок: для tree.ged — стандартные, для другого файла — по имени файла."""
    try:
        rel = ged_path.resolve().relative_to(ROOT.resolve())
    except ValueError:
        rel = Path(ged_path.name)
    if rel == Path("tree.ged"):
        return OUT_PATH, SNAPSHOT_PATH
    stem = ged_path.stem or "tree"
    return ROOT / "research" / f"{stem}-check.md", ROOT / "research" / "data" / f"{stem}-snapshot.json"


def display_path(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return str(p)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Линтер дерева GEDCOM")
    ap.add_argument("--ged", default=str(DEFAULT_GED_PATH), help="путь к GEDCOM (по умолчанию tree.ged)")
    ap.add_argument("--stdout", action="store_true", help="показать отчёт в консоль, не записывать файл")
    ap.add_argument("--no-snapshot", action="store_true", help="не обновлять снимок дерева")
    args = ap.parse_args(argv)

    ged_path = Path(args.ged)
    if not ged_path.is_absolute():
        ged_path = ROOT / ged_path
    if not ged_path.exists():
        sys.exit(
            f"Нет файла {ged_path}\n"
            "Положите экспорт дерева в tree.ged или укажите путь: --ged examples/demo.ged"
        )
    out_path, snapshot_path = paths_for_ged(ged_path)
    roots = parse_gedcom(ged_path)
    tree = Tree(roots)
    old_snap = None
    if snapshot_path.exists():
        try:
            old_snap = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"Внимание: не удалось прочитать снимок {snapshot_path}: {e}", file=sys.stderr)
    text, n_errors = build_report(tree, roots, old_snap, ged_label=display_path(ged_path))

    if args.stdout:
        print(text)
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        # краткая выжимка в консоль: ошибки + заголовок + изменения
        lines = text.splitlines()
        print(f"Записано: {out_path} ({len(lines)} строк)")
        for line in lines:
            if line.startswith("- Ошибок:") or line.startswith("- Возможно, живы") or line.startswith("- Места:"):
                print(" ", line[2:])
        in_changes = False
        for line in lines:
            if line.startswith("## Изменения с прошлого запуска"):
                in_changes = True
                continue
            if in_changes:
                if line.startswith("---"):
                    break
                if line.strip():
                    print(" ", line)
        # ошибки всегда в консоль
        err_block = False
        for line in lines:
            if line.startswith("## Ошибки"):
                err_block = True
                continue
            if err_block:
                if line.startswith("## "):
                    break
                if line.strip() and line.strip() != "_Ошибок нет._":
                    print("  ОШИБКА:", line[2:])

    if not args.no_snapshot:
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot_path.write_text(json.dumps(snapshot(tree), ensure_ascii=False, indent=1), encoding="utf-8")

    sys.exit(1 if n_errors else 0)


if __name__ == "__main__":
    main()
