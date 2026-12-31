#!/usr/bin/env python3
"""Общие утилиты для скриптов «Яндекс. Поиска по архивам» (S02, docs/03-sources.md).

- запросы с повторами (5xx / 429 / таймаут / обрыв);
- ошибки 401/403 (SmartCaptcha, антибот) и прочие сбои не пропускаются молча:
  пишутся в research/data/search-errors.log (JSONL) + прямая ссылка для ручного открытия;
- единые ссылки для ручного открытия: страница поиска и лист в каталоге.
"""
from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_PATH = ROOT / "research" / "data" / "search-errors.log"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
RETRY_STATUSES = {429, 500, 502, 503, 504}
ANTIBOT_STATUSES = {401, 403}
MAX_ATTEMPTS = 3
BACKOFF = 2.0

CAPTCHA_MARKERS = (
    "smartcaptcha",
    "showcaptcha",
    "captcha",
    "не робот",
    "подтвердите, что вы",
    "i'm not a robot",
)


class ArchiveError(Exception):
    """Сбой источника (сеть, HTTP, капча, неожиданная страница)."""

    def __init__(
        self,
        message: str,
        *,
        url: str | None,
        code: int | None = None,
        kind: str = "error",
        context: dict | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.url = url
        self.code = code
        self.kind = kind
        self.context = context or {}

    def to_dict(self) -> dict:
        d = dict(self.context)
        d.update({"url": self.url, "code": self.code, "kind": self.kind, "message": self.message})
        return d


def manual_search_url(text: str, page: int = 1, archive_id: str | None = None) -> str:
    params = {"text": text, "pageNum": page}
    if archive_id:
        params["archiveId"] = archive_id
    return "https://ya.ru/archive/search?" + urllib.parse.urlencode(params)


def manual_sheet_url(parent_id: str | None, sheet_page) -> str | None:
    if not parent_id or sheet_page in (None, ""):
        return None
    return f"https://ya.ru/archive/catalog/{parent_id}/{sheet_page}"


def _looks_like_captcha(text: str) -> bool:
    low = text.lower()
    return any(m in low for m in CAPTCHA_MARKERS)


def record_error(err: ArchiveError, tool: str) -> dict:
    """Пишет ошибку источника в research/data/search-errors.log (JSONL) и возвращает запись."""
    rec = {"time": datetime.now().isoformat(timespec="seconds"), "tool": tool, **err.to_dict()}
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def fail(message: str, *, url: str | None, tool: str, kind: str, code: int | None = None,
         context: dict | None = None) -> ArchiveError:
    err = ArchiveError(message, url=url, code=code, kind=kind, context=context)
    record_error(err, tool)
    return err


def archive_request(
    url: str,
    *,
    tool: str,
    context: dict | None = None,
    public_url: str | None = None,
    data: bytes | None = None,
    headers: dict | None = None,
    timeout: float = 40,
    attempts: int = MAX_ATTEMPTS,
    backoff: float = BACKOFF,
) -> tuple[bytes, dict]:
    """HTTP-запрос с повторами. Возвращает (тело, заголовки).

    При окончательной ошибке пишет запись в search-errors.log и бросает ArchiveError.
    В ArchiveError.url — ссылка для ручного открытия (public_url или url).
    """
    ctx = dict(context or {})
    hdrs = {"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"}
    hdrs.update(headers or {})
    shown_url = public_url or url
    last: ArchiveError | None = None

    for attempt in range(1, attempts + 1):
        try:
            req = urllib.request.Request(
                url, data=data, headers=hdrs, method="POST" if data is not None else "GET"
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read(8192)
            except Exception:  # noqa: BLE001
                pass
            text = body.decode("utf-8", "replace")
            captcha = _looks_like_captcha(text)
            if captcha or e.code in ANTIBOT_STATUSES:
                kind = "captcha/antibot"
            elif e.code == 429:
                kind = "rate_limit"
            elif e.code >= 500:
                kind = "http_5xx"
            else:
                kind = "http_4xx"
            note = " (капча/антибот)" if captcha else ""
            last = ArchiveError(
                f"HTTP {e.code} {e.reason}{note}",
                url=shown_url, code=e.code, kind=kind, context=ctx,
            )
            retryable = e.code in RETRY_STATUSES
            if retryable and attempt < attempts:
                time.sleep(backoff * attempt)
                continue
            break
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
            reason = getattr(e, "reason", e)
            last = ArchiveError(
                f"Сетевая ошибка: {type(e).__name__}: {reason}",
                url=shown_url, code=None, kind="network", context=ctx,
            )
            if attempt < attempts:
                time.sleep(backoff * attempt)
                continue
            break

    assert last is not None
    record_error(last, tool)
    raise last


def parse_next_data(raw: bytes, *, url: str, tool: str, context: dict | None = None) -> dict:
    """Достаёт props.pageProps из HTML страницы S02. При сбое — лог и ArchiveError."""
    text = raw.decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)</script>', text)
    if not m:
        captcha = _looks_like_captcha(text)
        kind = "captcha/antibot" if captcha else "unexpected_page"
        msg = "Не найден __NEXT_DATA__ — неожиданная страница" + (" (капча/антибот)" if captcha else "")
        raise fail(msg, url=url, tool=tool, kind=kind, context=context)
    try:
        data = json.loads(m.group(1))
        return data["props"]["pageProps"]
    except Exception as e:  # noqa: BLE001
        raise fail(
            f"Не удалось разобрать __NEXT_DATA__: {e}", url=url, tool=tool,
            kind="unexpected_page", context=context,
        ) from e
