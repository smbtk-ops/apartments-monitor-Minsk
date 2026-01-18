#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import time
import random
import sqlite3
import datetime as dt
from typing import Optional, Set, Dict

import requests
from bs4 import BeautifulSoup


DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
)


# ==========================
# УТИЛИТЫ
# ==========================

def env_required(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise SystemExit(f"Не задана переменная окружения {name}")
    return v


def http_get(url: str, session: requests.Session, timeout_s: int = 25) -> str:
    headers = {
        "User-Agent": os.getenv("HTTP_USER_AGENT", DEFAULT_UA),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.7",
        "Connection": "close",
    }
    r = session.get(url, headers=headers, timeout=timeout_s)
    r.raise_for_status()
    return r.text


# ==========================
# БАЗА (SQLite)
# ==========================

def init_db(db_path: str) -> None:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    with sqlite3.connect(db_path) as con:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS seen (
                object_id TEXT PRIMARY KEY,
                first_seen_utc TEXT NOT NULL
            )
            """
        )
        con.commit()


def is_seen(db_path: str, object_id: str) -> bool:
    with sqlite3.connect(db_path) as con:
        cur = con.execute("SELECT 1 FROM seen WHERE object_id = ?", (object_id,))
        return cur.fetchone() is not None


def mark_seen(db_path: str, object_id: str) -> None:
    now = dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    with sqlite3.connect(db_path) as con:
        con.execute(
            "INSERT OR IGNORE INTO seen(object_id, first_seen_utc) VALUES(?, ?)",
            (object_id, now),
        )
        con.commit()


# ==========================
# ПАРСИНГ
# ==========================

def extract_object_ids(html: str) -> Set[str]:
    ids = set(re.findall(r"/rent-flat-for-long/object/(\d+)/", html))
    if ids:
        return ids
    return set(re.findall(r"\bID\s+(\d+)\b", html))


def normalize(text: str) -> str:
    return " ".join(text.replace("\u00A0", " ").split())


def parse_detail(html: str) -> Dict[str, Optional[str]]:
    soup = BeautifulSoup(html, "html.parser")

    data = {
        "title": None,
        "price": None,
        "rooms": None,
        "area_total": None,
        "area_living": None,
        "address": None,
    }

    # Заголовок
    h1 = soup.find("h1")
    if h1:
        data["title"] = normalize(h1.get_text())

    # Цена
    full_text = soup.get_text("\n", strip=True)
    m = re.search(r"(\d[\d\s]*\s*р\./мес\.)", full_text)
    if m:
        data["price"] = normalize(m.group(1))

    # Адрес (обычно под заголовком)
    address_block = soup.find("div", class_=re.compile("address|location", re.I))
    if address_block:
        data["address"] = normalize(address_block.get_text())

    # Характеристики: ищем пары "Название — Значение"
    rows = soup.find_all("div")
    for row in rows:
        text = normalize(row.get_text(" "))
        low = text.lower()

        if "комнат" in low and not data["rooms"]:
            m = re.search(r"(\d+)\s*комнат", low)
            if m:
                data["rooms"] = m.group(1)

        if ("общая" in low or "площадь" in low) and not data["area_total"]:
            m = re.search(r"(\d+([.,]\d+)?)\s*м²", low)
            if m:
                data["area_total"] = m.group(1).replace(",", ".")

        if "жилая" in low and not data["area_living"]:
            m = re.search(r"(\d+([.,]\d+)?)\s*м²", low)
            if m:
                data["area_living"] = m.group(1).replace(",", ".")

    return data


# ==========================
# TELEGRAM
# ==========================

def send_telegram(bot_token: str, chat_id: str, text: str, session: requests.Session) -> None:
    api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": False,
        "parse_mode": "HTML",
    }
    r = session.post(api_url, data=payload, timeout=25)
    r.raise_for_status()


def build_message(object_id: str, detail_url: str, d: Dict[str, Optional[str]]) -> str:
    lines = []
    lines.append("<b>Новая квартира по фильтру</b>")

    if d.get("price"):
        lines.append(f"Цена: <b>{d['price']}</b>")

    if d.get("rooms"):
        lines.append(f"Комнаты: {d['rooms']}")

    if d.get("area_total") or d.get("area_living"):
        at = d.get("area_total") or "?"
        al = d.get("area_living") or "?"
        lines.append(f"Площадь: {at} м² (жилая {al} м²)")

    if d.get("address"):
        lines.append(f"Адрес: {d['address']}")

    if d.get("title"):
        lines.append(d["title"])

    lines.append(f"ID: <code>{object_id}</code>")
    lines.append(detail_url)

    return "\n".join(lines)


# ==========================
# ОСНОВНОЙ ЦИКЛ
# ==========================

def main() -> None:
    search_url = env_required("REALT_SEARCH_URL")
    bot_token = env_required("TG_BOT_TOKEN")
    chat_id = env_required("TG_CHAT_ID")

    db_path = os.getenv("STATE_DB_PATH", "./realt_seen.sqlite3")
    poll_seconds = int(os.getenv("POLL_SECONDS", "300"))
    max_new_per_cycle = int(os.getenv("MAX_NEW_PER_CYCLE", "10"))

    init_db(db_path)

    with requests.Session() as s:
        while True:
            try:
                html = http_get(search_url, s)
                ids = sorted(extract_object_ids(html), reverse=True)

                new_ids = [oid for oid in ids if not is_seen(db_path, oid)]
                if new_ids:
                    new_ids = new_ids[:max_new_per_cycle]

                for oid in new_ids:
                    detail_url = f"https://realt.by/rent-flat-for-long/object/{oid}/"

                    data = {}
                    try:
                        dhtml = http_get(detail_url, s)
                        data = parse_detail(dhtml)
                    except Exception:
                        data = {}

                    msg = build_message(oid, detail_url, data)

                    try:
                        send_telegram(bot_token, chat_id, msg, s)
                    finally:
                        mark_seen(db_path, oid)

                    time.sleep(random.uniform(1.5, 3.0))

            except Exception as e:
                print(f"[ERROR] {dt.datetime.utcnow().isoformat()}Z {type(e).__name__}: {e}", flush=True)

            sleep_for = poll_seconds + random.randint(-10, 10)
            if sleep_for < 30:
                sleep_for = 30
            time.sleep(sleep_for)


if __name__ == "__main__":
    main()
