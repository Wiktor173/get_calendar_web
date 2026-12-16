#!/usr/bin/env python3
"""
Пакетное создание сущностей local_calendar и назначение метки dictor_events
через REST Config Flow API и WebSocket API Home Assistant.
"""

import argparse
import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

try:
    import yaml
    import websockets
except ImportError as err:
    print(f"[ERROR] Отсутствует зависимость: {err}. Установите: pip install pyyaml websockets", file=sys.stderr)
    sys.exit(1)

LABEL_ID = "dictor_events"
LABEL_NAME = "Dictor Events"


def parse_customize(yaml_path: Path) -> dict[str, str]:
    """Возвращает словарь {entity_id: friendly_name} из файла customize."""
    if not yaml_path.exists():
        raise FileNotFoundError(f"Файл не найден: {yaml_path}")
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    cust = raw.get("homeassistant", {}).get("customize", raw)
    result = {}
    for entity_id, attrs in cust.items():
        if not entity_id.startswith("calendar.") or entity_id in ("calendar.dictor", "calendar.microphone"):
            continue
        friendly = attrs.get("friendly_name") if isinstance(attrs, dict) else None
        result[entity_id] = str(friendly or entity_id.split(".", 1)[1])
    return result


def create_local_calendar_rest(ha_url: str, token: str, slug: str) -> str:
    """
    Создаёт интеграцию local_calendar через Config Flow API.
    Передача slug в calendar_name гарантирует entity_id == calendar.<slug>.
    """
    base = ha_url.rstrip("/")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    # 1. Инициализация потока настройки (Config Flow)
    req_init = urllib.request.Request(
        f"{base}/api/config/config_entries/flow",
        data=json.dumps({"handler": "local_calendar"}).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req_init, timeout=15) as resp:
        flow = json.loads(resp.read().decode("utf-8"))

    flow_id = flow.get("flow_id")
    if not flow_id:
        raise RuntimeError(f"Не удалось получить flow_id: {flow}")

    # 2. Отправка формы с именем календаря (= slug)
    req_step = urllib.request.Request(
        f"{base}/api/config/config_entries/flow/{flow_id}",
        data=json.dumps({"calendar_name": slug}).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req_step, timeout=15) as resp:
        res = json.loads(resp.read().decode("utf-8"))

    if res.get("type") != "create_entry":
        raise RuntimeError(f"Ошибка завершения Config Flow для '{slug}': {res}")

    return res.get("result", {}).get("entry_id", "")


class HAWebSocketClient:
    """Лёгкий клиент для работы с реестрами сущностей и меток HA."""

    def __init__(self, ws_url: str, token: str):
        self.ws_url = ws_url
        self.token = token
        self.ws = None
        self.msg_id = 0

    async def __aenter__(self):
        self.ws = await websockets.connect(self.ws_url, max_size=16 * 1024 * 1024)
        hello = json.loads(await self.ws.recv())
        if hello.get("type") != "auth_required":
            raise RuntimeError(f"Неожиданный ответ WS: {hello}")

        await self.ws.send(json.dumps({"type": "auth", "access_token": self.token}))
        auth_res = json.loads(await self.ws.recv())
        if auth_res.get("type") != "auth_ok":
            raise RuntimeError(f"Ошибка авторизации WebSocket: {auth_res}")
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.ws:
            await self.ws.close()

    async def call(self, cmd_type: str, **kwargs) -> dict:
        self.msg_id += 1
        payload = {"id": self.msg_id, "type": cmd_type, **kwargs}
        await self.ws.send(json.dumps(payload))
        while True:
            raw = await self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == self.msg_id:
                if not msg.get("success", False):
                    raise RuntimeError(f"WS ошибка [{cmd_type}]: {msg.get('error')}")
                return msg.get("result")


async def run_deploy(ha_url: str, token: str, target_cals: dict[str, str], dry_run: bool):
    ws_url = ha_url.rstrip("/").replace("http://", "ws://").replace("https://", "wss://") + "/api/websocket"

    async with HAWebSocketClient(ws_url, token) as client:
        # 1. Проверка/создание метки dictor_events в реестре меток
        labels = await client.call("config/label_registry/list")
        existing_label_ids = {lbl["label_id"] for lbl in labels}
        if LABEL_ID not in existing_label_ids:
            if dry_run:
                print(f"[DRY-RUN] Будет создана метка '{LABEL_ID}'")
            else:
                await client.call(
                    "config/label_registry/create",
                    name=LABEL_NAME,
                    icon="mdi:bullhorn-outline",
                    color="amber",
                )
                print(f"[LABEL] Создана метка '{LABEL_ID}'")

        # 2. Получение текущего реестра сущностей
        entities = await client.call("config/entity_registry/list")
        entity_map = {e["entity_id"]: e for e in entities}

        created_cnt = 0
        updated_cnt = 0

        for entity_id, friendly_name in target_cals.items():
            slug = entity_id.split(".", 1)[1]
            entry = entity_map.get(entity_id)

            # Этап А: Создание интеграции local_calendar, если сущности ещё нет
            if entry is None:
                if dry_run:
                    print(f"[DRY-RUN] Создать {entity_id} (name='{friendly_name}') + метка '{LABEL_ID}'")
                    continue

                print(f"[CREATE] Создаю local_calendar для {entity_id}...")
                await asyncio.to_thread(create_local_calendar_rest, ha_url, token, slug)

                # Ожидание регистрации сущности в Entity Registry (до 5 сек)
                for _ in range(10):
                    await asyncio.sleep(0.5)
                    entities = await client.call("config/entity_registry/list")
                    entity_map = {e["entity_id"]: e for e in entities}
                    entry = entity_map.get(entity_id)
                    if entry is not None:
                        break

                if entry is None:
                    print(f"[ERROR] Сущность {entity_id} не появилась в реестре после создания!", file=sys.stderr)
                    continue
                created_cnt += 1

            # Этап Б: Проверка и обновление метки dictor_events и friendly_name
            current_labels = set(entry.get("labels") or [])
            current_name = entry.get("name")

            need_label = LABEL_ID not in current_labels
            need_name = current_name != friendly_name

            if need_label or need_name:
                if dry_run:
                    print(f"[DRY-RUN] Обновить {entity_id}: labels+={LABEL_ID}, name='{friendly_name}'")
                    continue

                new_labels = sorted(current_labels | {LABEL_ID})
                await client.call(
                    "config/entity_registry/update",
                    entity_id=entity_id,
                    name=friendly_name,
                    labels=new_labels,
                )
                print(f"[UPDATE] {entity_id}: назначено имя '{friendly_name}' и метка '{LABEL_ID}'")
                updated_cnt += 1
            else:
                print(f"[SKIP]   {entity_id} уже настроен корректно")

        # 3. Перезагрузка customize в HA, чтобы применились атрибуты web_name/web_place
        if not dry_run and (created_cnt > 0 or updated_cnt > 0):
            await client.call(
                "call_service",
                domain="homeassistant",
                service="reload_core_config",
            )
            print("[RELOAD] Выполнена перезагрузка конфигурации ядра (customize)")

        print(f"\nГотово. Создано календарей: {created_cnt}, обновлено атрибутов/меток: {updated_cnt}.")


def main():
    parser = argparse.ArgumentParser(description="Деплой local_calendar и меток dictor_events в Home Assistant")
    parser.add_argument("--customize", type=Path, default=Path("/config/includes/calendar/calendar_dictor_cast_1.yml"), help="Путь к YAML с блоком customize")
    parser.add_argument("--url", default=os.environ.get("HA_URL", "http://127.0.0.1:8123"), help="URL Home Assistant")
    parser.add_argument("--token", default=os.environ.get("HA_TOKEN", ""), help="Long-Lived Access Token")
    parser.add_argument("--dry-run", action="store_true", help="Режим проверки без внесения изменений")
    args = parser.parse_args()

    if not args.token:
        print("[ERROR] Укажите токен через --token или переменную окружения HA_TOKEN", file=sys.stderr)
        sys.exit(1)

    target_cals = parse_customize(args.customize)
    print(f"Найдено целевых календарей в файле: {len(target_cals)}")
    asyncio.run(run_deploy(args.url, args.token, target_cals, args.dry_run))


if __name__ == "__main__":
    main()
