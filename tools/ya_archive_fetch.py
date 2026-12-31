#!/usr/bin/env python3
"""Скачать скан листа из «Яндекс. Поиска по архивам» (только бесплатный просмотр).

Пример:
    # по UUID листа (поле sheet_id в JSON, который сохраняет ya_archive_search.py)
    python3 tools/ya_archive_fetch.py <sheet_id> \
        research/scans/1928-ivanov-rozhdenie.jpg

    # или по namepath решения: скрипт сам найдёт UUID через поиск по запросу
    python3 tools/ya_archive_fetch.py --query "Иванов" \
        --namepath "<архив>/<фонд>-<опись>-<дело>-<лист>.jpg" \
        --out research/scans/1928-ivanov-rozhdenie.jpg

Как это работает (на момент написания):
  - POST /archive/api/image-grant с {"nodeId": <id>, "type": "original"} возвращает
    подписанный url и токен;
  - сам файл отдаётся по url с заголовком X-Archive-Image-Token.
  - Это те же бесплатные сканы, что открываются в просмотрщике сайта; ничего платного.

Ошибки источников (401/403 капча, 429, 5xx, таймаут, обрыв, неожиданный ответ) не пропускаются:
до 2 повторов, затем запись в research/data/search-errors.log, прямая ссылка для ручного
открытия в stderr и код возврата 2. Если лист не найден в выдаче — код 3 и ссылка на поиск.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from archive_common import (  # noqa: E402
    ArchiveError,
    archive_request,
    fail,
    manual_search_url,
    manual_sheet_url,
)
from ya_archive_search import fetch_page  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TOOL = "ya_archive_fetch"


class SheetNotFound(Exception):
    def __init__(self, message: str, url: str):
        super().__init__(message)
        self.url = url


def find_by_namepath(query: str, namepath: str, archive_id: str | None = None) -> dict:
    """Ищет лист по namepath в выдаче и возвращает {id, parent_id, sheet_page, url}."""
    ctx = {"query": query, "archive_id": archive_id, "namepath": namepath}
    first = fetch_page(query, 1, archive_id, tool=TOOL)
    pages = first.get("totalPages") or 1
    pages = max(1, min(int(pages), 50))
    for page in range(1, pages + 1):
        pp = first if page == 1 else fetch_page(query, page, archive_id, tool=TOOL)
        for it in pp.get("items") or []:
            if it.get("namepath") == namepath:
                parent_id = it.get("parentId")
                sheet_page = it.get("sheetPageNumber")
                return {
                    "id": it["id"],
                    "parent_id": parent_id,
                    "sheet_page": sheet_page,
                    "url": manual_sheet_url(parent_id, sheet_page),
                    "search_url": manual_search_url(query, page, archive_id),
                }
        if not (pp.get("items") or []):
            break
    raise SheetNotFound(
        f"Не найден лист {namepath} в результатах запроса «{query}»",
        manual_search_url(query, 1, archive_id),
    )


def fetch_original(node_id: str, out: Path, *, manual_url: str | None = None) -> None:
    ctx = {"sheet_id": node_id}
    if manual_url:
        ctx["manual_url"] = manual_url
    shown = manual_url or f"https://ya.ru/archive/catalog/root (лист sheet_id={node_id})"
    grant_headers = {
        "Content-Type": "application/json",
        "Origin": "https://ya.ru",
        "Referer": "https://ya.ru/archive/",
    }
    raw, _ = archive_request(
        "https://ya.ru/archive/api/image-grant",
        tool=TOOL,
        context=ctx,
        public_url=shown,
        data=json.dumps({"nodeId": node_id, "type": "original"}).encode(),
        headers=grant_headers,
        timeout=30,
    )
    try:
        grant = json.loads(raw)
    except Exception as e:  # noqa: BLE001
        raise fail(
            f"image-grant вернул не JSON: {e}", url=shown, tool=TOOL,
            kind="unexpected_response", context=ctx,
        ) from e
    if not grant.get("url") or not grant.get("token"):
        raise fail(
            f"image-grant не дал ссылку/токен: {grant}", url=shown, tool=TOOL,
            kind="unexpected_response", context=ctx,
        )
    url = grant["url"]
    if url.startswith("/"):
        url = "https://ya.ru" + url
    data, headers = archive_request(
        url,
        tool=TOOL,
        context=ctx,
        public_url=shown,
        headers={"Referer": "https://ya.ru/archive/", "X-Archive-Image-Token": grant["token"]},
        timeout=180,
    )
    ctype = headers.get("Content-Type") or headers.get("content-type")
    if "image" not in (ctype or ""):
        raise fail(
            f"Неожиданный Content-Type: {ctype} ({len(data)} байт)", url=shown, tool=TOOL,
            kind="unexpected_response", context=ctx,
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f"Сохранено: {out} ({len(data)} байт, {ctype})", file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Скачать скан листа из Яндекс. Поиска по архивам")
    ap.add_argument("sheet_id", nargs="?", help="UUID листа (sheet_id)")

    ap.add_argument("--query", help="поисковый запрос для поиска UUID по namepath")
    ap.add_argument("--namepath", help="namepath листа в выдаче, например <архив>/<фонд>-<опись>-<дело>-<лист>.jpg")
    ap.add_argument("--archive", default="all", help="ID узла каталога архива или 'all' (по умолчанию)")
    ap.add_argument("--parent-id", help="parentId листа (для прямой ссылки при sheet_id)")
    ap.add_argument("--sheet-page", type=int, help="sheetPageNumber листа (для прямой ссылки при sheet_id)")
    ap.add_argument("--out", required=True, help="куда сохранить JPEG (относительно корня проекта или абсолютно)")
    args = ap.parse_args(argv)

    manual_url = manual_sheet_url(args.parent_id, args.sheet_page)
    try:
        if args.sheet_id:
            sheet_id = args.sheet_id
        elif args.query and args.namepath:
            aid = None if args.archive == "all" else args.archive
            info = find_by_namepath(args.query, args.namepath, aid)
            sheet_id = info["id"]
            manual_url = info["url"] or manual_url
        else:
            ap.error("нужен либо sheet_id, либо --query и --namepath")

        out = Path(args.out)
        if not out.is_absolute():
            out = ROOT / out
        fetch_original(sheet_id, out, manual_url=manual_url)
    except ArchiveError as e:
        print(
            f"\nОШИБКА ИСТОЧНИКА: {e.message}\n"
            f"  Прямая ссылка для ручного открытия: {e.url}",
            file=sys.stderr,
        )
        print(f"Подробности: {ROOT / 'research' / 'data' / 'search-errors.log'}", file=sys.stderr)
        sys.exit(2)
    except SheetNotFound as e:
        print(
            f"\nЛИСТ НЕ НАЙДЕН: {e}\n  Проверьте выдачу вручную: {e.url}",
            file=sys.stderr,
        )
        sys.exit(3)


if __name__ == "__main__":
    main()
