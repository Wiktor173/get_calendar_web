#!/usr/bin/env python3
import re
import sys
from pathlib import Path
import urllib.request
import json
import yaml

CUSTOMIZE_PATH = Path("/config/includes/calendar/calendar_dictor_cast_1.yml")  # Укажите путь к файлу customize
WWW_ROOT = Path("/config/www")
API_SCHEDULE_URL = "https://aeroterms.ru/ajax/getSchedule.php"

REQUIRED_KEYS = {
    "friendly_name", "web_name", "web_place", "time_delta", "content_zone",
    "offset_0", "offset_1", "offset_2", "offset_3",
    "url_file_mp3_0", "url_file_mp3_1", "url_file_mp3_2", "url_file_mp3_3",
    "url_file_txt_0", "url_file_txt_1", "url_file_txt_2", "url_file_txt_3",
}

def normalize_str(val: str) -> str:
    s = str(val or "").lower().strip()
    s = s.replace("\u00a0", " ").replace("\u2011", "-")
    s = s.replace('"', "").replace("«", "").replace("»", "")
    return re.sub(r"\s+", " ", s)

def check_local_url(url: str) -> tuple[bool, str]:
    if not url:
        return True, "EMPTY"
    if "/local/" not in url:
        return True, "EXTERNAL"
    rel_path = url.split("/local/", 1)[1]
    file_path = WWW_ROOT / rel_path
    if not file_path.exists():
        return False, f"MISSING ({file_path})"
    if file_path.stat().st_size == 0:
        return False, f"ZERO_SIZE ({file_path})"
    return True, "OK"

def main():
    if not CUSTOMIZE_PATH.exists():
        print(f"[ERROR] Файл не найден: {CUSTOMIZE_PATH}")
        sys.exit(1)

    data = yaml.safe_load(CUSTOMIZE_PATH.read_text(encoding="utf-8")) or {}
    customize = data.get("homeassistant", {}).get("customize", data)

    calendars = {}
    errors = 0
    warnings = 0

    print("=== 1. ВАЛИДАЦИЯ СХЕМЫ CUSTOMIZE И МЕДИАФАЙЛОВ ===")
    for entity_id, attrs in customize.items():
        if not entity_id.startswith("calendar.") or entity_id in ("calendar.dictor", "calendar.microphone"):
            continue
        if not isinstance(attrs, dict):
            print(f"[ERROR] {entity_id}: некорректная структура атрибутов")
            errors += 1
            continue

        missing_keys = REQUIRED_KEYS - set(attrs.keys())
        if missing_keys:
            print(f"[ERROR] {entity_id}: отсутствуют обязательные ключи: {sorted(missing_keys)}")
            errors += 1

        # Проверка формата offset и time_delta
        if not re.match(r"^\d{2}:\d{2}:\d{2}$", str(attrs.get("time_delta", ""))):
            print(f"[ERROR] {entity_id}: неверный формат time_delta='{attrs.get('time_delta')}'")
            errors += 1

        for idx in ("1", "3"):
            off = str(attrs.get(f"offset_{idx}", ""))
            if off and not re.match(r"^[+-]\d{2}:\d{2}:\d{2}$", off):
                print(f"[ERROR] {entity_id}: offset_{idx}='{off}' должен содержать знак (+ или -)")
                errors += 1

            mp3_ok, mp3_msg = check_local_url(str(attrs.get(f"url_file_mp3_{idx}", "")))
            if not mp3_ok:
                print(f"[WARN]  {entity_id} (offset_{idx}): MP3 {mp3_msg} -> уйдёт в TTS (Микрофон)")
                warnings += 1

            txt_ok, txt_msg = check_local_url(str(attrs.get(f"url_file_txt_{idx}", "")))
            if not txt_ok:
                print(f"[WARN]  {entity_id} (offset_{idx}): TXT {txt_msg} -> фолбэк на web_name")
                warnings += 1

        calendars[entity_id] = {
            "wn": normalize_str(attrs.get("web_name", "")),
            "wp": normalize_str(attrs.get("web_place", "")),
        }

    # Проверка на дубликаты ключей (wn + wp)
    seen_pairs = {}
    for cid, norm in calendars.items():
        pair = (norm["wn"], norm["wp"])
        if pair in seen_pairs:
            print(f"[ERROR] Коллизия матчинга: {cid} и {seen_pairs[pair]} имеют одинаковые web_name + web_place")
            errors += 1
        seen_pairs[pair] = cid

    print(f"\nПроверено шаблонов: {len(calendars)} | Ошибок: {errors} | Предупреждений по файлам: {warnings}")

    print("\n=== 2. ТЕСТОВЫЙ МАТЧИНГ С ЖИВЫМ API ===")
    try:
        req = urllib.request.Request(API_SCHEDULE_URL, headers={"User-Agent": "Validator/1.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        items = payload.get("result", [])
        for item in items:
            ev = item.get("EVENT", {})
            ev_name = ev.get("NAME", "")
            ev_place = ev.get("PLACE", "")
            pay = ev.get("PAY", "")
            wn = normalize_str(ev_name)
            wp = normalize_str(ev_place)
            wp0 = wp.split(",")[0].strip()

            found = [cid for cid, c in calendars.items() if c["wn"] == wn and c["wp"] == wp]
            if not found:
                found = [cid for cid, c in calendars.items() if c["wn"] == wn and c["wp"].split(",")[0].strip() == wp0]

            if found:
                print(f"[OK]    {ev_name} ({ev_place}) [PAY={pay}] -> {found[0]}")
            else:
                print(f"[MISS]  {ev_name} ({ev_place}) [PAY={pay}] -> ШАБЛОН НЕ НАЙДЕН!")
    except Exception as e:
        print(f"[WARN]  Не удалось опросить API: {e}")

if __name__ == "__main__":
    main()
