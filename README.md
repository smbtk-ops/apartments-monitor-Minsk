# Монитор квартир (Realt.by, Kufar, Onliner)

Парсер для мониторинга новых объявлений об аренде квартир. Отправляет уведомления в Telegram при появлении новых объявлений.

## Быстрый старт

1. Склонируй репозиторий
2. Скопируй `.env.example` в `.env`
3. Заполни `.env` своими данными
4. Запусти `docker compose up -d --build`

## Настройка .env

Скопируй шаблон и заполни:

```bash
cp .env.example .env
```

Обязательные параметры:

| Переменная | Описание |
|------------|----------|
| `TG_BOT_TOKEN` | Токен Telegram бота (получить у @BotFather) |
| `TG_CHAT_ID` | ID чата для уведомлений |
| `REALT_SEARCH_URL` | URL поиска Realt.by |
| `KUFAR_API_URL` | URL API Kufar |
| `ONLINER_API_URL` | URL API Onliner |

Опциональные:

| Переменная | Описание | По умолчанию |
|------------|----------|--------------|
| `POLL_SECONDS` | Интервал проверки (секунды) | 300 |
| `MAX_NEW_PER_CYCLE` | Макс. новых объявлений за цикл | 10 |

## Запуск

### На сервере

```bash
# Подключение
ssh user@server

# Перейти в директорию
cd /path/to/parsers

# Запуск
docker compose up -d --build

# Логи
docker compose logs -f

# Остановка
docker compose down

# Перезапуск после изменений
docker compose down && docker compose up -d --build
```

### Локально

```bash
docker compose up --build
```

## Управление ботом

Бот развёрнут на сервере `84.247.165.71`, путь `/root/apartments-monitor-Minsk`, имя контейнера `apartments-monitor`.

```bash
# Подключение к серверу и переход в директорию
ssh root@84.247.165.71
cd /root/apartments-monitor-Minsk
```

| Действие | Команда |
|----------|---------|
| Статус контейнера | `docker compose ps` |
| Логи (поток) | `docker compose logs -f` |
| Логи (последние 100 строк) | `docker compose logs --tail 100` |
| Логи с метками времени | `docker compose logs --timestamps` |
| Запуск | `docker compose up -d` |
| Остановка | `docker compose stop` |
| Перезапуск | `docker compose restart` |
| Остановить и удалить контейнер | `docker compose down` |
| Пересборка после изменения кода | `docker compose up -d --build` |
| Зайти внутрь контейнера | `docker compose exec apartments-monitor bash` |

### Применить изменения настроек (.env)

После правки `.env` (URL поиска, цена, интервал) перезапусти контейнер:

```bash
docker compose down && docker compose up -d
```

### Обновить код из репозитория

```bash
cd /root/apartments-monitor-Minsk
git pull
docker compose up -d --build
```

### Просмотр и очистка базы просмотренных объявлений

```bash
# Последние 10 отправленных
docker compose exec apartments-monitor \
  sqlite3 /data/apartments_seen.sqlite3 \
  "SELECT * FROM seen ORDER BY first_seen_utc DESC LIMIT 10"

# Полный сброс (бот заново отправит текущие объявления)
docker compose down
docker volume rm apartments-monitor-minsk_apartments_state
docker compose up -d --build
```

## Изменение зоны поиска

Все URL находятся в файле `.env`.

### Realt.by

**Переменная:** `REALT_SEARCH_URL`

1. Открой https://realt.by/belarus/rent/flat-for-long/
2. Настрой фильтры (комнаты, площадь, цена)
3. Нажми "На карте" и выдели нужную область
4. Скопируй URL из адресной строки браузера
5. Замени значение `REALT_SEARCH_URL` в `.env`

Параметры в URL:
- `rooms=2&rooms=3&rooms=4` — количество комнат
- `areaLivingFrom=50` — минимальная жилая площадь
- `mapPolygons=...` — закодированная область на карте

### Kufar

**Переменная:** `KUFAR_API_URL`

1. Открой https://re.kufar.by/l/minsk/snyat/kvartiru
2. Настрой фильтры и выбери область на карте
3. Открой DevTools (F12) → Network → XHR
4. Обнови страницу
5. Найди запрос к `api.kufar.by/search-api/v2/search/rendered-paginated`
6. Скопируй полный URL запроса

Параметры API:
- `cat=1010` — категория (аренда квартир)
- `cur=USD` — валюта
- `gbx=b:...` — географическая область (bounding box)
- `prc=r:50000,90000` — цена в центах (500-900 USD)
- `rms=v.or:2,3,4` — количество комнат (2, 3 или 4)
- `typ=let` — тип (аренда)

**Важно:** цена указывается в центах! $500 = 50000, $900 = 90000

### Onliner

**Переменная:** `ONLINER_API_URL`

1. Открой https://r.onliner.by/ak/
2. Настрой фильтры и выбери область на карте
3. Открой DevTools (F12) → Network → XHR
4. Обнови страницу
5. Найди запрос к `r.onliner.by/sdapi/ak.api/search/apartments`
6. Скопируй полный URL запроса

Параметры API:
- `price[max]=900` — максимальная цена в USD
- `currency=usd` — валюта
- `bounds[lb][lat]`, `bounds[lb][long]` — левый нижний угол области
- `bounds[rt][lat]`, `bounds[rt][long]` — правый верхний угол области
- `rent_type[]=2_rooms&rent_type[]=3_rooms` — типы комнат

## Мониторинг

- Каждый день в 12:00 (по Минску) бот отправляет отчёт о работе парсеров
- В отчёте: количество проверок, найденных объявлений, ошибок
- При блокировке IP (HTTP 403/429/503) — предупреждение в отчёте

## Данные

SQLite база хранится в Docker volume `apartments_state` по пути `/data/apartments_seen.sqlite3`.

Просмотр базы:
```bash
docker compose exec apartments-monitor sqlite3 /data/apartments_seen.sqlite3 "SELECT * FROM seen ORDER BY first_seen_utc DESC LIMIT 10"
```

Очистка базы (сброс всех просмотренных):
```bash
docker compose down
docker volume rm parsers_apartments_state
docker compose up -d --build
```

## Деплой на сервер

```bash
# Копирование файлов (включая .env!)
scp -r ./* user@server:/path/to/parsers/
scp .env user@server:/path/to/parsers/

# На сервере
ssh user@server
cd /path/to/parsers
docker compose up -d --build
```

## Логи и отладка

```bash
# Все логи
docker compose logs -f

# Последние 100 строк
docker compose logs --tail 100

# Зайти в контейнер
docker compose exec apartments-monitor bash

# Проверить статус
docker compose ps
```
