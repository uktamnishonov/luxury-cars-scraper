"""
Письмо о ежедневном запуске: коротко, что изменилось на сайте.
Вызывается из run_pipeline.py на сервере; при ошибке там отправляется простое письмо.
"""

import hashlib
import json
import re
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from typing import Optional, Tuple

SITE_URL = "https://rich-holding.com"
STATE_NAME = "last_report.json"  # Автомобили прошлого успешного запуска
HELD_NAME = "held_email.json"  # Письмо о сбое: сторож отправит его, если повторы не помогут
NEXT = "<!--next-->"
GREEN, RED, YELLOW = "#15803d", "#b91c1c", "#facc15"

SOURCES = ("Encar", "Bobaedream")
# Меняются без изменений в самом автомобиле
IGNORED = ("parsed_at", "modifyDateTime", "price", "id", "url")

FAILURES = {
    "Scraping": "The cars could not be collected. The usual reason is that the VPN is on, or the server has no internet.",
    "Filtering": "The cars were collected, but sorting them failed.",
    "Import": "The cars were collected, but they could not be saved to the website.",
}


DATABASE = "Website database (Supabase)"
FAILED_STEPS = {
    "Import": [("✅", "Collecting cars", "done"), ("❌", DATABASE, "saving failed")],
}


def load_cars(path: Path) -> dict:
    cars = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)["details"]
            cars[str(d["id"])] = {
                "plate": d.get("vehnumber"),
                "name": f"{d.get('brand')} {d.get('model')} {d.get('year')}",
                "price": d.get("price"),
                "url": d.get("url") or "",
                "rest": hashlib.md5(
                    json.dumps({k: v for k, v in d.items() if k not in IGNORED}, sort_keys=True).encode()
                ).hexdigest(),
                "source": "Bobaedream" if str(d["id"]).startswith("bobae-") else "Encar",
            }
    return cars


def compare(now: dict, before: dict) -> dict:
    """Числа по каждому сайту и самые большие снижения цены"""
    # При повторной публикации ID меняется, номер автомобиля остается
    unlisted = {car["plate"]: k for k, car in before.items() if k not in now and car["plate"]}
    pairs = {}
    for k, car in now.items():
        old = k if k in before else unlisted.pop(car["plate"], None)
        if old:
            pairs[k] = old
    matched = set(pairs.values())
    both = [(now[k], before[old]) for k, old in pairs.items()]
    priced = [(car, old["price"]) for car, old in both if old["price"] and car["price"] and car["price"] != old["price"]]
    updated = [car for car, old in both if car["price"] == old["price"] and car["rest"] != old["rest"]]

    def count(cars) -> dict:
        sources = [car["source"] for car in cars]
        return {source: sources.count(source) for source in SOURCES}

    drops = sorted((c for c in priced if c[0]["price"] < c[1]), key=lambda c: c[0]["price"] - c[1])
    return {
        "New": count(car for k, car in now.items() if k not in pairs),
        "Sold or removed": count(car for k, car in before.items() if k not in matched),
        "Price changed": count(car for car, _ in priced),
        "Other details updated": count(updated),
        "drops": {source: [c for c in drops if c[0]["source"] == source][:3] for source in SOURCES},
    }


def _won(price: int) -> str:
    return f"₩{price / 100:,.1f}M".replace(".0M", "M")  # Цена хранится в 10 000 вон


def _clean(text: str) -> str:
    """Письмо уходит наружу: без ключей и адресов, не длиннее пары строк"""
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+|\beyJ\S+|\b[A-Za-z0-9_-]{32,}\b", "[hidden]", text)
    text = re.sub(r"(?i)\b(password|token|key|secret)\b(\W+)\S+", r"\1\2[hidden]", text)
    return text if len(text) <= 300 else text[:300] + "..."


def find_error(log: str) -> str:
    """Последняя содержательная ошибка в логе"""
    found = blocked = ""
    for line in log.splitlines():
        # Убираем даты, имена модулей и уровень в начале строки
        line = re.sub(r"^(?:\s*\d{4}-\d\d-\d\d [\d:,]+ - (?:[\w.]+ - )?[A-Z]+ - )+", lambda m: "ERROR " if "ERROR" in m[0] else "", line).strip()
        if re.search(r"exit code|phase failed|file found|Email ", line):
            continue
        if line.startswith("ERROR ") or re.match(r"❌|[\w.]*(?:Error|Exception)\b", line):
            text = re.sub(r"^(?:ERROR )?(?:❌ )?(?:.*берем прежние данные: )?", "", line)
            # Итог "N ошибок подряд" не называет причину, она в предыдущей ошибке
            if "ошибок подряд" in text:
                blocked = "Stopped after too many errors in a row. Last one: "
            else:
                found = text
    return _clean(blocked + found)


# Порядок важен: первая подходящая причина
MEANINGS = (
    (r"getaddrinfo|resolve|unreachable|ENOTFOUND", "The server could not reach the internet or find the site."),
    (r"\b407\b|proxy", "A VPN or proxy is blocking the connection. Turn it off on the server."),
    (r"\b429\b|too many requests", "The site says we sent too many requests. It should work again later."),
    (r"\b(401|403|404)\b", "The site refused our request. Often the VPN is on, or the site is blocking the server."),
    (r"\b5\d\d\b", "The site itself is having problems. It is usually temporary."),
    (r"time[d ]*out", "The site took too long to answer. It is usually temporary."),
    (r"connection|RemoteDisconnected|fetch failed", "The connection was lost. It is usually temporary."),
    (r"пуст|неожиданн", "The site sent an unexpected page. It may be blocking us or have changed its design."),
)


def explain(error: str) -> str:
    text = re.sub(r"\[\d+/\d+\]|\bID \d+", "", error)  # Номера автомобилей - не коды ошибок
    return next((meaning for pattern, meaning in MEANINGS if re.search(pattern, text, re.I)), "")


def _inline_error(error: str) -> str:
    if not error:
        return "The log does not say why."
    return f"{explain(error)} <span style=\"color:#52525b;font-size:13px;\">({escape(error)})</span>".strip()


def _error_block(error: str) -> str:
    if not error:
        return ""
    return (
        f'<p style="margin:16px 0 4px;"><b>What went wrong:</b> {explain(error) or "see the message below."}</p>'
        '<p style="margin:0;padding:10px;background:#f4f4f5;border-radius:8px;font-family:monospace;'
        f'font-size:13px;word-break:break-word;">{escape(error)}</p>'
    )


def _table(rows: dict) -> str:
    def line(cells, style: str) -> str:
        return "<tr>" + "".join(
            f'<td align="{"right" if i else "left"}" style="padding:8px 4px;border-bottom:1px solid #e4e4e7;{style}">{cell}</td>'
            for i, cell in enumerate(cells)
        ) + "</tr>"

    body = line(["", *SOURCES, "Total"], "font-size:12px;color:#52525b;")
    for name, counts in rows.items():
        numbers = [counts[source] for source in SOURCES]
        bold = "font-weight:bold;" if name == "On the website" else ""
        body += line([name, *(f"{n:,}" for n in (*numbers, sum(numbers)))], bold)
    return f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="font-size:15px;">{body}</table>'


def _lines(lines: list) -> str:
    return '<p style="margin:16px 0 0;">' + "<br>".join(
        f"{icon} <b>{name}:</b> {text}" for icon, name, text in lines
    ) + "</p>"


def _site_log(log: str, source: str) -> str:
    """Сайты собираются одновременно, их строки в логе перемешаны"""
    lines = log.split("PHASE 2")[0].splitlines()
    return "\n".join(line for line in lines if ("bobaedream" in line.lower()) == (source == "Bobaedream"))


def _outage(log: str, source: str) -> str:
    """Почему сайт не удалось собрать. Пусто, если удалось"""
    return _inline_error(find_error(_site_log(log, source))) if f"{source} недоступен" in log else ""


def _site_status(log: str, source: str) -> Tuple[bool, str, str]:
    reason = _outage(log, source)
    if reason:
        return False, source, f"failed, earlier cars kept. {reason}"
    # Сайт ответил, но часть списков или автомобилей осталась с прежними данными
    own = _site_log(log, source)
    if re.search(r"Не обновлены: [1-9]|Неполный список|ERROR - Bobaedream \[", own):
        return False, source, f"partly collected, earlier data kept for the rest. {_inline_error(find_error(own))}"
    return True, source, "collected"


def _statuses(log: str, total: int) -> Tuple[str, bool]:
    saved = re.findall(r"Success: (\d+)", log)
    errors = re.findall(r"Errors: (\d+)", log)
    if saved and errors:
        supabase = f"{int(saved[-1]):,} of {int(saved[-1]) + int(errors[-1]):,} cars saved"
        supabase_ok = errors[-1] == "0"
    else:
        supabase, supabase_ok = f"{total:,} cars sent", True
    lines = [*(_site_status(log, source) for source in SOURCES), (supabase_ok, DATABASE, supabase)]
    same = re.search(r"уже есть на Encar: (\d+)", log)
    if same:
        ok, name, text = lines[1]
        lines[1] = (ok, name, f"{text}{'' if text.endswith('.') else '.'} {int(same[1]):,} of its cars are also on Encar, so they are shown once.")
    return _lines([("✅" if ok else "⚠️", name, text) for ok, name, text in lines]), all(ok for ok, _, _ in lines)


def _page(color: str, title: str, content: str) -> str:
    return (
        '<html><head><meta name="viewport" content="width=device-width"></head><body style="margin:0;padding:16px;background:#e4e4e7;font-family:Arial,sans-serif;">'
        '<table role="presentation" align="center" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:520px;background:#ffffff;border-radius:12px;">'
        f'<tr><td style="padding:20px 24px;background:{color};border-radius:12px 12px 0 0;color:{"#18181b" if color == YELLOW else "#ffffff"};">'
        '<div style="font-size:13px;">Rich Holding daily cars</div>'
        f'<div style="font-size:20px;font-weight:bold;">{escape(title)}</div></td></tr>'
        f'<tr><td style="padding:20px 24px;font-size:15px;line-height:1.5;color:#27272a;">{content}</td></tr>'
        "</table></body></html>"
    )


def _success(cars: dict, changes: Optional[dict], stats: dict, log: str, now: datetime) -> Tuple[str, str]:
    statuses, all_ok = _statuses(log, len(cars))
    subject = f"{'✅' if all_ok else '⚠️'} {len(cars):,} cars on the website"
    sources = [car["source"] for car in cars.values()]
    rows = {"On the website": {source: sources.count(source) for source in SOURCES}}
    drops = {}
    if changes:
        drops = changes.pop("drops")
        rows.update(changes)
        new, removed = (sum(changes[k].values()) for k in ("New", "Sold or removed"))
        subject += f": {new:,} new, {removed:,} removed"
    parts = [_table(rows), statuses]
    for source, cheaper in drops.items():
        if not cheaper:
            continue
        items = "".join(
            f'<li><a href="{escape(car["url"])}" style="color:#1d4ed8;">{escape(car["name"])}</a>: '
            f"{_won(old)} → <b>{_won(car['price'])}</b></li>"
            for car, old in cheaper
        )
        parts.append(
            f'<p style="margin:16px 0 4px;"><b>Biggest price drops on {source}</b></p>'
            f'<ul style="margin:0;padding-left:20px;">{items}</ul>'
        )

    minutes = round((now - datetime.fromisoformat(stats["start_time"])).total_seconds() / 60)
    parts.append(
        NEXT + f'<p style="font-size:13px;color:#52525b;">Took {minutes} min. Next run: {_next_run(now)} Korean time.</p>'
        f'<p><a href="{SITE_URL}/collections" style="color:#1d4ed8;">Open the website</a></p>'
    )
    return subject, _page(GREEN if all_ok else YELLOW, f"{len(cars):,} cars are on the website", "".join(parts))


def _next_run(now: datetime) -> str:
    run = now.replace(hour=8, minute=0, second=0, microsecond=0)
    if run <= now:
        run += timedelta(days=1)
    return f"{run:%d %b}, 08:00"


def needs_retry(log: str) -> bool:
    """Запуск не удался или один из сайтов не ответил. По этому же правилу сторож перезапускает задачу"""
    return "PIPELINE COMPLETED SUCCESSFULLY" not in log or any(f"{site} недоступен" in log for site in SOURCES)


def build(
    subject: str, body: str, stats: Optional[dict], details_dir: Path, log_file: Path
) -> Optional[Tuple[str, str]]:
    """Возвращает тему и HTML письма. None = письмо отложено, сначала сторож повторит запуск"""
    now = datetime.now()
    state = log_file.parent / STATE_NAME
    held = log_file.parent / HELD_NAME

    def hold(email: Tuple[str, str], cars: Optional[dict] = None) -> None:
        data = {"date": f"{now:%Y-%m-%d}", "email": email, "cars": cars}
        held.write_text(json.dumps(data, ensure_ascii=False), "utf-8")

    if subject == "Pipeline Completed Successfully":
        cars = load_cars(max(details_dir.glob("filtered_cars_*.jsonl"), key=lambda p: p.stat().st_mtime))
        before = json.loads(state.read_text("utf-8")) if state.exists() else None
        log = log_file.read_text("utf-8", errors="replace")
        result = _success(cars, before and compare(cars, before), stats, log, now)
        if needs_retry(log):
            return hold(result, cars)
        held.unlink(missing_ok=True)
        state.write_text(json.dumps(cars, ensure_ascii=False), "utf-8")
        return result

    kind = subject.rsplit(" - ", 1)[-1]
    # Сторож пишет из нового процесса с пустым логом, ошибка - в логе запуска
    logs = [p for p in sorted(log_file.parent.glob("pipeline_*.log")) if p.stat().st_size]
    source = log_file if log_file.exists() and log_file.stat().st_size else (logs[-1] if logs else None)
    log = source.read_text("utf-8", errors="replace") if source else ""
    error = _error_block(find_error(log))
    if subject.startswith("Pipeline Watchdog"):
        text = escape(body).replace("\n", "<br>")
        saved = json.loads(held.read_text("utf-8")) if held.exists() else None
        if kind in ("Gave Up", "Encar Unreachable") and saved and saved["date"] == f"{now:%Y-%m-%d}":
            # Следующее письмо считает изменения от этого
            if saved["cars"]:
                state.write_text(json.dumps(saved["cars"], ensure_ascii=False), "utf-8")
            title, html = saved["email"]
            return title, html.replace(NEXT, f"<p><b>What happens next:</b> {text}</p>")
        return f"⚠️ {kind}", _page(YELLOW, kind, f"<p>{text}</p>" + (error if kind == "Gave Up" else ""))

    text = FAILURES.get(kind, body)
    steps = FAILED_STEPS.get(kind, [])
    if kind == "Scraping":
        reasons = {site: _outage(log, site) for site in SOURCES}
        steps = [("❌", site, f"failed. {why}") if why else ("➖", site, "not finished") for site, why in reasons.items()]
        steps.append(("➖", DATABASE, "not changed"))
        if all(reasons.values()):
            text = "Neither Encar nor Bobaedream could be collected. The usual reason is that the VPN is on, or the server has no internet."
            error = ""  # Обе причины уже в строках выше
    content = (
        f"<p>{escape(text)}</p>{_lines(steps)}{error}"
        "<p><b>Your website:</b> it should still show the earlier cars.</p>"
        f"{NEXT}"
        "<p><b>What you can check:</b> the server is online and its VPN is off.</p>"
        f'<p style="font-size:12px;color:#52525b;">Full log on the server: {escape(log_file.name)}</p>'
    )
    return hold((f"❌ Daily run failed: {kind.lower()}", _page(RED, "Today's run did not finish", content)))
