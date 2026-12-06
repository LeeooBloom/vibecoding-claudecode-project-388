#!/usr/bin/env python3
"""Загружает страницы по очереди и печатает одну строку JSON на URL."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit, urlunsplit
import importlib.util

HERE = Path(__file__).resolve().parent
PARSER = HERE.parent.parent / "extract-price" / "scripts" / "parse_price.py"
spec = importlib.util.spec_from_file_location("parse_price", PARSER)
parser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parser)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)


def urls(path):
    if path:
        text = Path(path).read_text(encoding="utf-8")
    else:
        text = (HERE.parent / "SKILL.md").read_text(encoding="utf-8")
        text = text.split("<!-- urls:start -->", 1)[1].split("<!-- urls:end -->", 1)[0]
    seen = set()
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith(("#", "```")):
            continue
        parts = urlsplit(raw)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError(f"Некорректная HTTP(S) ссылка: {raw}")
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        if url not in seen:
            seen.add(url)
            yield url


def download(url, cookies):
    error = None
    for wait in (0, 3, 10):
        if wait:
            time.sleep(wait)
        result = subprocess.run(
            ["curl", "-sSL", "--max-time", "30", "--proto", "=http,https",
             "--proto-redir", "=http,https", "-A", USER_AGENT, "-H", "Accept-Language: ru",
             "-c", str(cookies), "-b", str(cookies), "-w", "\n%{http_code}", "--", url],
            capture_output=True, check=False,
        )
        page, _, status = result.stdout.rpartition(b"\n")
        if result.returncode == 0 and status == b"200" and page.strip():
            return page.decode("utf-8", errors="replace"), None
        code = status.decode("ascii", errors="replace") or "000"
        error = f"страница не загрузилась (HTTP {code}, curl {result.returncode})"
    return None, error


def collect(url, cookies):
    try:
        page, error = download(url, cookies)
        result = parser.parse(page, url) if page is not None else {"error": error}
    except (OSError, ValueError, RecursionError) as exc:
        result = {"error": f"сбой сбора: {exc}"}
    if result["error"]:
        print(f"⚠️ Цена не найдена: {url} — {result['error']}", file=sys.stderr)
    return {
        "url": url,
        "regular_price": result.get("regular_price"),
        "sale_price": result.get("sale_price"),
        "has_credit": result.get("has_credit"),
        "error": result["error"],
    }


def main(argv):
    if len(argv) > 2:
        sys.exit("usage: collect.py [файл-со-ссылками]")
    links = list(urls(argv[1] if len(argv) == 2 else None))
    with TemporaryDirectory(prefix="tracker-") as directory:
        cookies = Path(directory) / "cookies.txt"
        for url in links:
            print(json.dumps(collect(url, cookies), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main(sys.argv)
