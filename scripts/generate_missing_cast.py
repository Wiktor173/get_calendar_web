#!/usr/bin/env python3
"""
Генератор заготовок YAML-конфигурации (customize) и директорий медиафайлов
для новых/недостающих мероприятий из API aeroterms.ru.
"""

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

try:
    import yaml
except ImportError:
    print("[ERROR] Требуется библиотека PyYAML: pip install pyyaml", file=sys.stderr)
    sys.exit(1)

API_SCHEDULE_URL = "https://aeroterms.ru/ajax/getSchedule.php"

# Таблица транслитерации (соответствует правилам проекта: ъ/ь опускаются, э -> eh)
TRANSLIT_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "j", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "eh", "ю": "yu", "я": "ya",
}


def normalize_str(val: str) -> str:
    """Нормализация строки, идентичная Jinja2-логике в script.events_dictor_sync."""
    s = str(val or "").lower().strip()
    s = s.replace("\u00a0", " ").replace("\u2011", "-")
    s = s.replace('"', "").replace("«", "").replace("»", "")
    return re.sub(r"\s+", " ", s)


def extract_short_name(web_name: str) -> str:
    """Извлекает текст внутри «...» для friendly_name, иначе очищает префикс."""
    m = re.search(r"«([^»]+)»", web_name)
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()
    return re.sub(r"\s+", " ", web_name).strip()


def make_slug(text: str) -> str:
    """Генерирует валидный entity_id слаг из русского названия."""
    s = text.lower().replace("\u2011", "-").replace("\u00a0", " ")
    out = []
    for ch in s:
        if ch in TRANSLIT_MAP:
            out.append(TRANSLIT_MAP[ch])
        elif ch.isascii() and ch.isalnum():
            out.append(ch)
        else:
            out.append("_")
    slug = re.sub(r"_+", "_", "".join(out)).strip("_")
    return slug or "new_event"


def detect_zone(web_place: str, start_time: str) -> str:
    """Эвристика определения content_zone на основе существующих правил."""
    pl = normalize_str(web_place)
    if "луговая баня" in pl and start_time.startswith("15:"):
        return "zone_4"
    if any(k in pl for k in ("бассейн", "аэропекарня", "аэрохаммам")):
        return "zone_6"
    return "zone_5"


def yaml_single_quote(val: str) -> str:
    """Экранирует строку для безопасной вставки в одинарные кавычки YAML."""
    return "'" + str(val).replace("'", "''") + "'"


def load_existing_calendars(customize_path: Path) -> tuple[dict, set[str]]:
    """Загружает существующие шаблоны и множество занятых slug'ов."""
    if not customize_path.exists():
        return {}, set()
    raw = yaml.safe_load(customize_path.read_text(encoding="utf-8")) or {}
    cust = raw.get("homeassistant", {}).get("customize", raw)
    existing = {}
    slugs = set()
    for cid, attrs in cust.items():
        if not cid.startswith("calendar.") or cid in ("calendar.dictor", "calendar.microphone"):
            continue
        slugs.add(cid.split(".", 1)[1])
        if isinstance(attrs, dict):
            existing[cid] = {
                "wn": normalize_str(attrs.get("web_name", "")),
                "wp": normalize_str(attrs.get("web_place", "")),
            }
    return existing, slugs


def fetch_schedule() -> list[dict]:
    req = urllib.request.Request(
        API_SCHEDULE_URL,
        headers={"User-Agent": "Mozilla/5.0 (compatible; HomeAssistant-CastGen/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("status") != "success" or not isinstance(data.get("result"), list):
        raise RuntimeError(f"Некорректный ответ API: {data.get('status')}")
    return data["result"]


def main():
    parser = argparse.ArgumentParser(description="Генератор недостающих сущностей для Events Dictor")
    parser.add_argument("--customize", type=Path, default=Path("/config/includes/calendar/calendar_dictor_cast_1.yml"), help="Путь к YAML-файлу словаря (customize)")
    parser.add_argument("--www-dir", type=Path, default=Path("/config/www/dictor"), help="Базовая папка медиафайлов")
    parser.add_argument("--create-dirs", action="store_true", help="Создать папки и пустые txt-заготовки в --www-dir")
    parser.add_argument("--out", type=Path, default=None, help="Сохранить сгенерированный YAML в файл")
    args = parser.parse_args()

    existing, used_slugs = load_existing_calendars(args.customize)
    print(f"# Загружено существующих шаблонов: {len(existing)}", file=sys.stderr)

    try:
        schedule = fetch_schedule()
    except Exception as e:
        print(f"[ERROR] Ошибка запроса API: {e}", file=sys.stderr)
        sys.exit(1)

    missing_items = []
    seen_new_pairs = set()

    for item in schedule:
        ev = item.get("EVENT") or {}
        tz = item.get("TIME_ZONE") or {}
        ev_name = str(ev.get("NAME") or "")
        ev_place = str(ev.get("PLACE") or "")
        pay = str(ev.get("PAY") or "")
        start_time = str(tz.get("START_TIME") or "")

        wn = normalize_str(ev_name)
        wp = normalize_str(ev_place)
        wp0 = wp.split(",")[0].strip()

        # Двухуровневый поиск совпадений
        matched = any(c["wn"] == wn and c["wp"] == wp for c in existing.values())
        if not matched:
            matched = any(c["wn"] == wn and c["wp"].split(",")[0].strip() == wp0 for c in existing.values())

        if not matched and (wn, wp) not in seen_new_pairs:
            seen_new_pairs.add((wn, wp))
            missing_items.append({
                "web_name": ev_name,
                "web_place": ev_place,
                "pay": pay,
                "start_time": start_time,
            })

    if not missing_items:
        print("# Все события текущего расписания уже присутствуют в customize!", file=sys.stderr)
        sys.exit(0)

    print(f"# Найдено новых событий: {len(missing_items)}\n", file=sys.stderr)

    yaml_blocks = [
        "# ============================================================",
        "#  Сгенерированные заготовки для недостающих мероприятий",
        "#  1) Создайте local_calendar с указанными slug и меткой dictor_events",
        "#  2) Залейте mp3/txt в /config/www/dictor/<slug>/",
        "# ============================================================",
    ]

    for ev in missing_items:
        short_name = extract_short_name(ev["web_name"])
        base_slug = make_slug(short_name)
        slug = base_slug

        # Разрешение коллизий (например, если одно название для уличного и крытого бассейна)
        if slug in used_slugs:
            pl_norm = normalize_str(ev["web_place"])
            if "термальный бассейн" in pl_norm and "уличный" not in pl_norm:
                slug = f"{base_slug}_terma"
            else:
                idx = 2
                while f"{base_slug}_{idx}" in used_slugs:
                    idx += 1
                slug = f"{base_slug}_{idx}"
        used_slugs.add(slug)

        zone = detect_zone(ev["web_place"], ev["start_time"])
        pay_note = "PAY=Y (платное: offset_1 и offset_3)" if ev["pay"] == "Y" else "бесплатное (offset_1)"

        block = f"""
    # {ev['start_time'][:5]} {ev['web_name'].strip()} — {ev['web_place'].strip()} [{pay_note}]
    calendar.{slug}:
      friendly_name: {yaml_single_quote(short_name)}
      web_name: {yaml_single_quote(ev['web_name'])}
      web_place: {yaml_single_quote(ev['web_place'])}
      time_delta: '00:01:00'
      content_zone: '{zone}'
      offset_0: '00:00:00'
      offset_1: '-00:05:00'
      offset_2: '-00:10:00'
      offset_3: '-00:15:00'
      url_file_mp3_0: ''
      url_file_mp3_1: 'http://127.0.0.1:8123/local/dictor/{slug}/mp3_1.mp3'
      url_file_mp3_2: ''
      url_file_mp3_3: 'http://127.0.0.1:8123/local/dictor/{slug}/mp3_3.mp3'
      url_file_txt_0: ''
      url_file_txt_1: 'http://127.0.0.1:8123/local/dictor/{slug}/txt_1.txt'
      url_file_txt_2: ''
      url_file_txt_3: 'http://127.0.0.1:8123/local/dictor/{slug}/txt_3.txt'"""
        yaml_blocks.append(block)

        if args.create_dirs:
            target_dir = args.www_dir / slug
            target_dir.mkdir(parents=True, exist_ok=True)
            txt1 = target_dir / "txt_1.txt"
            if not txt1.exists():
                txt1.write_text(f"Уважаемые гости! Через 5 минут начнётся {short_name}.\n", encoding="utf-8")
            if ev["pay"] == "Y":
                txt3 = target_dir / "txt_3.txt"
                if not txt3.exists():
                    txt3.write_text(f"Уважаемые гости! Через 15 минут начнётся {short_name}.\n", encoding="utf-8")
            print(f"[DIR] Создана директория: {target_dir}", file=sys.stderr)

    output_text = "\n".join(yaml_blocks) + "\n"
    if args.out:
        args.out.write_text(output_text, encoding="utf-8")
        print(f"[OK] YAML сохранён в {args.out}", file=sys.stderr)
    else:
        print(output_text)


if __name__ == "__main__":
    main()
