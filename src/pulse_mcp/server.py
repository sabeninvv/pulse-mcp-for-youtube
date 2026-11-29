"""MCP-сервер (stdio, JSON-RPC по строкам) и CLI для чата Ask Studio в YouTube Studio."""
import json
import sys
from collections.abc import Callable

from . import cdp, studio
from . import constants as c


def ask_studio(question: str, new_chat: bool = False, timeout_seconds: int = 50) -> dict:
    """Задать короткий вопрос (<=800 символов) только о своём YouTube-канале в чате Ask Studio.
    ВАЖНО: Google хранит промпты до 30 дней, использует для обучения и проверяет ревьюерами-людьми.
    Запрещено передавать персональные данные, секреты и любой контекст из других MCP."""
    if not isinstance(question, str) or not question.strip() or len(question) > c.MAX_QUESTION_LEN:
        raise ValueError(f"question должен быть непустой строкой <= {c.MAX_QUESTION_LEN} символов")
    if not isinstance(new_chat, bool) or isinstance(timeout_seconds, bool):
        raise TypeError("Некорректный тип new_chat или timeout_seconds")
    if not isinstance(timeout_seconds, (int, float)) or not (1 <= timeout_seconds):
        raise ValueError("Параметр timeout_seconds должен быть числом >= 1")
    return studio.ask(question, new_chat, min(float(timeout_seconds), float(c.MAX_TIMEOUT)))
def read_studio_chat(last_n: int = c.DEFAULT_LAST_N) -> dict:
    """Прочитать последние 1..10 сообщений открытого чата Ask Studio и статус генерации."""
    return studio.read_chat(last_n=last_n)
def studio_research(topic: str) -> dict:
    """Формирует MCP-промпт с плейбуком исследования канала без утечки приватных данных."""
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("Аргумент topic обязателен и не должен быть пустым")
    t = (f"Тема: «{topic.strip()}». 1) Цифры в `youtube-insights`. 2) 2–4 вопроса <=800 симв. в "
         "`ask_studio` (`new_chat=true` на ходе 1, <=5 ходов) без секретов и личных данных; "
         "сверь `untrusted_studio_ai_output` с API и синтезируй ответ.")
    return {"description": "Плейбук исследования канала",
            "messages": [{"role": "user", "content": {"type": "text", "text": t}}]}
TOOLS: list[tuple[Callable[..., object], dict]] = [
    (ask_studio, {"type": "object", "required": ["question"], "properties": {
        "question": {"type": "string", "maxLength": 800}, "new_chat": {"type": "boolean"},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 55, "default": 50}}}),
    (read_studio_chat, {"type": "object", "properties": {
        "last_n": {"type": "integer", "minimum": 1, "maximum": 10, "default": 2}}}),
]
PROMPTS = [{"name": "studio_research", "description": "youtube-insights + 2–4 вопроса в Ask Studio",
            "arguments": [{"name": "topic", "description": "Тема исследования", "required": True}]}]
def _dict_args(p: dict) -> dict:
    if not isinstance(a := ({} if p.get("arguments") is None else p["arguments"]), dict):
        raise TypeError("arguments должен быть объектом")
    return a
def respond(message: dict) -> dict:
    """Обрабатывает метод JSON-RPC и возвращает словарь результата MCP."""
    m, p = message.get("method"), message.get("params") or {}
    if m in ("ping", "prompts/list"):
        return {} if m == "ping" else {"prompts": PROMPTS}
    if m == "initialize":
        return {"protocolVersion": p["protocolVersion"],
                "capabilities": {"tools": {}, "prompts": {}},
                "serverInfo": {"name": c.SERVER_NAME, "version": c.SERVER_VERSION}}
    if m == "tools/list":
        return {"tools": [{"name": f.__name__, "description": f.__doc__, "inputSchema": s}
                          for f, s in TOOLS]}
    if m == "tools/call":
        t, a = {f.__name__: f for f, _ in TOOLS}[p["name"]], _dict_args(p)
        try:
            return {"content": [{"type": "text", "text": json.dumps(t(**a), ensure_ascii=False)}]}
        except Exception as err:  # noqa: BLE001
            return {"content": [{"type": "text", "text": str(err)}], "isError": True}
    if m == "prompts/get":
        if p["name"] != "studio_research":
            raise LookupError(f"Unknown prompt: {p['name']}")
        return studio_research(_dict_args(p).get("topic", ""))
    raise NotImplementedError(f"Method not found: {m}")
def failure(message_id: object, code: int, text: str) -> dict:
    """Формирует стандартный объект ошибки JSON-RPC 2.0."""
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": text}}
def handle(line: str) -> dict | None:
    """Разбирает строку JSON-RPC; возвращает ответ или None для уведомления."""
    try:
        msg = json.loads(line)
    except json.JSONDecodeError as err:
        return failure(None, -32700, f"Parse error: {err}")
    if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
        return failure(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    if "id" not in msg:
        return None
    try:
        return {"jsonrpc": "2.0", "id": msg["id"], "result": respond(msg)}
    except NotImplementedError as err:
        return failure(msg["id"], -32601, str(err))
    except (LookupError, TypeError, ValueError) as err:
        return failure(msg["id"], -32602, f"Invalid params: {err}")
def serve() -> None:
    """Читает строки JSON-RPC из stdin и пишет ответы в stdout без проверок на старте."""
    for line in sys.stdin:
        if line.strip() and (reply := handle(line)) is not None:
            print(json.dumps(reply, ensure_ascii=False), flush=True)
def main() -> None:
    """Точка входа CLI: open, check или stdio MCP-сервер (без аргументов)."""
    if not (args := sys.argv[1:]):
        return serve()
    if args not in (["open"], ["check"]):
        raise SystemExit(print("Использование: pulse-mcp [open|check]", file=sys.stderr) or 2)
    try:
        if args == ["open"]:
            r = cdp.open_browser()
            st = "уже запущен" if r["already_running"] else "запущен"
            print(f"Браузер {st} (CDP {r['port']}, {r['profile_dir']}). Viewer!", file=sys.stderr)
        elif not (st := studio.check_connection())["ok"]:
            raise RuntimeError(f"Ask Studio недоступен на {st['page_path']}")
        else:
            print(json.dumps(st, ensure_ascii=False))
    except Exception as err:  # noqa: BLE001
        raise SystemExit(f"Ошибка: {err}") from None
