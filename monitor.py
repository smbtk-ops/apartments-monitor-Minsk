#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import json
import time
import random
import sqlite3
import datetime as dt
from typing import Optional, Set, Dict, List
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import requests
from bs4 import BeautifulSoup


DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
)

# Часовой пояс для отчётов (Минск UTC+3)
REPORT_HOUR = 12
TIMEZONE_OFFSET = 3


# ==========================
# СТАТИСТИКА ПАРСЕРОВ
# ==========================

@dataclass
class ParserStats:
    """Статистика работы парсера"""
    name: str
    total_checks: int = 0
    successful_checks: int = 0
    failed_checks: int = 0
    total_listings_found: int = 0
    new_listings_sent: int = 0
    last_error: Optional[str] = None
    last_error_time: Optional[str] = None
    last_success_time: Optional[str] = None
    last_http_status: Optional[int] = None

    def record_success(self, listings_count: int, new_count: int):
        self.total_checks += 1
        self.successful_checks += 1
        self.total_listings_found += listings_count
        self.new_listings_sent += new_count
        self.last_success_time = dt.datetime.now(dt.UTC).isoformat()
        self.last_error = None
        self.last_http_status = 200

    def record_failure(self, error: str, http_status: Optional[int] = None):
        self.total_checks += 1
        self.failed_checks += 1
        self.last_error = error
        self.last_error_time = dt.datetime.now(dt.UTC).isoformat()
        self.last_http_status = http_status

    def get_status_emoji(self) -> str:
        if self.failed_checks == 0:
            return "✅"
        elif self.successful_checks > self.failed_checks:
            return "⚠️"
        else:
            return "❌"

    def is_likely_banned(self) -> bool:
        """Проверяет, похоже ли на бан по IP"""
        if self.last_http_status in (403, 429, 503):
            return True
        if self.failed_checks >= 3 and self.successful_checks == 0:
            return True
        return False


class StatsManager:
    """Менеджер статистики всех парсеров"""

    def __init__(self):
        self.stats: Dict[str, ParserStats] = {}
        self.start_time = dt.datetime.now(dt.UTC)
        self.last_report_date: Optional[str] = None

    def get_or_create(self, parser_name: str) -> ParserStats:
        if parser_name not in self.stats:
            self.stats[parser_name] = ParserStats(name=parser_name)
        return self.stats[parser_name]

    def reset_daily_stats(self):
        """Сбрасывает счётчики для нового дня"""
        for stats in self.stats.values():
            stats.total_checks = 0
            stats.successful_checks = 0
            stats.failed_checks = 0
            stats.total_listings_found = 0
            stats.new_listings_sent = 0
            stats.last_error = None

    def build_daily_report(self) -> str:
        """Формирует ежедневный отчёт"""
        now = dt.datetime.now(dt.UTC) + dt.timedelta(hours=TIMEZONE_OFFSET)
        lines = [
            f"<b>📊 Ежедневный отчёт парсеров</b>",
            f"<i>{now.strftime('%d.%m.%Y %H:%M')} (UTC+{TIMEZONE_OFFSET})</i>",
            "",
        ]

        all_ok = True
        banned_parsers = []

        for name, stats in self.stats.items():
            emoji = stats.get_status_emoji()
            if stats.is_likely_banned():
                all_ok = False
                banned_parsers.append(name)

            lines.append(f"{emoji} <b>{name.upper()}</b>")
            lines.append(f"   Проверок: {stats.successful_checks}/{stats.total_checks}")
            lines.append(f"   Найдено объявлений: {stats.total_listings_found}")
            lines.append(f"   Отправлено новых: {stats.new_listings_sent}")

            if stats.last_error:
                lines.append(f"   Последняя ошибка: <code>{stats.last_error[:50]}</code>")

            if stats.last_http_status and stats.last_http_status != 200:
                lines.append(f"   HTTP статус: {stats.last_http_status}")

            lines.append("")

        # Итог
        if banned_parsers:
            lines.append(f"⚠️ <b>Возможный бан IP:</b> {', '.join(banned_parsers)}")
        elif all_ok:
            lines.append("✅ <b>Все парсеры работают нормально</b>")

        uptime = dt.datetime.now(dt.UTC) - self.start_time
        hours, remainder = divmod(int(uptime.total_seconds()), 3600)
        minutes, _ = divmod(remainder, 60)
        lines.append(f"\n⏱ Uptime: {hours}ч {minutes}м")

        return "\n".join(lines)

    def should_send_report(self) -> bool:
        """Проверяет, нужно ли отправить отчёт (в 12:00 по местному времени)"""
        now = dt.datetime.now(dt.UTC) + dt.timedelta(hours=TIMEZONE_OFFSET)
        today = now.strftime("%Y-%m-%d")

        if now.hour == REPORT_HOUR and self.last_report_date != today:
            return True
        return False

    def mark_report_sent(self):
        now = dt.datetime.now(dt.UTC) + dt.timedelta(hours=TIMEZONE_OFFSET)
        self.last_report_date = now.strftime("%Y-%m-%d")
        self.reset_daily_stats()


# ==========================
# УТИЛИТЫ
# ==========================

def env_required(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise SystemExit(f"Не задана переменная окружения {name}")
    return v


def env_optional(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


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


def http_get_json(url: str, session: requests.Session, timeout_s: int = 25) -> dict:
    headers = {
        "User-Agent": os.getenv("HTTP_USER_AGENT", DEFAULT_UA),
        "Accept": "application/json",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.7",
    }
    r = session.get(url, headers=headers, timeout=timeout_s)
    r.raise_for_status()
    return r.json()


def normalize(text: str) -> str:
    return " ".join(text.replace("\u00A0", " ").split())


# ==========================
# БАЗА (SQLite)
# ==========================

def init_db(db_path: str) -> None:
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with sqlite3.connect(db_path) as con:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS seen (
                object_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                first_seen_utc TEXT NOT NULL
            )
            """
        )
        con.commit()


def is_seen(db_path: str, object_id: str) -> bool:
    with sqlite3.connect(db_path) as con:
        cur = con.execute("SELECT 1 FROM seen WHERE object_id = ?", (object_id,))
        return cur.fetchone() is not None


def mark_seen(db_path: str, object_id: str, source: str) -> None:
    now = dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat() + "Z"
    with sqlite3.connect(db_path) as con:
        con.execute(
            "INSERT OR IGNORE INTO seen(object_id, source, first_seen_utc) VALUES(?, ?, ?)",
            (object_id, source, now),
        )
        con.commit()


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


# ==========================
# БАЗОВЫЙ КЛАСС ПАРСЕРА
# ==========================

class BaseParser(ABC):
    name: str = "base"

    @abstractmethod
    def fetch_listings(self, session: requests.Session) -> List[Dict]:
        """Возвращает список объявлений с полями: id, url, data"""
        pass

    def build_message(self, listing: Dict) -> str:
        data = listing.get("data", {})
        lines = []
        lines.append(f"<b>[{self.name.upper()}] Новая квартира</b>")

        if data.get("price"):
            lines.append(f"Цена: <b>{data['price']}</b>")

        if data.get("rooms"):
            lines.append(f"Комнаты: {data['rooms']}")

        if data.get("area_total") or data.get("area_living"):
            at = data.get("area_total") or "?"
            al = data.get("area_living") or "?"
            lines.append(f"Площадь: {at} м² (жилая {al} м²)")
        elif data.get("area"):
            lines.append(f"Площадь: {data['area']} м²")

        if data.get("address"):
            lines.append(f"Адрес: {data['address']}")

        if data.get("title"):
            lines.append(data["title"])

        lines.append(f"ID: <code>{listing['id']}</code>")
        lines.append(listing["url"])

        return "\n".join(lines)


# ==========================
# REALT.BY PARSER
# ==========================

class RealtParser(BaseParser):
    name = "realt"

    def __init__(self, search_url: str):
        self.search_url = search_url

    def fetch_listings(self, session: requests.Session) -> List[Dict]:
        html = http_get(self.search_url, session)
        ids = self._extract_ids(html)

        listings = []
        for oid in ids:
            detail_url = f"https://realt.by/rent-flat-for-long/object/{oid}/"
            data = {}
            try:
                dhtml = http_get(detail_url, session)
                data = self._parse_detail(dhtml)
                time.sleep(random.uniform(0.5, 1.0))
            except Exception:
                pass

            listings.append({
                "id": f"realt_{oid}",
                "url": detail_url,
                "data": data,
            })

        return listings

    def _extract_ids(self, html: str) -> Set[str]:
        ids = set(re.findall(r"/rent-flat-for-long/object/(\d+)/", html))
        if ids:
            return ids
        return set(re.findall(r"\bID\s+(\d+)\b", html))

    def _parse_detail(self, html: str) -> Dict[str, Optional[str]]:
        soup = BeautifulSoup(html, "html.parser")

        data = {
            "title": None,
            "price": None,
            "rooms": None,
            "area_total": None,
            "area_living": None,
            "address": None,
        }

        h1 = soup.find("h1")
        if h1:
            data["title"] = normalize(h1.get_text())

        full_text = soup.get_text("\n", strip=True)
        m = re.search(r"(\d[\d\s]*\s*р\./мес\.)", full_text)
        if m:
            data["price"] = normalize(m.group(1))

        address_block = soup.find("div", class_=re.compile("address|location", re.I))
        if address_block:
            data["address"] = normalize(address_block.get_text())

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
# KUFAR PARSER (API)
# ==========================

class KufarParser(BaseParser):
    name = "kufar"

    def __init__(self, api_url: str):
        self.api_url = api_url

    def fetch_listings(self, session: requests.Session) -> List[Dict]:
        response = http_get_json(self.api_url, session)
        ads = response.get("ads", [])

        listings = []
        for ad in ads:
            ad_id = str(ad.get("ad_id", ""))
            if not ad_id:
                continue

            detail_url = ad.get("ad_link", f"https://re.kufar.by/vi/{ad_id}")

            # Извлекаем данные из JSON (цены в копейках/центах)
            price_usd_raw = ad.get("price_usd", "")
            price_byn_raw = ad.get("price_byn", "")

            price_str = ""
            if price_usd_raw:
                try:
                    price_usd = int(price_usd_raw) // 100
                    price_str = f"${price_usd}"
                except (ValueError, TypeError):
                    price_str = f"${price_usd_raw}"
            if price_byn_raw:
                try:
                    price_byn = int(price_byn_raw) // 100
                    byn_str = f"{price_byn} BYN"
                except (ValueError, TypeError):
                    byn_str = f"{price_byn_raw} BYN"
                price_str += f" ({byn_str})" if price_str else byn_str

            # Параметры объявления
            params = {p.get("p"): p.get("v") for p in ad.get("ad_parameters", [])}

            rooms = params.get("rooms", "")
            area = params.get("size", "") or params.get("area", "")

            data = {
                "title": ad.get("subject", ""),
                "price": price_str,
                "rooms": rooms,
                "area": area,
                "address": params.get("address", ""),
            }

            listings.append({
                "id": f"kufar_{ad_id}",
                "url": detail_url,
                "data": data,
            })

        return listings


# ==========================
# ONLINER PARSER
# ==========================

class OnlinerParser(BaseParser):
    name = "onliner"

    def __init__(self, api_url: str):
        self.api_url = api_url

    def fetch_listings(self, session: requests.Session) -> List[Dict]:
        response = http_get_json(self.api_url, session)
        apartments = response.get("apartments", [])

        listings = []
        for apt in apartments:
            apt_id = str(apt.get("id", ""))
            if not apt_id:
                continue

            detail_url = apt.get("url", f"https://r.onliner.by/ak/apartments/{apt_id}")

            price_info = apt.get("price", {})
            price_amount = price_info.get("amount", "")
            price_currency = price_info.get("currency", "USD")
            price_str = f"${price_amount}" if price_currency == "USD" else f"{price_amount} {price_currency}"

            rent_type = apt.get("rent_type", "")
            rooms = ""
            if rent_type:
                m = re.match(r"(\d+)_rooms?", rent_type)
                if m:
                    rooms = m.group(1)

            location = apt.get("location", {})
            address = location.get("address", "")

            data = {
                "price": price_str,
                "rooms": rooms,
                "address": address,
                "owner": "Собственник" if apt.get("contact", {}).get("owner") else "",
            }

            listings.append({
                "id": f"onliner_{apt_id}",
                "url": detail_url,
                "data": data,
            })

        return listings

    def build_message(self, listing: Dict) -> str:
        data = listing.get("data", {})
        lines = []
        lines.append(f"<b>[{self.name.upper()}] Новая квартира</b>")

        if data.get("price"):
            lines.append(f"Цена: <b>{data['price']}</b>")

        if data.get("rooms"):
            lines.append(f"Комнаты: {data['rooms']}")

        if data.get("address"):
            lines.append(f"Адрес: {data['address']}")

        if data.get("owner"):
            lines.append(f"<i>{data['owner']}</i>")

        lines.append(f"ID: <code>{listing['id']}</code>")
        lines.append(listing["url"])

        return "\n".join(lines)


# ==========================
# ОСНОВНОЙ ЦИКЛ
# ==========================

def main() -> None:
    bot_token = env_required("TG_BOT_TOKEN")
    chat_id = env_required("TG_CHAT_ID")

    db_path = env_optional("STATE_DB_PATH", "./apartments_seen.sqlite3")
    poll_seconds = int(env_optional("POLL_SECONDS", "300"))
    max_new_per_cycle = int(env_optional("MAX_NEW_PER_CYCLE", "10"))

    # Инициализация парсеров
    parsers: List[BaseParser] = []

    realt_url = env_optional("REALT_SEARCH_URL")
    if realt_url:
        parsers.append(RealtParser(realt_url))
        print(f"[INFO] Realt.by parser enabled", flush=True)

    kufar_url = env_optional("KUFAR_API_URL")
    if kufar_url:
        parsers.append(KufarParser(kufar_url))
        print(f"[INFO] Kufar parser enabled", flush=True)

    onliner_url = env_optional("ONLINER_API_URL")
    if onliner_url:
        parsers.append(OnlinerParser(onliner_url))
        print(f"[INFO] Onliner parser enabled", flush=True)

    if not parsers:
        raise SystemExit("Не задан ни один URL для парсинга (REALT_SEARCH_URL, KUFAR_API_URL, ONLINER_API_URL)")

    init_db(db_path)

    # Менеджер статистики
    stats_manager = StatsManager()

    with requests.Session() as s:
        # Отправляем сообщение о старте
        try:
            start_msg = f"🚀 <b>Парсер запущен</b>\nАктивные источники: {', '.join(p.name for p in parsers)}"
            send_telegram(bot_token, chat_id, start_msg, s)
        except Exception as e:
            print(f"[ERROR] Failed to send start message: {e}", flush=True)

        while True:
            # Проверяем, нужно ли отправить ежедневный отчёт
            if stats_manager.should_send_report():
                try:
                    report = stats_manager.build_daily_report()
                    send_telegram(bot_token, chat_id, report, s)
                    stats_manager.mark_report_sent()
                    print(f"[INFO] Daily report sent", flush=True)
                except Exception as e:
                    print(f"[ERROR] Failed to send daily report: {e}", flush=True)

            for parser in parsers:
                parser_stats = stats_manager.get_or_create(parser.name)

                try:
                    print(f"[INFO] {dt.datetime.now(dt.UTC).isoformat()}Z Checking {parser.name}...", flush=True)
                    listings = parser.fetch_listings(s)

                    new_listings = [l for l in listings if not is_seen(db_path, l["id"])]
                    new_count = 0

                    if new_listings:
                        new_listings = new_listings[:max_new_per_cycle]
                        print(f"[INFO] Found {len(new_listings)} new listings from {parser.name}", flush=True)

                    for listing in new_listings:
                        msg = parser.build_message(listing)

                        try:
                            send_telegram(bot_token, chat_id, msg, s)
                            new_count += 1
                        finally:
                            mark_seen(db_path, listing["id"], parser.name)

                        time.sleep(random.uniform(1.5, 3.0))

                    # Записываем успех
                    parser_stats.record_success(len(listings), new_count)

                except requests.exceptions.HTTPError as e:
                    http_status = e.response.status_code if e.response else None
                    error_msg = f"HTTP {http_status}: {str(e)[:100]}"
                    parser_stats.record_failure(error_msg, http_status)
                    print(f"[ERROR] {dt.datetime.now(dt.UTC).isoformat()}Z {parser.name}: {error_msg}", flush=True)

                except Exception as e:
                    error_msg = f"{type(e).__name__}: {str(e)[:100]}"
                    parser_stats.record_failure(error_msg)
                    print(f"[ERROR] {dt.datetime.now(dt.UTC).isoformat()}Z {parser.name}: {error_msg}", flush=True)

                # Пауза между парсерами
                time.sleep(random.uniform(2.0, 5.0))

            sleep_for = poll_seconds + random.randint(-10, 10)
            if sleep_for < 30:
                sleep_for = 30
            time.sleep(sleep_for)


if __name__ == "__main__":
    main()
