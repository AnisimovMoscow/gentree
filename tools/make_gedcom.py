#!/usr/bin/env python3
"""Сборка черновика дерева: research/tree-draft.json -> tree-draft.ged (GEDCOM 5.5.1, UTF-8).

Запуск из корня проекта:
    python3 tools/make_gedcom.py                    # research/tree-draft.json -> tree-draft.ged
    python3 tools/make_gedcom.py --stdout           # вывести GEDCOM в консоль
    python3 tools/make_gedcom.py --in research/tree-draft.example.json --out tree-draft.ged

Формат черновика (JSON):
    {
      "schema_version": 1,
      "meta": {"title": "...", "note": "..."},
      "people": [
        {"id": "I1", "given": "Имя Отчество", "surname": "Фамилия", "maiden": "Девичья",
         "sex": "M", "birth": {"date": "15.05.1985", "place": "город, область"},
         "death": {"date": "12.03.2015", "place": "..."},
         "burial": {"place": "..."}, "note": "..."}
      ],
      "families": [
        {"id": "F1", "husband": "I1", "wife": "I2", "children": ["I8"],
         "marriage": {"date": "20.06.2014", "place": "..."}}
      ]
    }
Даты: ДД.ММ.ГГГГ, ММ.ГГГГ, ГГГГ, «ок. 1939», «до 1947», «после 1961»,
«фев. 1986» или GEDCOM-формат («15 MAY 1985»).
`sex`: M / F (можно м / ж). `surname` — текущая фамилия, `maiden` — девичья.
Поля `death`, `burial`, `marriage`, `note`, `id` у семьи — необязательные.

После сборки:
    python3 tools/check_tree.py --ged tree-draft.ged
    python3 tools/tree_report.py --ged tree-draft.ged --person I1
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_IN = ROOT / "research" / "tree-draft.json"
DEFAULT_OUT = ROOT / "tree-draft.ged"

MONTHS_EN = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
             "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
MONTHS_RU = {
    "янв": "JAN", "январь": "JAN", "января": "JAN",
    "фев": "FEB", "февраль": "FEB", "февраля": "FEB",
    "мар": "MAR", "март": "MAR", "марта": "MAR",
    "апр": "APR", "апрель": "APR", "апреля": "APR",
    "май": "MAY", "мая": "MAY",
    "июн": "JUN", "июнь": "JUN", "июня": "JUN",
    "июл": "JUL", "июль": "JUL", "июля": "JUL",
    "авг": "AUG", "август": "AUG", "августа": "AUG",
    "сен": "SEP", "сент": "SEP", "сентябрь": "SEP", "сентября": "SEP",
    "окт": "OCT", "октябрь": "OCT", "октября": "OCT",
    "ноя": "NOV", "ноябрь": "NOV", "ноября": "NOV",
    "дек": "DEC", "декабрь": "DEC", "декабря": "DEC",
}


class DraftError(Exception):
    pass


def one_line(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("\n", " ")).strip()


def to_gedcom_date(value) -> tuple[str, bool]:
    """Возвращает (GEDCOM-дата, распознано ли). Неизвестное возвращается как есть."""
    s = one_line(value)
    if not s:
        return "", True
    prefix = ""
    for pattern, code in (
        (r"^(?:ок\.?|около|примерно|прибл\.?|abt|est|cal)\s+(.+)$", "ABT"),
        (r"^(?:до|bef)\s+(.+)$", "BEF"),
        (r"^(?:после|aft)\s+(.+)$", "AFT"),
    ):
        m = re.match(pattern, s, re.I)
        if m:
            prefix = code + " "
            s = m.group(1).strip()
            break

    # ДД.ММ.ГГГГ / ДД/ММ/ГГГГ
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{prefix}{d:02d} {MONTHS_EN[mo - 1]} {y}", True
    # ММ.ГГГГ
    m = re.fullmatch(r"(\d{1,2})[./](\d{4})", s)
    if m:
        mo, y = int(m.group(1)), m.group(2)
        if 1 <= mo <= 12:
            return f"{prefix}{MONTHS_EN[mo - 1]} {y}", True
    # ГГГГ
    if re.fullmatch(r"\d{4}", s):
        return f"{prefix}{s}", True
    # ISO: ГГГГ-ММ-ДД / ГГГГ-ММ
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{prefix}{d:02d} {MONTHS_EN[mo - 1]} {y}", True
    m = re.fullmatch(r"(\d{4})-(\d{2})", s)
    if m:
        y, mo = m.group(1), int(m.group(2))
        if 1 <= mo <= 12:
            return f"{prefix}{MONTHS_EN[mo - 1]} {y}", True
    # Русские месяцы: «15 мая 1985», «май 1985», «фев. 1986»
    m = re.fullmatch(r"(\d{1,2})\s+([А-Яа-яЁё]+)\.?\s+(\d{4})", s)
    if m and m.group(2).lower() in MONTHS_RU:
        return f"{prefix}{int(m.group(1)):02d} {MONTHS_RU[m.group(2).lower()]} {m.group(3)}", True
    m = re.fullmatch(r"([А-Яа-яЁё]+)\.?\s+(\d{4})", s)
    if m and m.group(1).lower() in MONTHS_RU:
        return f"{prefix}{MONTHS_RU[m.group(1).lower()]} {m.group(2)}", True
    # Уже GEDCOM: «15 MAY 1985», «MAY 1985»
    tokens = s.split()
    if len(tokens) == 3 and tokens[1].upper() in MONTHS_EN and tokens[0].isdigit() and tokens[2].isdigit():
        return f"{prefix}{int(tokens[0]):02d} {tokens[1].upper()} {tokens[2]}", True
    if len(tokens) == 2 and tokens[0].upper() in MONTHS_EN and tokens[1].isdigit():
        return f"{prefix}{tokens[0].upper()} {tokens[1]}", True
    return (prefix + s).strip(), False


def norm_sex(value) -> str:
    s = one_line(value).lower()
    if s in ("m", "м", "муж", "male", "мужской"):
        return "M"
    if s in ("f", "ж", "жен", "female", "женский"):
        return "F"
    return ""


def norm_id(value) -> str:
    return one_line(value).strip().strip("@")


def load_draft(path: Path) -> dict:
    if not path.exists():
        raise DraftError(f"Нет файла {path}\nСоздайте черновик по образцу research/tree-draft.example.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        raise DraftError(f"Не удалось прочитать JSON {path}: {e}") from e
    if not isinstance(data, dict):
        raise DraftError("Верхний уровень JSON должен быть объектом")
    if not isinstance(data.get("people"), list):
        raise DraftError("В JSON нужен массив people")
    if "families" in data and not isinstance(data["families"], list):
        raise DraftError("families должен быть массивом")
    return data


def build_gedcom(data: dict) -> tuple[str, list[str], dict]:
    warnings: list[str] = []
    people_raw = data.get("people") or []
    families_raw = data.get("families") or []

    people = {}
    order = []
    for i, raw in enumerate(people_raw, 1):
        if not isinstance(raw, dict):
            raise DraftError(f"people[{i}]: должен быть объектом")
        pid = norm_id(raw.get("id"))
        if not pid:
            raise DraftError(f"people[{i}]: не указан id (например, I{i})")
        if pid in people:
            raise DraftError(f"people[{i}]: повторяется id `{pid}`")
        sex = norm_sex(raw.get("sex"))
        person = {
            "id": pid,
            "given": one_line(raw.get("given")),
            "surname": one_line(raw.get("surname")),
            "maiden": one_line(raw.get("maiden")),
            "sex": sex,
            "birth": raw.get("birth") or {},
            "death": raw.get("death") or {},
            "burial": raw.get("burial") or {},
            "note": one_line(raw.get("note")),
            "uid": one_line(raw.get("uid")),
        }
        for ev_name in ("birth", "death", "burial"):
            if not isinstance(person[ev_name], dict):
                raise DraftError(f"`{pid}`: поле {ev_name} должно быть объектом или null")
        people[pid] = person
        order.append(pid)

    used_fids = set()
    families = []
    for i, raw in enumerate(families_raw, 1):
        if not isinstance(raw, dict):
            raise DraftError(f"families[{i}]: должен быть объектом")
        fid = norm_id(raw.get("id"))
        if fid:
            if fid in used_fids:
                raise DraftError(f"families[{i}]: повторяется id семьи `{fid}`")
            used_fids.add(fid)
        husb = norm_id(raw.get("husband"))
        wife = norm_id(raw.get("wife"))
        children = [norm_id(x) for x in (raw.get("children") or [])]
        if husb and husb not in people:
            raise DraftError(f"Семья {fid or i}: husband `{husb}` не найден среди people")
        if wife and wife not in people:
            raise DraftError(f"Семья {fid or i}: wife `{wife}` не найдена среди people")
        if not husb and not wife:
            raise DraftError(f"Семья {fid or i}: не указан ни husband, ни wife")
        if husb and wife and husb == wife:
            raise DraftError(f"Семья {fid or i}: husband и wife — один человек `{husb}`")
        seen_children = set()
        for ch in children:
            if ch not in people:
                raise DraftError(f"Семья {fid or i}: ребёнок `{ch}` не найден среди people")
            if ch in (husb, wife):
                raise DraftError(f"Семья {fid or i}: ребёнок `{ch}` совпадает с супругом")
            if ch in seen_children:
                raise DraftError(f"Семья {fid or i}: ребёнок `{ch}` указан дважды")
            seen_children.add(ch)
        marriage = raw.get("marriage") or {}
        if not isinstance(marriage, dict):
            raise DraftError(f"Семья {fid or i}: marriage должно быть объектом или null")
        families.append({
            "id": fid, "husband": husb, "wife": wife, "children": children,
            "marriage": marriage, "uid": one_line(raw.get("uid")),
        })

    # нумерация семей без id
    fid_counter = 1
    assigned = set(used_fids)
    for f in families:
        if f["id"]:
            continue
        while f"F{fid_counter}" in assigned:
            fid_counter += 1
        f["id"] = f"F{fid_counter}"
        assigned.add(f["id"])

    fams_of = {pid: [] for pid in order}
    famc_of = {pid: [] for pid in order}
    for f in families:
        for pid in (f["husband"], f["wife"]):
            if pid:
                fams_of[pid].append(f["id"])
        for ch in f["children"]:
            famc_of[ch].append(f["id"])

    def date_or_warn(raw_value, context: str) -> str:
        value, ok = to_gedcom_date(raw_value)
        if not ok:
            warnings.append(f"{context}: дата «{one_line(raw_value)}» не распознана — записана как есть")
        return value

    def event_lines(tag: str, ev: dict, context: str) -> list[str]:
        if not isinstance(ev, dict):
            return []
        d = date_or_warn(ev.get("date"), context) if ev.get("date") else ""
        place = one_line(ev.get("place"))
        if not d and not place:
            return []
        out = [f"1 {tag}"]
        if d:
            out.append(f"2 DATE {d}")
        if place:
            out.append(f"2 PLAC {place}")
        return out

    today = date.today()
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    title = one_line(meta.get("title")) or "GenTree draft"
    lines = [
        "0 HEAD",
        "1 GEDC",
        "2 VERS 5.5.1",
        "2 FORM LINEAGE-LINKED",
        "1 CHAR UTF-8",
        "1 SOUR GENTREE",
        f"2 NAME {title}",
        "2 VERS 1.0",
        f"1 DATE {today.day:02d} {MONTHS_EN[today.month - 1]} {today.year}",
    ]

    for pid in order:
        p = people[pid]
        uid = p["uid"] or str(uuid.uuid5(uuid.NAMESPACE_URL, f"gentree:person:{pid}"))
        given, surname, maiden = p["given"], p["surname"], p["maiden"]
        lines.append(f"0 @{pid}@ INDI")
        lines.append(f"1 _UID {uid}")
        name_extra = []
        if surname and maiden and surname != maiden:
            name_line = f"{given} /{surname} ({maiden})/"
            name_extra = [f"2 SURN {maiden}", f"2 _MARNM {surname}"]
        elif surname:
            name_line = f"{given} /{surname}/"
            name_extra = [f"2 SURN {surname}"]
        else:
            name_line = given or "?"
        lines.append(f"1 NAME {name_line}".rstrip())
        if given:
            lines.append(f"2 GIVN {given}")
        lines.extend(name_extra)
        if p["sex"]:
            lines.append(f"1 SEX {p['sex']}")
        lines.extend(event_lines("BIRT", p["birth"], f"`{pid}` рождение"))
        lines.extend(event_lines("DEAT", p["death"], f"`{pid}` смерть"))
        lines.extend(event_lines("BURI", p["burial"], f"`{pid}` погребение"))
        if p["note"]:
            lines.append(f"1 NOTE {p['note']}")
        for fid in fams_of[pid]:
            lines.append(f"1 FAMS @{fid}@")
        for fid in famc_of[pid]:
            lines.append(f"1 FAMC @{fid}@")

    for f in families:
        fid = f["id"]
        uid = f["uid"] or str(uuid.uuid5(uuid.NAMESPACE_URL, f"gentree:family:{fid}"))
        lines.append(f"0 @{fid}@ FAM")
        lines.append(f"1 _UID {uid}")
        if f["husband"]:
            lines.append(f"1 HUSB @{f['husband']}@")
        if f["wife"]:
            lines.append(f"1 WIFE @{f['wife']}@")
        for ch in f["children"]:
            lines.append(f"1 CHIL @{ch}@")
        lines.extend(event_lines("MARR", f["marriage"], f"семья `{fid}` брак"))

    lines.append("0 TRLR")
    stats = {"people": len(order), "families": len(families)}
    return "\n".join(lines) + "\n", warnings, stats


def resolve_path(raw: str) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else ROOT / p


def main(argv=None):
    ap = argparse.ArgumentParser(description="Сборка tree-draft.ged из research/tree-draft.json")
    ap.add_argument("--in", dest="inp", default=str(DEFAULT_IN), help="входной JSON (по умолчанию research/tree-draft.json)")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="выходной GEDCOM (по умолчанию tree-draft.ged)")
    ap.add_argument("--stdout", action="store_true", help="вывести GEDCOM в консоль, не записывать файл")
    args = ap.parse_args(argv)

    in_path = resolve_path(args.inp)
    out_path = resolve_path(args.out)
    try:
        data = load_draft(in_path)
        text, warnings, stats = build_gedcom(data)
    except DraftError as e:
        sys.exit(f"Ошибка черновика: {e}")

    for w in warnings:
        print(f"Внимание: {w}", file=sys.stderr)

    if args.stdout:
        print(text)
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"Собрано: {stats['people']} персон, {stats['families']} семей -> {out_path}")
        print(f"Проверка: python3 tools/check_tree.py --ged {out_path.name}")


if __name__ == "__main__":
    main()
