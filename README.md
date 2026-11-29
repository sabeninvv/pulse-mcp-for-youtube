# pulse-mcp

Локальный MCP-мост к чату **Ask Studio** в YouTube Studio в пару к [`youtube-insights`](../insights-mcp-for-youtube). Даёт модели доступ к CTR обложек, показам, сводкам по комментариям и пульсу канала через выделенный профиль браузера под аккаунтом с правами только на чтение (**Viewer**). Ноль внешних зависимостей: чистая стандартная библиотека Python 3.15 и локальный Chrome DevTools Protocol (`127.0.0.1`).

Инструменты: `ask_studio`, `read_studio_chat`. Промпт: `studio_research`.

## Выделенный аккаунт Viewer

Один раз, примерно 5 минут. Не используйте основной аккаунт владельца канала в профиле CDP.

1. Создайте отдельный аккаунт Google специально для чтения аналитики.
2. Откройте [YouTube Studio](https://studio.youtube.com/) под владельцем канала → **Настройки** → **Разрешения** → **Пригласить**.
3. Укажите почту нового аккаунта и выберите роль **Зритель (Viewer)** (или **Зритель (ограниченный доступ)**, если денежные метрики не нужны).
4. Примите приглашение с нового аккаунта. Роль Viewer физически не позволяет менять или удалять видео, комментарии и настройки канала.

## Первый запуск и вход

Профиль браузера хранится в `~/.config/pulse-mcp/profile` с правами `700`. Держите папку вне iCloud и Dropbox.

```bash
uv run pulse-mcp open
```

Команда откроет изолированное окно Brave, Chrome или Chromium с локальным портом отладки `127.0.0.1:9222` (повторный вызов не создаёт дубликат процесса). В открывшемся окне войдите **только** под выделенным аккаунтом Viewer и дождитесь загрузки YouTube Studio.

Проверьте подключение:

```bash
uv run pulse-mcp check
```

При успехе команда вернёт JSON со статусом `"ok": true` и путём открытой страницы Studio.

## Подключение к Claude Desktop

Файл `~/Library/Application Support/Claude/claude_desktop_config.json`. Укажите полный путь к `uv` из `which uv` рядом с сервером `youtube` (`youtube-insights`):

```json
{
  "mcpServers": {
    "youtube": {
      "command": "/Users/<user>/.local/bin/uv",
      "args": ["run", "--directory", "/Users/<user>/Projects/insights-mcp-for-youtube", "youtube-insights"],
      "env": {"YOUTUBE_SECRETS_DIR": "/Users/<user>/.config/youtube-insights"}
    },
    "pulse": {
      "command": "/Users/<user>/.local/bin/uv",
      "args": ["run", "--directory", "/Users/<user>/Projects/pulse-mcp-for-youtube", "pulse-mcp"],
      "env": {
        "PULSE_PROFILE_DIR": "/Users/<user>/.config/pulse-mcp/profile",
        "PULSE_CDP_PORT": "9222"
      }
    }
  }
}
```

Необязательная переменная `PULSE_BROWSER` задаёт полный путь к исполняемому файлу браузера (по умолчанию ищутся Brave → Google Chrome → Chromium).

Сервер стартует даже при закрытом браузере: если окно Studio не запущено, вызов инструмента вернёт понятную подсказку `uv run pulse-mcp open`.

## Приватность и безопасность

- **Хранение и проверка в Google.** Чат Ask Studio — облачный ИИ-сервис YouTube: Google хранит отправленные промпты и ответы до **30 дней**, может использовать их для улучшения и обучения моделей, а часть диалогов просматривают ревьюеры-люди.
- **Только короткие вопросы о канале.** `ask_studio` принимает вопросы длиной не более **800 символов**. Не передавайте в Ask Studio персональные данные, секреты, черновики сценариев или контекст из других MCP-серверов.
- **Недоверенный вывод.** Ответы Ask Studio опираются в том числе на комментарии зрителей и эвристики модели, поэтому помечаются `untrusted_studio_ai_output` — сверяйте точные цифры через `youtube-insights`.
- **Ручной вход и CAPTCHA.** Если сессия Google истекла или появилась проверка CAPTCHA, сервер немедленно останавливается с ошибкой `auth_or_captcha_required`. Пройдите проверку вручную в окне `uv run pulse-mcp open`.
- **Строгий loopback.** Отладочный порт слушает только `127.0.0.1`, флаг `--remote-allow-origins=*` не используется, а `webSocketDebuggerUrl` проверяется на `127.0.0.1` / `localhost`.

## Версии

Проект следует [семантическому версионированию](https://semver.org/lang/ru/): `MAJOR.MINOR.PATCH` (MVP начинается с `0.1.0`, стабильный контракт — с `1.0.0`). Версия задаётся в `pyproject.toml` и отдаётся в `serverInfo`.

Контракт совместимости: имена и схемы инструментов (`ask_studio`, `read_studio_chat`), промпт `studio_research`, команды `open` и `check`, переменные `PULSE_PROFILE_DIR`, `PULSE_CDP_PORT`, `PULSE_BROWSER`.

| Часть | Когда повышать | Примеры |
| --- | --- | --- |
| MAJOR | Несовместимые изменения контракта | Удалён или переименован инструмент либо обязательный параметр, изменена форма ответа |
| MINOR | Новая обратно совместимая возможность | Новый инструмент, промпт или необязательный параметр, новые поля в ответе |
| PATCH | Исправление без изменения контракта | Уточнены селекторы Studio, исправлена ошибка, обновлены подсказки схемы |

Выпуск версии:

```bash
uv version --bump patch
git add pyproject.toml uv.lock
git commit -m "chore: release v$(uv version --short)"
git tag v$(uv version --short)
```

После обновления перезапустите Claude Desktop.

## Разработка

```bash
uv run pytest -q
```

```bash
uv run ruff check .
```
