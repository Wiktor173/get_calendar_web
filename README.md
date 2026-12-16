# 📢 Events Dictor — Автоматизация голосовых оповещений для Home Assistant

![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2024.10%2B-41BDF5)
![Version](https://img.shields.io/badge/Version-2026--12--13d-2496ED)
![License](https://img.shields.io/badge/License-Apache%202.0-blue)

Пакет автоматизации для **Home Assistant**, предназначенный для автоматического импорта ежедневного расписания акватермального комплекса (`aeroterms.ru`), сопоставления активностей с локальными шаблонами и планирования голосовых анонсов по двум каналам воспроизведения:
* 🔊 **Диктор (`calendar.dictor`)** — воспроизведение заранее записанных аудиороликов (`.mp3`).
* 🎙️ **Микрофон (`calendar.microphone`)** — синтез речи (TTS) по текстовым сценариям (`.txt`) для событий без MP3, платных мероприятий или при занятости основного канала.

---

## 📋 Оглавление
- [Возможности системы](#-возможности-системы)
- [Архитектура и схема работы](#-архитектура-и-схема-работы)
- [Требования и установка](#-требования-и-установка)
- [Структура репозитория](#-структура-репозитория)
- [Управление и интерфейс (Lovelace)](#-управление-и-интерфейс-lovelace)
- [Добавление новых мероприятий](#-добавление-новых-мероприятий)
- [CLI-утилиты сопровождения](#-cli-утилиты-сопровождения)
- [Документация для разработчиков и LLM](#-документация-для-разработчиков-и-llm)

---

## ✨ Возможности системы
* **Автоматический парсинг API:** получение серверного времени (`getTime.php`) и расписания (`getSchedule.php`) с защитой от рассинхронизации дат (`day_ok`).
* **Двухуровневый умный матчинг:** нормализация строк (регистр, кавычки, неразрывные пробелы и дефисы `U+2011`) и сопоставление по точному адресу либо по базовой локации (до запятой).
* **Гибкое расписание анонсов:** поддержка множественных смещений (`offset_1` за 5 минут для всех событий, `offset_3` за 15 минут для платных мероприятий `PAY=Y`).
* **Верификация медиафайлов:** проверка физического наличия и размера `.mp3` на диске через `shell_command` перед постановкой в очередь, автоматический текстовый фолбэк при отсутствии `.txt`.
* **Умное разрешение коллизий и Fallback:** двунаправленный поиск свободного слота (`назад` → `вперёд` до начала события) с автоматическим переносом анонса в канал «Микрофон» при переполнении «Диктора».
* **Отказоустойчивость:** защита от дубликатов за сутки, отсев прошедших событий (`Past-Guard`), адаптивный цикл обновления сенсоров без поллинга (`5 мин` в эфире / `30 мин` в простое) и ночной сброс счётчиков с компенсацией перезагрузки HA.

---

## ⚙️ Архитектура и схема работы

```mermaid
flowchart LR
    API[(aeroterms.ru API)] -->|getSchedule.php| Sync[script.events_dictor_sync]
    Cust[calendar_dictor_cast_1.yml<br/>Метка: dictor_events] -->|Шаблоны| Sync
    Disk[/config/www/dictor/<br/>.mp3 & .txt/] -->|Проверка файлов| Sync
    
    Sync -->|Есть MP3| Dictor[calendar.dictor]
    Sync -->|Нет MP3 / Fallback| Mic[calendar.microphone]
    
    Dictor -->|URL в location| W1[Воркер воспроизведения MP3]
    Mic -->|Текст в description| W2[Воркер TTS-озвучки]
```

Подробная блок-схема со всеми ветвлениями и условиями описана в [TECH_SPEC.md](TECH_SPEC.md).

---

## 🚀 Требования и установка

### 1. Зависимости
* **Home Assistant Core** версии `2024.10` или новее (используется синтаксис `triggers`/`actions` и функция `label_entities()`).
* Кастомная интеграция **[ics_calendar_tools](https://github.com/randrcomputers/ics-calendar-tools)** v2.2.0 (`/config/custom_components/ics_calendar_tools`) (для работы скрипта очистки `script.events_dictor_clear_today`).
* Интеграция **Local Calendar** (для целевых календарей `calendar.dictor`, `calendar.microphone` и календарей-шаблонов).

### 2. Настройка `configuration.yaml`
Оба файла пакета подключаются как пакеты (фактический фрагмент `configuration.yaml` этого сервера):

```yaml
homeassistant:
  packages:
    get_calendar_dictor: !include includes/calendar/get_calendar_dictor.yml
    calendar_dictor_cast_1: !include includes/calendar/calendar_dictor_cast_1.yml
    # ... + остальные пакеты сервера

shell_command:
  events_mp3_probe: >-
    sh -c 'test -s "/config/www/{{ probe_rel }}" && echo EXISTS || echo MISSING'
```

Отдельный `customize: !include customize.yaml` не нужен: атрибуты словаря (`web_name`, `offset_N`, …) приходят из пакета `calendar_dictor_cast_1`.

### 3. Развёртывание файлов
1. Скопируйте файл пакета в `/config/includes/calendar/get_calendar_dictor.yml` (если старая копия лежит под другим именем — замените её: на сервере не должно быть двух копий пакета, иначе будут дубли сущностей).
2. Скопируйте словарь мероприятий в `/config/includes/calendar/calendar_dictor_cast_1.yml`.
3. Создайте целевые календари `calendar.dictor` и `calendar.microphone` и назначьте им (а также всем календарям-шаблонам) метку **`dictor_events`**.
4. Разместите медиафайлы в директории `/config/www/dictor/<slug>/` (`mp3_1.mp3`, `txt_1.txt` и др.).
5. Перезагрузите Home Assistant. После запуска задайте время ежедневной синхронизации в сущности `input_datetime.events_autosync_time`.

---

## 📁 Структура репозитория

```text
├── packages/
│   └── get_calendar_dictor.yml     # Основной пакет (скрипты, автоматизации, сенсоры, счётчики)
├── calendar_dictor_cast_1.yml      # Словарь шаблонов мероприятий и настроек зон вещания
├── lovelace/
│   └── dashboard_events.yaml       # Готовый UI-дашборд для управления и мониторинга
├── scripts/
│   ├── generate_missing_cast.py    # Генератор YAML-заготовок и папок из живого API
│   ├── deploy_dictor_calendars.py  # Пакетное создание local_calendar и меток через WS/REST API
│   └── validate_dictor_cast.py     # Валидатор схемы customize, медиафайлов и матчинга API
├── doc/                           # Исходные ТЗ, скриншоты UI и вспомогательные скрипты
├── README.md                      # Этот файл: установка и обзор
├── LICENSE                        # Лицензия Apache 2.0
├── TECH_SPEC.md                   # Развёрнутая техническая спецификация и регламент
├── AGENTS.md                      # Системные правила и ограничения для разработки с LLM
├── TZ.md                          # Исходное ТЗ (пишет человек, LLM только читает)
└── TZ_LLM.md                      # Активные задачи LLM и живое состояние
```

---

## 🖥️ Управление и интерфейс (Lovelace)

В репозитории доступен готовый дашборд (`lovelace/dashboard_events.yaml`) на стандартных карточках Home Assistant:
* **Управление:** запуск синхронизации вручную (`script.events_dictor_sync`), очистка расписания на сегодня (`script.events_dictor_clear_today`), настройка времени автозапуска.
* **Отладка:** переключатели `input_boolean.events_dictor_debug` (холостой прогон без создания событий) и `input_boolean.events_dictor_verbose` (детальный лог в журнал).
* **Мониторинг:** обратный отсчёт до ближайшего эфира, списки запланированных анонсов на день и статистика прогонов.

---

## ➕ Добавление новых мероприятий

1. **Именование:** выберите латинский `<slug>` в `snake_case` (например, `moroznyi_rassvet`).
2. **Календарь:** создайте интеграцию **Локальный календарь** с именем `<slug>` (для получения точного `entity_id: calendar.<slug>`), затем переименуйте отображаемое имя на русский язык и добавьте метку **`dictor_events`**.
3. **Медиафайлы:** загрузите `mp3_1.mp3` и `txt_1.txt` (UTF-8 без BOM) в `/config/www/dictor/<slug>/` (для платных `PAY=Y` дополнительно `mp3_3.mp3` и `txt_3.txt`).
4. **Конфигурация:** добавьте запись в словарь `includes/calendar/calendar_dictor_cast_1.yml` с точными `web_name` и `web_place` из API и **перезапустите Home Assistant**: словарь подключён пакетом `calendar_dictor_cast_1`, поэтому правки применяются только при старте (reload-сервиса для пакетов в HA нет).

---

## 🛠️ CLI-утилиты сопровождения

Для автоматизации рутинных операций в папке `scripts/` находятся три утилиты (требуется `Python 3.10+`, `pyyaml`, `websockets`):

```bash
# 1. Найти новые события в API и сгенерировать для них YAML-патч + папки
python3 scripts/generate_missing_cast.py --customize /config/includes/calendar/calendar_dictor_cast_1.yml --create-dirs --out patch.yaml

# 2. Автоматически создать недостающие local_calendar и повесить метку dictor_events
HA_TOKEN="ваш_токен" python3 scripts/deploy_dictor_calendars.py --customize /config/includes/calendar/calendar_dictor_cast_1.yml

# 3. Проверить целостность словаря, наличие файлов на диске и протестировать матчинг
python3 scripts/validate_dictor_cast.py
```

