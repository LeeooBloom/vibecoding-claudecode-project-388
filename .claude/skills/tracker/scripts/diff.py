#!/usr/bin/env python3
"""Сравнивает прошлый и текущий прогон трекера и отбирает значимые изменения.

Использование:
    python3 -I diff.py <прошлый.json | -> <текущий.json|.jsonl> [более-старый.json ...]

  прошлый — файл прогона из tracker-data (JSON-массив); "-" — прошлого прогона нет (первый запуск).
  текущий — запись текущего прогона: JSON-массив или JSON Lines (вывод collect.py).
  Более старые прогоны, если нужны, передаются от нового к старому для восстановления базы из старого формата.

Печатает JSON:
  {
    "first_run": bool,
    "changes":     [...],   # все отличия по полям, по каждому товару
    "significant": [...],   # только значимые — о них уведомлять
    "technical":   [...],   # проблемы сбора: цена не получена / снова доступна
    "snapshot":    [...],   # только при first_run: текущие цены каждого товара
    "run":         [...]    # запись для сохранения, включая базу по URL со сбоями
  }

Правила значимости описаны в KNOWLEDGE.md в корне репозитория. Константы ниже должны совпадать с ним.
"""
import json
import sys

PRICE_THRESHOLD_PCT = 1.0   # KNOWLEDGE.md, п. 1: порог ±1 %
PRICE_MIN_ABS = 10          # KNOWLEDGE.md, п. 1: и не меньше 10 ₽
FIELDS = ("regular_price", "sale_price", "has_credit")


def load_run(path):
    text = open(path, encoding="utf-8").read().strip()
    if not text:
        return []
    if text.startswith("["):
        return json.loads(text)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def pct(old, new):
    return round((new - old) / old * 100, 2) if old else None


def price_event(field, old, new):
    """Событие для числового поля цены; None, если поле не изменилось."""
    if old == new:
        return None
    label = "Обычная цена" if field == "regular_price" else "Цена со скидкой"
    if is_num(old) and is_num(new) and old > 0:
        p = pct(old, new)
        significant = old > 0 and abs(new - old) * 100 >= PRICE_THRESHOLD_PCT * old and abs(new - old) >= PRICE_MIN_ABS
        kind = "price_down" if new < old else "price_up"
        return {"field": field, "kind": kind, "old": old, "new": new, "delta": new - old,
                "delta_pct": p, "significant": significant,
                "reason": f"{label}: {old} → {new} ({p:+.2f} %)"
                          + ("" if significant else f" — ниже порога ±{PRICE_THRESHOLD_PCT:g} % / {PRICE_MIN_ABS} ₽")}
    return {"field": field, "kind": "other", "old": old, "new": new, "significant": False,
            "reason": f"{label}: {old} → {new}"}


def compare_item(url, prev, cur):
    """Возвращает (changes, technical) для одного товара, который есть в обоих прогонах."""
    changes = []
    rp_old, rp_new = prev["regular_price"], cur["regular_price"]
    event = price_event("regular_price", rp_old, rp_new)
    if event:
        changes.append(event)

    # sale_price (п. 2)
    sp_old, sp_new = prev.get("sale_price"), cur.get("sale_price")
    if sp_old is None and is_num(sp_new):
        changes.append({"field": "sale_price", "kind": "sale_started", "old": None, "new": sp_new,
                        "significant": True, "reason": f"Появилась скидка: {sp_new}"
                        + (f" (обычная {rp_new})" if is_num(rp_new) else "")})
    elif is_num(sp_old) and sp_new is None:
        changes.append({"field": "sale_price", "kind": "sale_ended", "old": sp_old, "new": None,
                        "regular_price": rp_new, "significant": True,
                        "reason": f"Скидка закончилась: было {sp_old}, теперь {rp_new}"})
    else:
        ev = price_event("sale_price", sp_old, sp_new)
        if ev:
            changes.append(ev)

    # has_credit (п. 3)
    hc_old, hc_new = bool(prev.get("has_credit")), bool(cur.get("has_credit"))
    if hc_old != hc_new:
        if hc_new:
            changes.append({"field": "has_credit", "kind": "credit_added", "old": False, "new": True,
                            "significant": True, "reason": "Появилась рассрочка"})
        else:
            changes.append({"field": "has_credit", "kind": "credit_removed", "old": True, "new": False,
                            "significant": True, "reason": "Рассрочка пропала"})
    return changes


def successful(row):
    return row and not row.get("error") and is_num(row.get("regular_price"))


def price_fields(row):
    return {field: row.get(field) for field in FIELDS}


def last_success(previous, url, history):
    if successful(previous):
        return price_fields(previous)
    if successful(previous.get("last_success")):
        return price_fields(previous["last_success"])
    for run in history:
        row = run.get(url)
        if row is None:
            break
        if successful(row):
            return price_fields(row)
        if successful(row.get("last_success")):
            return price_fields(row["last_success"])
    return None


def diff(prev_run, cur_run, older_runs=()):
    first_run = prev_run is None
    prev = {row["url"]: row for row in prev_run or ()}
    cur = {row["url"]: row for row in cur_run}
    history = [{row["url"]: row for row in run} for run in older_runs]
    changes, significant, technical, run = [], [], [], []

    for url, current in cur.items():
        previous = prev.get(url)
        base = last_success(previous, url, history) if previous is not None else None
        row = {"url": url, **price_fields(current), "error": current.get("error")}
        if not successful(current):
            error = row["error"] or "цена не получена"
            row.update(regular_price=None, sale_price=None, has_credit=None, error=error)
            if base:
                row["last_success"] = base
            technical.append({"url": url, "kind": "price_missing",
                              "old": base["regular_price"] if base else None,
                              "reason": error})
        run.append(row)

        if first_run:
            continue
        if previous is None:
            item = {"url": url, "kind": "new_item", "significant": True,
                    "reason": "Новый товар", "current": price_fields(row)}
            changes.append(item)
            significant.append(item)
        elif successful(current):
            if not successful(previous):
                technical.append({"url": url, "kind": "price_back",
                                  "new": row["regular_price"],
                                  "reason": "Сравнение с последней успешной ценой" if base
                                            else "Прошлой успешной цены нет"})
            if base:
                fields = compare_item(url, base, current)
                if fields:
                    changes.append({"url": url, "fields": fields})
                    sig = [field for field in fields if field["significant"]]
                    if sig:
                        significant.append({"url": url, "fields": sig})

    for url, previous in prev.items():
        if url not in cur:
            base = last_success(previous, url, history)
            item = {"url": url, "kind": "removed_item", "significant": True,
                    "reason": "Товар пропал из списка",
                    "previous": base or price_fields(previous)}
            changes.append(item)
            significant.append(item)

    result = {"first_run": first_run, "changes": changes, "significant": significant,
              "technical": technical, "run": run}
    if first_run:
        result["snapshot"] = [{"url": row["url"], **price_fields(row)} for row in run]
    return result


def main(argv):
    if len(argv) < 3:
        sys.exit("usage: diff.py <прошлый.json|-> <текущий.json|.jsonl> [более-старый.json ...]")
    prev_run = None if argv[1] == "-" else load_run(argv[1])
    older_runs = [load_run(path) for path in argv[3:]]
    print(json.dumps(diff(prev_run, load_run(argv[2]), older_runs), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(sys.argv)
