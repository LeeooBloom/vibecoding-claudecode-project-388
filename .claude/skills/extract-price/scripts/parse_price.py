#!/usr/bin/env python3
"""Извлекает подтверждённую цену из сохранённого HTML."""

import html
from html.parser import HTMLParser
import json
import math
import re
import sys
from urllib.parse import urlsplit

CURRENCY = {
    "₽": "RUB", "р.": "RUB", "руб": "RUB", "руб.": "RUB", "rub": "RUB",
    "$": "USD", "usd": "USD", "€": "EUR", "eur": "EUR",
}
RUB_SITES = {"onetwotrip.com", "kupibilet.ru", "biletyplus.ru", "ozon.ru"}
NUMBER = r"(?:[0-9]{1,3}(?:[ \u00a0\u202f\u2009][0-9]{3})+|[0-9]+)(?:[.,][0-9]{1,2})?"
UNIT = r"(?:₽|руб\.?(?!\w)|р\.|RUB\b|USD\b|EUR\b|\$|€)"
MONEY = re.compile(rf"(?<![\w.,])(?P<number>{NUMBER})\s*(?P<unit>{UNIT})", re.I)
PRICE_LABEL = re.compile(
    r"^(?:цена(?: билета)?|стоимость(?: билета)?|билет)\s*[:—–-]?\s*(?:от\s+)?",
    re.I,
)
RECOMMENDATIONS = re.compile(r"^(?:похожие(?: товары| предложения)?|с этим покупают)\b", re.I)
EXCLUDED = re.compile(
    r"к[еэ]шб[еэ]к|похожи[ех]|с этим покупают|бонус|экономия|"
    r"\bв месяц\b|/\s*мес\b|\bежемесячно\b|\bплат[её]ж\b",
    re.I,
)
CREDIT = re.compile(
    r"\b(?:рассрочк(?:а|у|ой|е|и|ой|ою)|в кредит|оплата частями|"
    r"оплатить частями|платить частями)\b",
    re.I,
)
PAYMENT_BRAND = re.compile(
    r"^(?:ozon\s+рассрочка|плайт|долями|сплит)(?:\s*$|\s*[:—–-]|\s+от\s)",
    re.I,
)


def to_number(value):
    if isinstance(value, bool) or value is None:
        return None
    text = re.sub(r"[ \u00a0\u202f\u2009]", "", str(value).strip())
    if not re.fullmatch(r"[0-9]+(?:[.,][0-9]{1,2})?", text):
        return None
    integer, _, fraction = text.replace(",", ".").partition(".")
    try:
        if fraction and int(fraction):
            amount = float(f"{integer}.{fraction}")
            return amount if math.isfinite(amount) else None
        return int(integer)
    except (ValueError, OverflowError):
        return None


def currency(value):
    if not value:
        return None
    key = str(value).strip().lower()
    return CURRENCY.get(key, key.upper())


class PriceMarkup(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.microdata = {}

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        content = values.get("content")
        if tag == "meta" and content:
            key = values.get("property") or values.get("name")
            if key:
                self.meta.setdefault(key.lower(), content)
        prop = values.get("itemprop") or ""
        if content:
            for name in prop.split():
                self.microdata.setdefault(name.lower(), content)


def json_ld_offers(page):
    def walk(node):
        if isinstance(node, list):
            for entry in node:
                yield from walk(entry)
        elif isinstance(node, dict):
            types = node.get("@type", [])
            if types == "Product" or isinstance(types, list) and "Product" in types:
                offers = node.get("offers")
                for offer in offers if isinstance(offers, list) else [offers]:
                    if isinstance(offer, dict):
                        yield offer
            for value in node.values():
                yield from walk(value)

    for raw in re.findall(
        r'<script\b[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I
    ):
        try:
            yield from walk(json.loads(raw))
        except (ValueError, RecursionError):
            continue


def structured_prices(page, markup):
    for offer in json_ld_offers(page):
        yield offer.get("lowPrice") or offer.get("price"), offer.get("priceCurrency"), "json-ld"
    for prefix in ("product", "og"):
        yield (markup.meta.get(f"{prefix}:price:amount"),
               markup.meta.get(f"{prefix}:price:currency"), "meta")
    yield (markup.microdata.get("lowprice") or markup.microdata.get("price"),
           markup.microdata.get("pricecurrency"), "microdata")


def visible_lines(page):
    page = re.sub(r"<(script|style|noscript|footer|aside|nav)\b[^>]*>.*?</\1\s*>",
                  " ", page, flags=re.S | re.I)
    page = re.sub(r"</(?:div|p|section|article|li|h[1-6]|tr)\s*>|<br\b[^>]*>",
                  "\n", page, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def from_text(lines):
    candidates = set()
    for line in lines:
        if RECOMMENDATIONS.match(line):
            break
        if EXCLUDED.search(line):
            continue
        label = PRICE_LABEL.match(line)
        if not label:
            continue
        amounts = list(MONEY.finditer(line))
        if len(amounts) == 1 and amounts[0].start() == label.end():
            match = amounts[0]
            candidates.add((to_number(match["number"]), currency(match["unit"])))
    if len(candidates) == 1:
        return next(iter(candidates))
    return None, None


def old_price(page):
    m = re.search(
        rf'<(?:s|del|strike)\b[^>]*>\s*({NUMBER})\s*({UNIT})', page, re.I
    )
    if not m:
        m = re.search(
            rf"""class=["'][^"']*(?:old-?price|price-?old|line-through)[^"']*["'][^>]*>\s*({NUMBER})\s*({UNIT})""",
            page, re.I,
        )
    return to_number(m[1]) if m and currency(m[2]) == "RUB" else None


def has_installments(lines, price):
    payment_lines = 0
    for line in lines:
        if re.match(r"^способы оплаты\b", line, re.I):
            payment_lines = 12
        if payment_lines and (CREDIT.fullmatch(line) or PAYMENT_BRAND.match(line)):
            return True
        if CREDIT.search(line) and any(
            to_number(match["number"]) == price and currency(match["unit"]) == "RUB"
            for match in MONEY.finditer(line)
        ):
            return True
        payment_lines = max(0, payment_lines - 1)
    return False


def parse(page, url=None):
    markup = PriceMarkup()
    markup.feed(page)
    lines = visible_lines(page)
    result = {"regular_price": None, "sale_price": None, "has_credit": None,
              "currency": None, "source": None, "error": None}
    text_price, text_currency = from_text(lines)
    structured = list(structured_prices(page, markup))
    for raw_price, code, source in structured:
        price = to_number(raw_price)
        if price:
            code = currency(code)
            break
    else:
        price, code, source = text_price, text_currency, "text"
    if not price:
        result["error"] = "цена на странице не найдена или варианты неоднозначны"
        return result

    host = (urlsplit(url).hostname or "").removeprefix("www.") if url else ""
    if not code:
        codes = {currency(unit) for raw, unit, _ in structured if unit and to_number(raw) == price}
        if text_price == price and text_currency:
            codes.add(text_currency)
        if len(codes) > 1:
            result["error"] = "источники цены указывают разные валюты"
            return result
        if codes:
            code = codes.pop()
    if not code and host in RUB_SITES:
        code = "RUB"
    result.update(currency=code, source=source)
    if code != "RUB":
        result["error"] = f"валюта цены {code}, трекер принимает только RUB" if code else "валюта цены не указана"
        return result

    old = old_price(page)
    result.update(regular_price=old if old and old > price else price,
                  sale_price=price if old and old > price else None,
                  has_credit=has_installments(lines, price))
    return result


def main(argv):
    if not 2 <= len(argv) <= 3:
        sys.exit("usage: parse_price.py page.html [URL]")
    with open(argv[1], encoding="utf-8", errors="replace") as file:
        print(json.dumps(parse(file.read(), argv[2] if len(argv) == 3 else None), ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv)
