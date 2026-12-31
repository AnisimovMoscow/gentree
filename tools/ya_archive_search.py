#!/usr/bin/env python3
"""Поиск в «Яндекс. Поиске по архивам» (S02 из docs/03-sources.md).

Примеры:
    # поиск по всем доступным архивам, первые 3 страницы, вывод в консоль
    python3 tools/ya_archive_search.py "Иванов" --pages 3

    # поиск по конкретному архиву (ID узла каталога, см. https://ya.ru/archive/catalog/root)
    python3 tools/ya_archive_search.py "Иванов" --archive <archive_id> --pages 3

    # сохранить все результаты в JSON для дальнейшего разбора
    python3 tools/ya_archive_search.py "Иванов" --pages 25 \
        --out research/data/2026-01-01-ivanov.json

    # без фильтра по архиву (по всем архивам) — то же, что --archive all
    python3 tools/ya_archive_search.py "Иванов" --pages 2

Особенности сайта (на момент написания):
  - поиск: https://ya.ru/archive/search?text=<запрос>&pageNum=<N>  (страница — pageNum, не page)
  - фильтр по архиву: &archiveId=<id узла каталога>
  - результат содержит сниппет распознанного текста (ML) и namepath вида
    "<архив>/<фонд>-<опись>-<дело>-<лист>"; полный путь (фонд/опись/дело) — в поле path;
  - в каждой записи сохраняются parent_id, sheet_id, sheet_page и url — прямая ссылка на лист
    в каталоге: https://ya.ru/archive/catalog/<parent_id>/<sheet_page>.

Ошибки источников (401/403 капча, 429, 5xx, таймаут, обрыв, неожиданная страница) не пропускаются:
до 2 повторов, затем запись в research/data/search-errors.log, массив errors в JSON,
прямая ссылка для ручного открытия в stderr и код возврата 2.
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from archive_common import (  # noqa: E402
    ArchiveError,
    archive_request,
    manual_search_url,
    manual_sheet_url,
    parse_next_data,
)

ROOT = Path(__file__).resolve().parent.parent

TOOL = "ya_archive_search"


def fetch_page(text: str, page: int, archive_id: str | None, tool: str = TOOL) -> dict:
    url = manual_search_url(text, page, archive_id)
    ctx = {"query": text, "archive_id": archive_id, "page": page}
    raw, _ = archive_request(url, tool=tool, context=ctx, timeout=40)
    return parse_next_data(raw, url=url, tool=tool, context=ctx)


def clean_snippet(s: str | None) -> str:
    if not s:
        return ""
    s = s.replace("\u0007", "")
    s = re.sub(r"\s+", " ", s).strip()
    return html_lib.unescape(s)


def run(text: str, archive: str | None, pages: int | None, delay: float):
    archive_id = None
    if archive and archive != "all":
        archive_id = archive  # ID узла каталога (например, из https://ya.ru/archive/catalog/root)

    errors: list[dict] = []
    base = {
        "query": text,
        "archive": archive or "all",
        "archive_id": archive_id,
        "total_docs": 0,
        "total_pages": 0,
        "fetched_pages": 0,
        "items": [],
        "errors": errors,
    }

    try:
        first = fetch_page(text, 1, archive_id)
    except ArchiveError as e:
        errors.append(e.to_dict())
        return base

    pages_total = first.get("totalPages") or 0
    total_docs = first.get("totalDocs") or 0
    n_pages = min(pages_total, pages) if pages else pages_total

    results = []
    breadcrumbs = dict(first.get("breadcrumbs") or {})
    seen = set()

    def collect(pp: dict):
        nonlocal breadcrumbs
        breadcrumbs.update(pp.get("breadcrumbs") or {})
        for it in pp.get("items") or []:
            path = " > ".join(
                f"{x.get('type')}: {x.get('name')}" for x in (breadcrumbs.get(it.get("parentId")) or [])
            )
            key = (it.get("namepath"), clean_snippet(it.get("snippet")))
            if key in seen:
                continue
            seen.add(key)
            parent_id = it.get("parentId")
            sheet_page = it.get("sheetPageNumber")
            results.append(
                {
                    "namepath": it.get("namepath"),
                    "name": it.get("name"),
                    "date_from": it.get("dateFrom"),
                    "date_to": it.get("dateTo"),
                    "year": (it.get("dateFrom") or "")[-4:],
                    "structured": bool(it.get("hasStructuredMarkup")),
                    "snippet": clean_snippet(it.get("snippet")),
                    "path": path,
                    "sheet_id": it.get("id"),
                    "parent_id": parent_id,
                    "sheet_page": sheet_page,
                    "url": manual_sheet_url(parent_id, sheet_page),
                }
            )

    collect(first)
    fetched_pages = 1
    for p in range(2, n_pages + 1):
        try:
            pp = fetch_page(text, p, archive_id)
        except ArchiveError as e:
            errors.append(e.to_dict())
            continue
        if not (pp.get("items") or []):
            break
        collect(pp)
        fetched_pages += 1
        if delay:
            time.sleep(delay)

    base.update(
        {
            "total_docs": total_docs,
            "total_pages": pages_total,
            "fetched_pages": fetched_pages,
            "items": results,
        }
    )
    return base


def main(argv=None):
    ap = argparse.ArgumentParser(description="Поиск в Яндекс. Поиске по архивам")
    ap.add_argument("text", help="поисковый запрос (фамилия, имя, деревня…)")
    ap.add_argument("--archive", default="all",
                    help="ID узла каталога архива (см. https://ya.ru/archive/catalog/root) или 'all' (по умолчанию)")
    ap.add_argument("--pages", type=int, default=1, help="сколько страниц забрать (0 = все)")
    ap.add_argument("--delay", type=float, default=0.3, help="пауза между запросами, сек")
    ap.add_argument("--out", help="сохранить результат в JSON")
    ap.add_argument("--max-print", type=int, default=10,
                    help="сколько листов показать (держать небольшим ради экономии контекста)")
    args = ap.parse_args(argv)

    res = run(args.text, args.archive if args.archive != "all" else None, args.pages or None, args.delay)
    print(f"Запрос: «{args.text}» | архив: {res['archive']} | всего документов: {res['total_docs']} "
          f"| страниц: {res['total_pages']} | получено записей: {len(res['items'])}", file=sys.stderr)

    by_np = {}
    for r in res["items"]:
        by_np.setdefault(r["namepath"], []).append(r)

    for np_, rows in list(by_np.items())[: args.max_print]:
        r = rows[0]
        print(f"\n• {np_} | {r['year']} | {'STRUCT ' if r['structured'] else ''}{r['path'][:140]}")
        if r.get("url"):
            print(f"    лист: {r['url']}")
        for sn in list(dict.fromkeys(x["snippet"] for x in rows))[:2]:
            print(f"    {sn[:200]}")

    if args.out:
        out = Path(args.out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nСохранено: {out} ({len(res['items'])} записей)", file=sys.stderr)

    if res["errors"]:
        for e in res["errors"]:
            print(
                f"\nОШИБКА ИСТОЧНИКА: {e.get('message')} (запрос «{args.text}», стр. {e.get('page')})\n"
                f"  Прямая ссылка для ручного открытия: {e.get('url')}",
                file=sys.stderr,
            )
        print(f"Подробности: {Path(__file__).resolve().parent.parent / 'research' / 'data' / 'search-errors.log'}",
              file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
