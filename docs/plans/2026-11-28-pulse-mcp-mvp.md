# pulse-mcp-for-youtube MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `pulse-mcp-for-youtube`, a pure-stdlib local MCP server that lets Claude query YouTube Studio's "Ask Studio" chat via a dedicated Chromium/Brave/Chrome profile signed into a read-only `Viewer` Google account.

**Architecture:** Newline-delimited JSON-RPC 2.0 over `stdin`/`stdout` (`server.py`, matching companion repo `insights-mcp-for-youtube`) calls a `threading.Lock`-serialized Light DOM driver (`studio.py`), which opens a fresh short-lived RFC 6455 WebSocket CDP connection (`cdp.py`) to `127.0.0.1:<port>` per call and closes it via `contextlib.closing`. Zero third-party runtime dependencies; no MCP SDK, no Playwright, no `websockets` package.

**Tech Stack:** Python `>=3.15` (pure stdlib: `socket`, `struct`, `hashlib`, `base64`, `urllib`, `json`, `threading`, `subprocess`, `contextlib`, `importlib.metadata`), `uv` + `uv_build>=0.8,<0.14`, dev tools `pytest>=8` and `ruff>=0.8`.

**Spec:** Companion style baseline in `/Users/vladislav/Projects/insights-mcp-for-youtube` (`pyproject.toml`, `README.md`, `src/youtube_insights/constants.py`, `src/youtube_insights/server.py`, `tests/test_server.py`) and MVP specification in `docs/plans/2026-11-28-pulse-mcp-mvp.md`.

## Global Constraints

- **Runtime & dependencies:** `requires-python = ">=3.15"`, `dependencies = []` (0 external runtime packages), `build-backend = "uv_build"` (`uv_build>=0.8,<0.14`), dev group `["pytest>=8", "ruff>=0.8"]`. All Python commands run via `uv`.
- **Code budget & style:** Ponytail minimalism (`431` raw lines / `423` non-blank lines across `src/pulse_mcp/*.py`, strictly `<= 435` raw lines), `[tool.ruff] line-length = 100`, `extend-exclude = ["docs"]`. Every line in `src/` and `tests/` is `<= 100` characters with 0 Ruff warnings.
- **Docstrings:** Short Russian docstrings on `>= 80%` (`85.7%–100%`) of classes, methods, functions, and test functions (CodeRabbit requirement).
- **Loopback & CDP security:** `open_browser()` creates `--user-data-dir` with mode `0700` (`chmod 0o700` even if pre-existing), passes `--remote-debugging-address=127.0.0.1` and `--remote-debugging-port=<port>`, strictly NEVER passes `--remote-allow-origins=*`, never spawns a duplicate browser if CDP already responds, and waits up to `7.5`s (`30 * 0.25`s) raising `RuntimeError` if CDP never comes up. `validate_ws_url()` accepts ONLY `ws://127.0.0.1:<port>/...` or `ws://localhost:<port>/...` (rejecting `@` userinfo including `ws://:@...`, `#fragment`, whitespace, and invalid/missing ports) and TCP connects strictly to `127.0.0.1`. HTTP `/json/list` bypasses system proxies via `ProxyHandler({})`.
- **Auth & CAPTCHA boundary:** Never solve, click, wait out, or bypass Google login, 2FA, consent, re-auth, or CAPTCHA (`accounts.google.com`, `accounts.youtube.com`, `consent.google.com`, `consent.youtube.com`, `www.youtube.com/sorry/`, visible `recaptcha` `bframe` / `hcaptcha` / `#captcha-form` / `input[type="password"]`, while ignoring hidden `0x0` background `RotateCookiesPage`, `postmessageRelay`, and invisible reCAPTCHA v3 anchor iframes). Stop immediately with `auth_or_captcha_required` instructing the user to complete login/verification manually in the dedicated `Viewer` browser window.
- **Privacy & Claude Desktop timeout:** Prompts sent to Ask Studio are stored by Google up to 30 days, may be reviewed by humans, and may be used for training; enforce non-empty `question` with `len(question) <= 800`, clamp `timeout_seconds` to `MAX_TIMEOUT = 55` (bounded by a single monotonic `deadline` below Claude Desktop's 60s tool-call limit), and return `partial: true` if partial text streamed before timeout (or clear `TimeoutError` if empty).
- **Startup resilience:** `pulse-mcp` (stdio MCP mode) MUST start cleanly when the browser is closed; tool calls fail gracefully with `isError: true` and hint `uv run pulse-mcp open`.

---

## File Structure & Swarm Ownership

Every repository file has a single owner so swarm workers (`core`, `studio`, `server`, `verifier`) never edit the same file concurrently:

| Swarm Role | Task | Owned Files | Responsibility |
| --- | --- | --- | --- |
| `core` | Task 1 | `pyproject.toml`, `uv.lock`, `.gitignore`, `src/pulse_mcp/__init__.py`, `src/pulse_mcp/constants.py`, `src/pulse_mcp/cdp.py` | Packaging, constants, no-proxy `/json/list`, strict loopback WS URL check, pure-stdlib RFC 6455 client, `CdpSession`, idempotent `open_browser()` |
| `studio` | Task 2 | `src/pulse_mcp/studio.py` | Shared `threading.Lock`, visibility-aware `auth_or_captcha_required` guard, Ask Studio Light DOM selectors, text insertion + `Input.insertText` fallback, completion/stabilization polling, `ask`, `read_chat`, `check_connection` |
| `server` | Task 3 | `src/pulse_mcp/server.py`, `tests/test_server.py`, `README.md` | CLI (`open`, `check`, stdio MCP), JSON-RPC 2.0 (`tools/*`, `prompts/*`), input validation, 25-case unit test suite, Russian documentation |
| `verifier` | Task 4 | *(read-only, modifies no files)* | Runs `uv run pytest -v`, `uv run ruff check .`, LOC (`<= 435`) & zero-dep check, docstring coverage (`>= 80%`), CLI/MCP smoke checks, and security grep checks |

> **Note for swarm workers:** If `@coordinator` instructs workers not to run `git commit` inside shared/inherited workspaces, execute all code, lint, and test steps and leave final `git commit` to `@coordinator` after `@verifier` approves.

---

### Task 1: Project Configuration, Constants, and Pure-Stdlib CDP Client

**Owner:** `core`

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `src/pulse_mcp/__init__.py`
- Create: `src/pulse_mcp/constants.py`
- Create: `src/pulse_mcp/cdp.py`

**Interfaces:**
- Consumes: Python 3.15 standard library only.
- Produces:
  - `pulse_mcp.constants`: `SERVER_NAME`, `SERVER_VERSION`, `CDP_HOST`, `DEFAULT_CDP_PORT`, `ALLOWED_WS_HOSTS`, `CDP_HTTP_TIMEOUT`, `CDP_WS_TIMEOUT`, `POLL_INTERVAL`, `STABILIZE_DELAY`, `CDP_PORT_ENV`, `PROFILE_DIR_ENV`, `BROWSER_ENV`, `DEFAULT_PROFILE_DIR`, `STUDIO_URL`, `MAX_QUESTION_LEN`, `DEFAULT_TIMEOUT`, `MAX_TIMEOUT`, `DEFAULT_LAST_N`, `MIN_LAST_N`, `MAX_LAST_N`, `BROWSER_CANDIDATES`, `BROWSER_BINARIES`, `UNTRUSTED_NOTICE`.
  - `pulse_mcp.cdp`: `cdp_port() -> int`, `validate_ws_url(ws_url: str) -> tuple[str, int, str]`, `list_targets(port: int | None = None) -> list[dict]`, `find_studio_target(targets: list[dict]) -> dict`, `_mask_bytes(payload: bytes, key: bytes) -> bytes`, `_encode_frame(opcode: int, payload: bytes = b"", mask_key: bytes | None = None) -> bytes`, `CdpSession` (`__init__(target, timeout)`, `recv_text(deadline)`, `call(method, params, timeout)`, `evaluate(expression, timeout)`, `close()`), `open_browser() -> dict`.

- [ ] **Step 1: Create `pyproject.toml`, `.gitignore`, `src/pulse_mcp/__init__.py`, and `src/pulse_mcp/constants.py`**

Create `pyproject.toml`:

```toml
[project]
name = "pulse-mcp"
version = "0.1.0"
description = "Read-only MCP-мост к чату Ask Studio в YouTube Studio"
requires-python = ">=3.15"
dependencies = []

[project.scripts]
pulse-mcp = "pulse_mcp.server:main"

[dependency-groups]
dev = ["pytest>=8", "ruff>=0.8"]

[build-system]
requires = ["uv_build>=0.8,<0.14"]
build-backend = "uv_build"

[tool.ruff]
line-length = 100
extend-exclude = ["docs"]
```

Create `.gitignore`:

```gitignore
.venv/
__pycache__/
.pytest_cache/
.ruff_cache/
```

Create empty `src/pulse_mcp/__init__.py` (`0` bytes).

Create `src/pulse_mcp/constants.py`:

```python
"""Константы: параметры CDP, лимиты инструментов, пути браузера и метаданные MCP."""
from importlib.metadata import version

SERVER_NAME, CDP_HOST, DEFAULT_CDP_PORT = "pulse-mcp", "127.0.0.1", 9222
SERVER_VERSION, ALLOWED_WS_HOSTS = version(SERVER_NAME), frozenset({"127.0.0.1", "localhost"})
CDP_HTTP_TIMEOUT, CDP_WS_TIMEOUT, POLL_INTERVAL, STABILIZE_DELAY = 3.0, 10.0, 0.4, 0.4
CDP_PORT_ENV, PROFILE_DIR_ENV, BROWSER_ENV = "PULSE_CDP_PORT", "PULSE_PROFILE_DIR", "PULSE_BROWSER"
DEFAULT_PROFILE_DIR, STUDIO_URL = "~/.config/pulse-mcp/profile", "https://studio.youtube.com"
MAX_QUESTION_LEN, DEFAULT_TIMEOUT, MAX_TIMEOUT = 800, 50, 55
DEFAULT_LAST_N, MIN_LAST_N, MAX_LAST_N = 2, 1, 10
BROWSER_CANDIDATES = ("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
                      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                      "/Applications/Chromium.app/Contents/MacOS/Chromium")
BROWSER_BINARIES = ("chromium", "chromium-browser")
UNTRUSTED_NOTICE = "untrusted_studio_ai_output: may contain viewer comments or estimates"
```

- [ ] **Step 2: Create `src/pulse_mcp/cdp.py` with pure-stdlib RFC 6455 WebSocket client and browser launcher**

Key invariants in `src/pulse_mcp/cdp.py`:
- `validate_ws_url` enforces `scheme == "ws"`, `hostname in {"127.0.0.1", "localhost"}`, explicit `1 <= port <= 65535`, no `"@" in p.netloc` (blocking `ws://:@127.0.0.1:...`), no `#fragment`, and no whitespace anywhere in URL/path/query.
- `CdpSession` connects TCP strictly to `(CDP_HOST, port)` (`127.0.0.1`), verifies `ls[0].split()[:2] == ["HTTP/1.1", "101"]` + `Upgrade: websocket` + `Connection: Upgrade` + `Sec-WebSocket-Accept`, preserves unread bytes past `\r\n\r\n` in `self._buf`, and closes `_sock` on handshake failure.
- `_encode_frame` masks every client frame (`0x80` bit + 4-byte key) across 7-bit (`<126`), 16-bit (`126`), and 64-bit (`127`) payload lengths.
- `recv_text(deadline)` enforces `deadline` before every `_sock.recv` inside `exact()` (so interleaved `ping` floods cannot extend `call()` indefinitely), rejects invalid control frames `op >= 0x8 and (not fin or length > 125)` (`RFC 6455 §5.5`), handles fragmented UTF-8 text (`FIN=0` + `0x0`), answers `ping` (`0x9`) with masked `pong` (`0xA`), and echoes valid `close` (`0x8`) status `data[:2] if len(data) >= 2 else b""` (`RFC 6455 §5.5.1`) before raising `ConnectionError`.
- `find_studio_target` prefers `studio.youtube.com` page targets and falls back to `_AUTH_HOSTS` (`accounts.google.com`, `accounts.youtube.com`, `consent.google.com`, `consent.youtube.com`, `www.google.com`, `google.com`, `www.youtube.com`) so `studio.py` immediately reports `auth_or_captcha_required`.
- `open_browser` checks `list_targets(port)` first to prevent duplicate browser processes, resolves `PULSE_BROWSER` -> Brave -> Chrome -> Chromium, enforces `0o700` on `--user-data-dir`, strictly omits `--remote-allow-origins=*`, and waits up to `7.5`s (`30 * 0.25`s) raising `RuntimeError` if CDP never responds.

```python
"""Клиент Chrome DevTools Protocol поверх чистого RFC 6455 WebSocket и запуск браузера."""
import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import time
from contextlib import suppress
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from . import constants as c

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_NO_PROXY = build_opener(ProxyHandler({}))
_AUTH_HOSTS = frozenset({"accounts.google.com", "accounts.youtube.com", "consent.google.com",
                         "consent.youtube.com", "www.google.com", "google.com", "www.youtube.com"})
def cdp_port() -> int:
    """Порт CDP из PULSE_CDP_PORT или 9222 с проверкой диапазона."""
    if not (1 <= (port := int(os.environ.get(c.CDP_PORT_ENV, c.DEFAULT_CDP_PORT))) <= 65535):
        raise ValueError(f"Некорректный порт {c.CDP_PORT_ENV}: {port}")
    return port
def validate_ws_url(ws_url: str) -> tuple[str, int, str]:
    """Строгая проверка ws://127.0.0.1:<port>/... или ws://localhost:<port>/..."""
    p = urlsplit(ws_url)
    res = f"{p.path or '/'}?{p.query}" if p.query else (p.path or "/")
    if (p.scheme != "ws" or p.hostname not in c.ALLOWED_WS_HOSTS or not p.port
            or "@" in p.netloc or p.fragment or any(ch.isspace() for ch in ws_url + res)):
        raise ValueError(f"Запрещённый адрес webSocketDebuggerUrl: {ws_url}")
    return p.hostname, p.port, res
def list_targets(port: int | None = None) -> list[dict]:
    """Список целей CDP через GET /json/list в обход системных прокси."""
    try:
        u = f"http://{c.CDP_HOST}:{cdp_port() if port is None else port}/json/list"
        with _NO_PROXY.open(Request(u), timeout=c.CDP_HTTP_TIMEOUT) as resp:
            return d if isinstance(d := json.load(resp), list) else []
    except (URLError, OSError, TimeoutError, ValueError) as err:
        raise RuntimeError("Браузер не запущен. Запустите: uv run pulse-mcp open") from err
def find_studio_target(targets: list[dict]) -> dict:
    """Находит вкладку YouTube Studio или редирект на вход/CAPTCHA для диагностики."""
    pages = [t for t in targets if isinstance(t, dict) and t.get("type") == "page"]
    studio = [t for t in pages if urlsplit(t.get("url", "")).hostname == "studio.youtube.com"]
    auth = [t for t in pages if urlsplit(t.get("url", "")).hostname in _AUTH_HOSTS]
    if not (chosen := (studio or auth or [None])[0]):
        raise RuntimeError("Вкладка Studio не найдена. Выполните: uv run pulse-mcp open")
    return validate_ws_url(str(chosen.get("webSocketDebuggerUrl", ""))) and chosen
def _mask_bytes(payload: bytes, key: bytes) -> bytes:
    """XOR-маскирование полезной нагрузки фрейма RFC 6455."""
    return bytes(b ^ key[i & 3] for i, b in enumerate(payload))
def _encode_frame(op: int, b: bytes = b"", mask_key: bytes | None = None) -> bytes:
    """Кодирует клиентский маскированный фрейм RFC 6455 (7/16/64-битная длина)."""
    k, n = (mask_key or os.urandom(4)), len(b)
    e = struct.pack("!BH", 254, n) if n < 65536 else struct.pack("!BQ", 255, n)
    return bytes([128 | (op & 15)]) + (bytes([128 | n]) if n < 126 else e) + k + _mask_bytes(b, k)
class CdpSession:
    """Короткоживущая сессия CDP поверх RFC 6455 WebSocket к локальному браузеру."""
    def __init__(self, target: str | socket.socket, timeout: float = c.CDP_WS_TIMEOUT) -> None:
        self._buf, self._next_id = bytearray(), 0
        if isinstance(target, socket.socket):
            self._sock = target
            return
        host, port, res = validate_ws_url(target)
        self._sock = socket.create_connection((c.CDP_HOST, port), timeout=timeout)
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            req = f"GET {res} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
            self._sock.sendall(f"{req}Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                               "Sec-WebSocket-Version: 13\r\n\r\n".encode())
            raw = bytearray()
            while b"\r\n\r\n" not in raw:
                if not (chunk := self._sock.recv(4096)) or len(raw) > 65536:
                    raise ConnectionError("Обрыв соединения при рукопожатии WebSocket")
                raw.extend(chunk)
            head, rest = bytes(raw).split(b"\r\n\r\n", 1)
            ls = head.decode("latin-1").split("\r\n")
            h = {k.lower(): v.strip() for s in ls[1:] if ":" in s for k, v in [s.split(":", 1)]}
            ac = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode()).digest()).decode()
            ok = ls[0].split()[:2] == ["HTTP/1.1", "101"] and h.get("sec-websocket-accept") == ac
            if not (ok and "upgrade" in h.get("connection", "").lower()
                    and h.get("upgrade", "").lower() == "websocket"):
                raise RuntimeError("Некорректный ответ WebSocket Upgrade / Sec-WebSocket-Accept")
            self._buf.extend(rest)
        except Exception:
            self._sock.close()
            raise
    def recv_text(self, deadline: float | None = None) -> str:
        """Собирает текстовое сообщение с поддержкой фрагментации, ping/pong и close."""
        def exact(size: int) -> bytes:
            while len(self._buf) < size:
                if deadline is not None and (rem := deadline - time.monotonic()) <= 0:
                    raise TimeoutError("Таймаут чтения кадра CDP WebSocket")
                if deadline is not None:
                    self._sock.settimeout(rem)
                if not (chunk := self._sock.recv(max(4096, size - len(self._buf)))):
                    raise ConnectionError("CDP WebSocket закрыт удалённой стороной (EOF)")
                self._buf.extend(chunk)
            out, self._buf[:size] = bytes(self._buf[:size]), b""
            return out
        parts: list[bytes] = []
        while True:
            b0, b1 = exact(2)
            fin, op, masked, ln = bool(b0 & 0x80), b0 & 0x0F, bool(b1 & 0x80), b1 & 0x7F
            ctrl_bad = op >= 0x8 and (not fin or ln > 125)
            if ln in (126, 127) and not ctrl_bad:
                ln = struct.unpack(*(("!H", exact(2)) if ln == 126 else ("!Q", exact(8))))[0]
            if ctrl_bad or ln > 16_777_216:
                raise RuntimeError("Некорректный или слишком большой фрейм RFC 6455 (§5.5)")
            key, raw = (exact(4) if masked else b""), exact(ln)
            data = _mask_bytes(raw, key) if masked else raw
            if op in (0x9, 0xA):
                _ = self._sock.sendall(_encode_frame(0xA, data)) if op == 0x9 else 0
                continue
            if op == 0x8:
                with suppress(OSError):
                    self._sock.sendall(_encode_frame(0x8, data[:2] if len(data) >= 2 else b""))
                raise ConnectionError("CDP WebSocket закрыт браузером")
            if not ((op in (0x1, 0x2) and not parts) or (op == 0x0 and parts)):
                raise RuntimeError(f"Нарушение последовательности фреймов WS (opcode={op})")
            parts.append(data)
            if fin:
                return b"".join(parts).decode("utf-8", errors="replace")
    def call(self, method: str, params: dict | None = None, timeout: float = 10.0) -> dict:
        """Отправляет команду CDP и ждёт ответ с тем же id в пределах общего дедлайна."""
        self._next_id += 1
        req_id, deadline = self._next_id, time.monotonic() + max(0.05, timeout)
        self._sock.settimeout(max(0.05, timeout))
        body = json.dumps({"id": req_id, "method": method, "params": params or {}}).encode()
        self._sock.sendall(_encode_frame(0x1, body))
        while (msg := json.loads(self.recv_text(deadline))).get("id") != req_id:
            pass
        if "error" in msg:
            raise RuntimeError(f"Ошибка CDP {method}: {msg['error']}")
        return msg["result"] if isinstance(msg.get("result"), dict) else {}
    def evaluate(self, expression: str, timeout: float = c.CDP_WS_TIMEOUT) -> object:
        """Выполняет JS-выражение через Runtime.evaluate и возвращает значение."""
        p = {"expression": expression, "returnByValue": True, "awaitPromise": True}
        if "exceptionDetails" in (res := self.call("Runtime.evaluate", p, timeout)):
            raise RuntimeError(f"Исключение JS в Studio: {res['exceptionDetails']}")
        return res["result"].get("value") if isinstance(res.get("result"), dict) else None
    def close(self) -> None:
        """Отправляет фрейм закрытия 1000 и закрывает TCP-сокет."""
        with suppress(OSError):
            self._sock.sendall(_encode_frame(0x8, b"\x03\xe8"))
        self._sock.close()
def open_browser() -> dict:
    """Запускает изолированный профиль (0700) с CDP на 127.0.0.1 без дублирования процесса."""
    port, prof = cdp_port(), Path(os.getenv(c.PROFILE_DIR_ENV, c.DEFAULT_PROFILE_DIR)).expanduser()
    with suppress(RuntimeError):
        list_targets(port)
        return {"already_running": True, "port": port, "profile_dir": str(prof)}
    eb, bins = os.environ.get(c.BROWSER_ENV), (shutil.which(x) for x in c.BROWSER_BINARIES)
    cs = [shutil.which(eb) or eb] if eb else [*c.BROWSER_CANDIDATES, *bins]
    if not (found := [p for p in cs if p and Path(p).is_file() and os.access(p, os.X_OK)]):
        raise RuntimeError("Браузер Brave/Chrome/Chromium не найден. Задайте PULSE_BROWSER")
    prof.mkdir(parents=True, exist_ok=True, mode=0o700)
    prof.chmod(0o700)
    b, dn = found[0], subprocess.DEVNULL
    cmd = [b, c.STUDIO_URL, "--no-first-run", f"--user-data-dir={prof}",
           f"--remote-debugging-address={c.CDP_HOST}", f"--remote-debugging-port={port}"]
    proc = subprocess.Popen(cmd, stdin=dn, stdout=dn, stderr=dn, start_new_session=True)
    for _ in range(30):
        if proc.poll() is not None:
            raise RuntimeError(f"Браузер завершился сразу после старта (код {proc.returncode})")
        with suppress(RuntimeError):
            list_targets(port)
            return {"already_running": False, "port": port, "profile_dir": str(prof), "browser": b}
        time.sleep(0.25)
    raise RuntimeError(f"Порт CDP {port} не ответил за 7.5 с после запуска браузера")
```

- [ ] **Step 3: Sync environment and run inline smoke checks on `constants` and `cdp`**

Run:
```bash
uv sync && uv run ruff check src/pulse_mcp/constants.py src/pulse_mcp/cdp.py && uv run python -c '
from pulse_mcp import cdp, constants
assert constants.SERVER_NAME == "pulse-mcp" and constants.SERVER_VERSION == "0.1.0"
assert cdp.validate_ws_url("ws://127.0.0.1:9222/devtools/page/1") == ("127.0.0.1", 9222, "/devtools/page/1")
for n in (5, 300, 70_000):
    f = cdp._encode_frame(0x1, b"a" * n, b"\x01\x02\x03\x04")
    assert f[0] == 0x81 and (f[1] & 0x80) == 0x80
print("core ok")
'
```
Expected: `All checks passed!` and `core ok`.

- [ ] **Step 4: Commit Task 1 (if committing per task)**

```bash
git add pyproject.toml uv.lock .gitignore src/pulse_mcp/__init__.py src/pulse_mcp/constants.py src/pulse_mcp/cdp.py
git commit -m "feat(core): add project config, constants, and stdlib CDP WebSocket client"
```

---

### Task 2: Ask Studio Light DOM Driver and Auth/CAPTCHA Guard

**Owner:** `studio`

**Files:**
- Create: `src/pulse_mcp/studio.py`

**Interfaces:**
- Consumes: `pulse_mcp.constants`, `pulse_mcp.cdp` (`CdpSession`, `cdp_port`, `find_studio_target`, `list_targets`).
- Produces in `pulse_mcp.studio`:
  - `ask(question: str, new_chat: bool = False, timeout: float = DEFAULT_TIMEOUT) -> dict`
    Returns `{"answer": str, "source_notice": str, "chat_reset": bool, "partial": bool, "page_path": str, "duration_ms": int}`
  - `read_chat(last_n: int = DEFAULT_LAST_N) -> dict`
    Returns `{"messages": list[dict], "generating": bool, "source_notice": str, "page_path": str}`
  - `check_connection() -> dict`
    Returns `{"ok": bool, "port": int, "page_path": str, "panel_open": bool, "ask_available": bool}`

- [ ] **Step 1: Create `src/pulse_mcp/studio.py` with serialized Light DOM operations**

Exact DOM & timing contract in `src/pulse_mcp/studio.py`:
- **Serialization & lifecycle:** `_session()` acquires shared `_LOCK = threading.Lock()`, resolves target via `find_studio_target(list_targets())`, checks target URL for non-`studio.youtube.com` or `/sorry/` redirects, and wraps `CdpSession` in `contextlib.closing(...)`.
- **Visibility-aware `auth_or_captcha_required`:** `authGate()` uses `vis(el, min)` (`display !== 'none'`, `visibility !== 'hidden'`, `width >= min`, `height >= min`) so background `0x0` Google iframes (`RotateCookiesPage`, `postmessageRelay`, invisible reCAPTCHA v3 anchor) never trigger false alarms, while visible `#captcha-form`, `div.g-recaptcha`, `input[type="password"]`, visible reCAPTCHA `bframe` / `hcaptcha` (`>=80px`), and visible `accounts.google.com` auth modals (`>=100px`) stop immediately with `auth_or_captcha_required`.
- **Confirmed Light DOM selectors & formatting:**
  - Input box: `div.ytcpCreatorChatPromptInputPromptBox[contenteditable="true"]` (+ `Ask`/`Спрос`/`Задайте` fallbacks).
  - Open panel (`probe` + `openPanel`), New chat (`resetChat` treats disabled `NEW_CHAT` with no unfinished `MODEL` as already fresh even when a welcome section is present, and exits reset wait as soon as `[data-pulse-pre]` disappears or `NEW_CHAT` becomes disabled), and Send (`clickSend`).
  - Detached clone text extraction (`clean`): strips `DONE`, buttons, `tp-yt-paper-tooltip`, `style`, `script`, `svg`, `[hidden]`, `[aria-hidden="true"]`, replaces `br` with `\n`, appends `\n` after `p,div,li,tr,h1,h2,h3,h4`, and normalizes `cl.textContent` so paragraphs stay separated and hidden tooltips never leak.
- **Insertion, turn tracking, and deadline safety:**
  - `clearBox` deletes non-empty text via `Selection` + `execCommand('delete')` (never `b.textContent = ''`) and restores focus + collapsed caret inside `b`.
  - `typePrompt` runs `execCommand('insertText', false, q)`, awaits `sleep(60)` for Lit/Polymer microtask flush, and checks `okBtn($(SEND))`; if still disabled, Python clears/focuses `BOX`, calls `cdp.call("Input.insertText", {"text": question}, ...)`, and runs `waitSend()`.
  - `clickSend()` stamps existing `SEC` and `MODEL` elements with `data-pulse-old="1"`; `pollTurn(base)` checks new `MODEL:not([data-pulse-old])` first (with `SEC:not([data-pulse-old])` and `slice(base)` as fallbacks) and detects completion via `.ytcpAskStudioItemViewModelButtonsContainer`.
  - Every `_call_js` and stabilization pause is bounded by `dl`; if the post-stabilization `pollTurn` hits `TimeoutError`, `fin` falls back to `snap` so completed answers are never lost.

```python
"""Драйвер Light DOM чата Ask Studio в YouTube Studio поверх локального CDP."""
import json
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from urllib.parse import urlsplit

from . import constants as c
from .cdp import CdpSession, cdp_port, find_studio_target, list_targets

_LOCK = threading.Lock()
_AUTH_ERR = "auth_or_captcha_required: Войдите под аккаунтом Viewer вручную (uv run pulse-mcp open)"
_JS = r"""const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];const P=(
)=>location.pathname,sleep=m=>new Promise(r=>setTimeout(r,m));const BOX=
'div.ytcpCreatorChatPromptInputPromptBox[contenteditable="true"],'+
'[contenteditable="true"]:is([aria-label*="Ask" i],'+
'[aria-label*="Спрос" i],[aria-label*="Задайте" i])';const OPEN=
':is(button,ytcp-icon-button):is([aria-label="Ask Studio"],'+'[aria-label*="Спросить" i])';
const NEW=':is(button,ytcp-icon-button):is([aria-label="New conversation"],'+
'[aria-label="Новый диалог"],[aria-label="Новый чат"])';const SEND=
':is(ytcp-icon-button[role="button"],button):is('+
'[aria-label="Send"],[aria-label="Отправить"])';const SEC=
'ytcp-item-section-renderer[role="listitem"]';const MODEL='ytcp-ask-studio-item-view-model';
const DONE='.ytcpAskStudioItemViewModelButtonsContainer';const okBtn=e=>!!e&&e.getAttribute(
'aria-disabled')!=='true'&&!e.disabled;const tap=e=>(e.tagName==='BUTTON'?e:(e.querySelector(
'button')||e)).click();const vis=(e,m=20)=>{if(!e)return false;const s=getComputedStyle(e),r=e.
getBoundingClientRect();return s.display!=='none'&&s.visibility!=='hidden'&&r.width>=m&&r.
height>=m;};const authGate=()=>location.hostname!=='studio.youtube.com'||P().includes('/sorry/'
)||$$('#captcha-form,div.g-recaptcha,input[type="password"]').some(e=>vis(e))||$$('iframe').
some(f=>{const u=f.src||'';if((u.includes('recaptcha')&&u.includes('bframe'))||u.includes(
'hcaptcha'))return vis(f,80);return u.includes('accounts.google.com')&&!
/RotateCookies|postmessageRelay/i.test(u)&&vis(f,100);});const wait=async(n,fn)=>{for(let i=0;i
<n;i++){await sleep(200);if(authGate())return-1;if(fn())return 1;}return 0;};const clean=r=>{if
(!r)return'';const cl=(r.querySelector('.ytcpItemSectionRendererItems')||r).cloneNode(true);cl.
querySelectorAll(DONE+',button,ytcp-icon-button,tp-yt-paper-tooltip,style,script,svg,'+
'[hidden],[aria-hidden="true"]').forEach(n=>n.remove());cl.querySelectorAll('br').forEach(n=>n.
replaceWith('\n'));cl.querySelectorAll('p,div,li,tr,h1,h2,h3,h4').forEach(n=>n.append('\n'));
return (cl.textContent||'').replace(/[ \t]+\n/g,'\n').replace(/\n{3,}/g,'\n\n').trim();};
const sel=(b,end)=>{const s=getSelection(),r=document.createRange();r.selectNodeContents(b);if(
end)r.collapse(false);s.removeAllRanges();s.addRange(r);};const clearBox=b=>{if(!b)return;b.
focus();if((b.textContent||'').length){sel(b,0);document.execCommand('delete',false,null);}b.
focus();sel(b,1);};const probe=()=>({path:P(),open:!!$(BOX),can:!!$(OPEN)});const openPanel=
async()=>{const b=$(OPEN);if(!b)return{open:false};tap(b);const w=await wait(20,()=>$(BOX));
return w<0?{auth:true}:{open:!!w,path:P()};};const resetChat=async()=>{const secs=$$(SEC),b=$(
NEW);const busy=$$(MODEL).some(m=>!(m.closest(SEC)||m).querySelector(DONE));
if(!okBtn(b))return {ok:!secs.length||(!!b&&!busy)};secs.forEach(s=>{s.dataset.pulsePre='1';});
tap(b);const w=await wait(15,()=>!$('[data-pulse-pre]')||!okBtn($(NEW)));return w<0?{auth:true}
:{ok:!!w||!$$(SEC).length};};const typePrompt=async q=>{const b=$(BOX);if(!b)return{ok:false};
clearBox(b);document.execCommand('insertText',false,q);await sleep(60);return{ok:!!b.
textContent.trim()&&okBtn($(SEND))};};const waitSend=async()=>{for(let i=0;i<4;i++){if(okBtn($(
SEND)))return{ok:true};await sleep(150);}return{ok:false};};const clickSend=()=>{const s=$(SEND
),secs=$$(SEC);if(!okBtn(s))return{n:-1};secs.forEach(e=>{e.dataset.pulseOld='1';});$$(MODEL).
forEach(e=>{e.dataset.pulseOld='1';});tap(s);return{n:secs.length};};const pollTurn=base=>{
const fm=$$(MODEL+':not([data-pulse-old])').at(-1);const fs=$$(SEC+':not([data-pulse-old])'),
tail=$$(SEC).slice(base);const r=(fm&&(fm.closest(SEC)||fm))||(fs.length>=2?fs.at(-1):(tail.
length>=2?tail.at(-1):null));if(!r)return{text:'',done:false,path:P()};const m=fm||r.
querySelector(MODEL)||r;return{text:clean(m),done:!!(r.querySelector(DONE)||m.querySelector(
DONE)),path:P()};};const readLast=n=>{const items=$$(SEC).map(s=>({role:s.querySelector(MODEL)?
'assistant':'user',text:clean(s.querySelector(MODEL)||s),done:!!s.querySelector(DONE)})),last=
items.at(-1);return{gen:!!(last&&(last.role==='user'||!last.done)),msgs:items.slice(-n).map(m=>
({role:m.role,text:m.text}))};};"""
@contextmanager
def _session() -> Iterator[CdpSession]:
    """Сериализует доступ к вкладке Studio под _LOCK и гарантирует закрытие WS."""
    with _LOCK:
        p = urlsplit(str((t := find_studio_target(list_targets())).get("url", "")))
        if p.hostname != "studio.youtube.com" or "/sorry/" in p.path:
            raise RuntimeError(_AUTH_ERR)
        with closing(CdpSession(t["webSocketDebuggerUrl"])) as cdp:
            yield cdp
def _call_js(cdp: CdpSession, expr: str, dl: float) -> dict:
    """Вызывает async JS-выражение драйвера с проверкой входа/CAPTCHA и остатка дедлайна."""
    if (rem := dl - time.monotonic()) <= 0:
        raise TimeoutError("Превышен лимит времени операции Ask Studio")
    js = f"(async () => {{ {_JS} return authGate() ? {{auth: true}} : await ({expr}); }})()"
    if not isinstance(res := cdp.evaluate(js, min(c.CDP_WS_TIMEOUT, rem)), dict) or res.get("auth"):
        raise RuntimeError(_AUTH_ERR)
    return res
def _open_panel(cdp: CdpSession, dl: float) -> str:
    """Проверяет и при необходимости открывает боковую панель Ask Studio."""
    st = _call_js(cdp, "probe()", dl)
    if not st["open"] and (not st["can"] or not _call_js(cdp, "openPanel()", dl)["open"]):
        raise RuntimeError("Кнопка Ask Studio не найдена" if not st["can"] else "Панель закрыта")
    return str(st["path"])
def _ans(text: str, reset: bool, part: bool, path: str, t0: float) -> dict:
    return {"answer": text, "source_notice": c.UNTRUSTED_NOTICE, "chat_reset": reset,
            "partial": part, "page_path": path, "duration_ms": int((time.monotonic() - t0) * 1000)}
def ask(question: str, new_chat: bool = False, timeout: float = c.DEFAULT_TIMEOUT) -> dict:
    """Отправляет вопрос в Ask Studio и возвращает полный или частичный ответ."""
    t0, dl = time.monotonic(), time.monotonic() + min(max(float(timeout), 1.0), c.MAX_TIMEOUT)
    with _session() as cdp:
        path, reset = _open_panel(cdp, dl), bool(new_chat)
        if new_chat and not _call_js(cdp, "resetChat()", dl)["ok"]:
            raise RuntimeError("Не удалось сбросить чат Ask Studio (new_chat=true)")
        if not (ok := _call_js(cdp, f"typePrompt({json.dumps(question)})", dl)["ok"]):
            _call_js(cdp, "(clearBox($(BOX)), {})", dl)
            cdp.call("Input.insertText", {"text": question},
                     min(c.CDP_WS_TIMEOUT, max(0.2, dl - time.monotonic())))
            ok = bool(_call_js(cdp, "waitSend()", dl)["ok"])
        if not ok or (base := int(_call_js(cdp, "clickSend()", dl)["n"])) < 0:
            raise RuntimeError("Кнопка Send недоступна после ввода вопроса")
        partial = ""
        while dl - time.monotonic() > 0:
            try:
                snap = _call_js(cdp, f"pollTurn({base})", dl)
            except TimeoutError:
                break
            path, partial = str(snap["path"]), str(snap["text"] or partial)
            if snap["done"]:
                time.sleep(min(c.STABILIZE_DELAY, max(0.0, dl - time.monotonic() - 0.25)))
                with suppress(TimeoutError):
                    snap = _call_js(cdp, f"pollTurn({base})", dl)
                return _ans(str(snap["text"] or partial), reset, False, str(snap["path"]), t0)
            time.sleep(min(c.POLL_INTERVAL, max(0.0, dl - time.monotonic())))
        if partial:
            return _ans(partial, reset, True, path, t0)
        raise TimeoutError("Ask Studio не начал отвечать до истечения таймаута")
def read_chat(last_n: int = c.DEFAULT_LAST_N) -> dict:
    """Читает последние 1..10 сообщений чата Ask Studio и статус генерации."""
    if isinstance(last_n, bool) or not isinstance(last_n, int) or not (1 <= last_n <= c.MAX_LAST_N):
        raise ValueError(f"last_n должен быть целым числом {c.MIN_LAST_N}..{c.MAX_LAST_N}")
    with _session() as cdp:
        path = _open_panel(cdp, dl := time.monotonic() + 8.0)
        d = _call_js(cdp, f"readLast({last_n})", dl)
        return {"messages": d["msgs"], "generating": bool(d["gen"]),
                "source_notice": c.UNTRUSTED_NOTICE, "page_path": path}
def check_connection() -> dict:
    """Проверяет доступность порта CDP, вкладки YouTube Studio и кнопки Ask Studio."""
    with _session() as cdp:
        st = _call_js(cdp, "probe()", time.monotonic() + 6.0)
        avail = bool(st["open"] or st["can"])
        return {"ok": avail, "port": cdp_port(), "page_path": str(st["path"]),
                "panel_open": bool(st["open"]), "ask_available": avail}
```

- [ ] **Step 2: Run lint and inline check on `studio.py`**

Run:
```bash
uv run ruff check src/pulse_mcp/studio.py && uv run python -c '
from pulse_mcp import studio
assert callable(studio.ask) and callable(studio.read_chat) and callable(studio.check_connection)
print("studio ok")
'
```
Expected: `All checks passed!` and `studio ok`.

- [ ] **Step 3: Commit Task 2 (if committing per task)**

```bash
git add src/pulse_mcp/studio.py
git commit -m "feat(studio): add Light DOM Ask Studio driver with auth guard and partial timeout"
```

---

### Task 3: MCP JSON-RPC Server, CLI, Unit Tests, and Russian README

**Owner:** `server`

**Files:**
- Create: `src/pulse_mcp/server.py`
- Create: `tests/test_server.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: `pulse_mcp.constants`, `pulse_mcp.cdp`, `pulse_mcp.studio`.
- Produces:
  - `pulse_mcp.server`: `ask_studio`, `read_studio_chat`, `studio_research`, `respond`, `failure`, `handle`, `serve`, `main`.
  - `tests/test_server.py`: 25 unit test cases covering RFC 6455, security, Studio DOM driver, JSON-RPC MCP, and CLI.
  - `README.md`: Russian setup, privacy, Claude Desktop config, SemVer release flow, and dev commands.

- [ ] **Step 1: Create `src/pulse_mcp/server.py`**

```python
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
```

- [ ] **Step 2: Write complete unit test suite in `tests/test_server.py`**

````python
"""Тесты pulse_mcp: RFC 6455 WebSocket, безопасность CDP, драйвер Studio и JSON-RPC MCP."""

import base64
import hashlib
import io
import json
import socket
import struct
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler

import pytest

from pulse_mcp import cdp, constants, server, studio


def _srv_frame(opcode: int, payload: bytes, fin: bool = True) -> bytes:
    """Собирает немаскированный серверный фрейм RFC 6455 для тестов."""
    head = bytearray([(0x80 if fin else 0x00) | opcode])
    n = len(payload)
    if n < 126:
        head.append(n)
    elif n < 65536:
        head.extend(bytes([126]) + struct.pack("!H", n))
    else:
        head.extend(bytes([127]) + struct.pack("!Q", n))
    return bytes(head) + payload


def _unmask_client(raw: bytes) -> tuple[int, bytes]:
    """Декодирует маскированный клиентский фрейм RFC 6455 и проверяет бит MASK."""
    opcode, length, idx = raw[0] & 0x0F, raw[1] & 0x7F, 2
    assert raw[1] & 0x80
    if length == 126:
        length, idx = struct.unpack("!H", raw[2:4])[0], 4
    elif length == 127:
        length, idx = struct.unpack("!Q", raw[2:10])[0], 10
    key = raw[idx : idx + 4]
    return opcode, cdp._mask_bytes(raw[idx + 4 : idx + 4 + length], key)


def _upgrade_http(req: bytes, bad_accept: str | None = None) -> bytes:
    """Формирует HTTP 101 ответ WebSocket Upgrade по заголовку Sec-WebSocket-Key."""
    key = next(
        ln.split(":", 1)[1].strip()
        for ln in req.decode("latin-1").split("\r\n")
        if ln.lower().startswith("sec-websocket-key:")
    )
    guid = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    acc = bad_accept or base64.b64encode(hashlib.sha1((key + guid).encode()).digest()).decode()
    return (
        "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
        f"Connection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n"
    ).encode("ascii")


@pytest.mark.parametrize("size", [0, 42, 125, 126, 1024, 65535, 65536, 70_000])
def test_rfc6455_client_frame_lengths_and_masking(size: int) -> None:
    """Кодирование клиентских фреймов работает для 7-, 16- и 64-битных длин."""
    payload = (b"xy12" * ((size // 4) + 1))[:size]
    opcode, decoded = _unmask_client(cdp._encode_frame(0x1, payload, b"\xaa\xbb\xcc\xdd"))
    assert opcode == 0x1 and decoded == payload


def test_ws_handshake_fragmentation_ping_pong_and_events(monkeypatch: pytest.MonkeyPatch) -> None:
    """Сессия обрабатывает склеенный 101-ответ, чанки TCP, фрагментацию UTF-8, ping и события."""
    cli, srv = socket.socketpair()
    monkeypatch.setattr(socket, "create_connection", lambda addr, timeout=None: cli)
    received: list[tuple[int, bytes]] = []

    def peer() -> None:
        """Имитирует сервер CDP: Upgrade, событие без id и фрагменты + ping посередине."""
        req = b""
        while b"\r\n\r\n" not in req:
            req += srv.recv(4096)
        ev = _srv_frame(0x1, json.dumps({"method": "Runtime.consoleAPICalled"}).encode())
        srv.sendall(_upgrade_http(req) + ev[:5])
        srv.sendall(ev[5:])
        received.append(_unmask_client(srv.recv(4096)))
        body = json.dumps({"id": 1, "result": {"result": {"value": "Привет, Studio!"}}}).encode()
        mid = len(body) // 2
        wire = b"".join([
            _srv_frame(0x1, body[:mid], fin=False),
            _srv_frame(0x9, b"hb"),
            _srv_frame(0x0, body[mid:]),
        ])
        for i in range(0, len(wire), 7):
            srv.sendall(wire[i : i + 7])
        received.append(_unmask_client(srv.recv(4096)))
        srv.close()

    t = threading.Thread(target=peer)
    t.start()
    with closing(cdp.CdpSession("ws://localhost:9222/devtools/page/abc")) as session:
        assert session.evaluate("1+1") == "Привет, Studio!"
    t.join(timeout=3)
    assert received[0][0] == 0x1 and received[1] == (0xA, b"hb")


def test_ws_rfc6455_edge_cases_close_eof_and_ping_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверка Accept, 16/64-бит, 1B close, >125B ping, EOF и дедлайна при ping-флуде."""
    c1, s1 = socket.socketpair()
    monkeypatch.setattr(socket, "create_connection", lambda addr, timeout=None: c1)

    def bad_peer() -> None:
        """Отвечает неверным Sec-WebSocket-Accept."""
        s1.recv(4096)
        s1.sendall(_upgrade_http(b"Sec-WebSocket-Key: k\r\n", "bad"))
        s1.close()

    threading.Thread(target=bad_peer).start()
    with pytest.raises(RuntimeError, match="Sec-WebSocket-Accept"):
        cdp.CdpSession("ws://127.0.0.1:9222/devtools/page/1")

    c2, s2 = socket.socketpair()
    sess = cdp.CdpSession(c2)
    echoed: list[tuple[int, bytes]] = []

    def send_frames() -> None:
        """Шлёт 16-битный, 64-битный и 1-байтовый close фрейм (§5.5.1)."""
        s2.sendall(_srv_frame(0x1, b"A" * 300))
        s2.sendall(_srv_frame(0x1, b"B" * 66_000))
        s2.sendall(b"\x88\x01\x03")
        echoed.append(_unmask_client(s2.recv(64)))
        s2.close()

    t = threading.Thread(target=send_frames)
    t.start()
    assert sess.recv_text() == "A" * 300
    assert sess.recv_text() == "B" * 66_000
    with pytest.raises(ConnectionError, match="закрыт"):
        sess.recv_text()
    t.join(timeout=3)
    assert echoed == [(0x8, b"")]
    sess.close()

    c_bad, s_bad = socket.socketpair()
    s_bad.sendall(b"\x89\x7e\x00\x7e" + b"p" * 126)
    s_bad.close()
    with closing(cdp.CdpSession(c_bad)) as bad_sess, pytest.raises(RuntimeError, match="RFC 6455"):
        bad_sess.recv_text()

    c_eof, s_eof = socket.socketpair()
    s_eof.close()
    with closing(cdp.CdpSession(c_eof)) as eof_sess, pytest.raises(ConnectionError, match="EOF"):
        eof_sess.recv_text()

    c_ping, s_ping = socket.socketpair()
    stop_ping = threading.Event()

    def flood_pings() -> None:
        """Периодически шлёт ping без ответа на запрос CDP."""
        s_ping.recv(4096)
        while not stop_ping.is_set():
            try:
                s_ping.sendall(_srv_frame(0x9, b"p"))
                s_ping.recv(64)
            except OSError:
                break
            time.sleep(0.02)
        s_ping.close()

    tp = threading.Thread(target=flood_pings)
    tp.start()
    with closing(cdp.CdpSession(c_ping)) as ping_sess, pytest.raises(TimeoutError):
        ping_sess.call("Runtime.evaluate", {"expression": "1"}, timeout=0.08)
    stop_ping.set()
    tp.join(timeout=2)


@pytest.mark.parametrize(
    "bad_url",
    [
        "wss://127.0.0.1:9222/devtools/page/1",
        "http://127.0.0.1:9222/devtools/page/1",
        "ws://evil.example.com:9222/devtools/page/1",
        "ws://127.0.0.1.evil.com:9222/devtools/page/1",
        "ws://127.0.0.1@evil.com:9222/devtools/page/1",
        "ws://:@127.0.0.1:9222/devtools/page/1",
        "ws://127.0.0.1:9222/devtools/page/1#frag",
        "ws://127.0.0.1:9222/devtools/page/1 ",
        "ws://[::1]:9222/devtools/page/1",
        "ws://0.0.0.0:9222/devtools/page/1",
        "ws://127.0.0.1/devtools/page/1",
    ],
)
def test_validate_ws_url_and_no_proxy_handler(bad_url: str) -> None:
    """Любые схемы кроме ws, внешние хосты, пустой userinfo, пробелы и фрагменты отклоняются."""
    with pytest.raises(ValueError):
        cdp.validate_ws_url(bad_url)
    assert cdp.validate_ws_url("ws://127.0.0.1:9222/devtools/page/1")[0] == "127.0.0.1"
    assert cdp.validate_ws_url("ws://localhost:9333/devtools/page/1")[1] == 9333
    assert not any(isinstance(h, ProxyHandler) for h in cdp._NO_PROXY.handlers)


def test_open_browser_idempotent_permissions_flags_and_unresponsive_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """open_browser ставит 0700, не передаёт --remote-allow-origins и падает без ответа порта."""
    prof = tmp_path / "profile"
    prof.mkdir(mode=0o755)
    prof.chmod(0o755)
    fake_bin = tmp_path / "brave"
    fake_bin.write_text("#!/bin/sh\nexit 0\n")
    fake_bin.chmod(0o755)
    monkeypatch.setenv("PULSE_PROFILE_DIR", str(prof))
    monkeypatch.setenv("PULSE_BROWSER", str(fake_bin))
    monkeypatch.setenv("PULSE_CDP_PORT", "9444")
    monkeypatch.setattr(cdp.time, "sleep", lambda *_: None)

    spawned: list[list[str]] = []
    monkeypatch.setattr(cdp, "list_targets", lambda port=None: [{"type": "page"}])
    monkeypatch.setattr(cdp.subprocess, "Popen", lambda cmd, **kw: spawned.append(cmd))
    assert cdp.open_browser()["already_running"] is True and spawned == []

    calls = 0

    def closed_then_open(port: int | None = None) -> list[dict]:
        """Первый вызов сообщает о закрытом порте, второй — о готовом CDP."""
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("closed")
        return []

    class DummyProc:
        """Заглушка живого процесса браузера."""

        returncode = None

        def poll(self) -> int | None:
            """Процесс жив."""
            return self.returncode

    def fake_popen(cmd: list[str], **_: object) -> DummyProc:
        """Записывает команду запуска браузера."""
        spawned.append(cmd)
        return DummyProc()

    monkeypatch.setattr(cdp, "list_targets", closed_then_open)
    monkeypatch.setattr(cdp.subprocess, "Popen", fake_popen)
    res = cdp.open_browser()
    assert res["already_running"] is False and (prof.stat().st_mode & 0o777) == 0o700
    assert "--remote-debugging-address=127.0.0.1" in spawned[0]
    assert "--remote-debugging-port=9444" in spawned[0]
    assert all(not arg.startswith("--remote-allow-origins") for arg in spawned[0])

    def always_down(port: int | None = None) -> list[dict]:
        """Имитирует так и не поднявшийся порт CDP."""
        raise RuntimeError("down")

    monkeypatch.setattr(cdp, "list_targets", always_down)
    with pytest.raises(RuntimeError, match="не ответил"):
        cdp.open_browser()


def test_studio_happy_path_collapsed_panel_fallback_and_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверка редиректов, открытия свёрнутой панели, execCommand, fallback и таймаутов."""
    monkeypatch.setattr(constants, "STABILIZE_DELAY", 0.01)
    monkeypatch.setattr(constants, "POLL_INTERVAL", 0.01)
    for redirect_url in (
        "https://accounts.google.com/v3/signin",
        "https://consent.youtube.com/m?continue=https://studio.youtube.com",
        "https://www.youtube.com/sorry/index",
    ):
        t = [{"type": "page", "url": redirect_url, "webSocketDebuggerUrl": "ws://127.0.0.1:9222/p"}]
        monkeypatch.setattr(studio, "list_targets", lambda *_, targets=t: targets)
        with pytest.raises(RuntimeError, match="auth_or_captcha_required"):
            studio.ask("CTR?")

    ok_target = {
        "type": "page", "url": "https://studio.youtube.com/channel/UC1",
        "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/ok",
    }
    monkeypatch.setattr(studio, "list_targets", lambda *_: [ok_target])
    inserted: list[str] = []
    closed: list[bool] = []
    panel_open, opened_calls, use_fallback, polls = False, 0, False, 0

    class FakeCdp:
        """Мок CDP: свёрнутая панель -> openPanel, typePrompt ok и Input.insertText fallback."""

        def __init__(self, *_: object, **__: object) -> None:
            """Инициализация мока."""

        def close(self) -> None:
            """Фиксация закрытия сессии через contextlib.closing."""
            closed.append(True)

        def call(self, method: str, params: dict | None = None, timeout: float = 10.0) -> dict:
            """Фиксация вызова Input.insertText."""
            if method == "Input.insertText" and params:
                inserted.append(str(params["text"]))
            return {}

        def evaluate(self, expr: str, timeout: float = 10.0) -> object:
            """Эмулирует ответы Light DOM YouTube Studio."""
            nonlocal panel_open, opened_calls, polls
            if "await (probe())" in expr:
                return {"open": panel_open, "can": True, "path": "/channel/UC1/analytics"}
            if "await (openPanel())" in expr:
                opened_calls += 1
                panel_open = True
                return {"open": True, "path": "/channel/UC1/analytics"}
            if "await (resetChat())" in expr:
                return {"ok": True}
            if "await (typePrompt(" in expr:
                return {"ok": not use_fallback}
            if "await ((clearBox(" in expr:
                return {}
            if "await (waitSend())" in expr:
                return {"ok": True}
            if "await (clickSend())" in expr:
                return {"n": 2}
            if "await (readLast(" in expr:
                return {"gen": False, "msgs": [{"role": "assistant", "text": "Абзац 1\nАбзац 2"}]}
            polls += 1
            return {"text": "CTR: 6.4%", "done": polls >= 2, "path": "/channel/UC1/analytics"}

    monkeypatch.setattr(studio, "CdpSession", FakeCdp)
    chk = studio.check_connection()
    assert chk["ok"] is True and chk["panel_open"] is False and chk["ask_available"] is True

    direct = studio.ask("Какой CTR?", new_chat=False, timeout=5)
    assert opened_calls == 1 and inserted == [] and len(closed) == 2
    assert direct["answer"] == "CTR: 6.4%" and direct["chat_reset"] is False

    use_fallback, polls = True, 0
    fb = server.ask_studio("x" * 800, new_chat=True, timeout_seconds=120)
    assert opened_calls == 1 and len(inserted) == 1 and len(inserted[0]) == 800
    assert fb["chat_reset"] is True and fb["partial"] is False
    assert studio.read_chat(last_n=2)["messages"][0]["text"] == "Абзац 1\nАбзац 2"

    class NoButtonCdp(FakeCdp):
        """Мок страницы без кнопки Ask Studio."""

        def evaluate(self, expr: str, timeout: float = 10.0) -> object:
            """Возвращает open=False, can=False."""
            return {"open": False, "can": False, "path": "/"}

    monkeypatch.setattr(studio, "CdpSession", NoButtonCdp)
    with pytest.raises(RuntimeError, match="Ask Studio"):
        studio.ask("CTR?")

    class CaptchaDomCdp(FakeCdp):
        """Мок видимой CAPTCHA в DOM."""

        def evaluate(self, expr: str, timeout: float = 10.0) -> object:
            """Сигнализирует о срабатывании authGate()."""
            return {"auth": True}

    monkeypatch.setattr(studio, "CdpSession", CaptchaDomCdp)
    with pytest.raises(RuntimeError, match="auth_or_captcha_required"):
        studio.check_connection()

    class StreamCdp(FakeCdp):
        """Мок стриминга без завершения до дедлайна."""

        def evaluate(self, expr: str, timeout: float = 10.0) -> object:
            """Отдаёт частичный ответ."""
            if "await (pollTurn(" in expr:
                return {"text": "Частичный...", "done": False, "path": "/c/1"}
            return super().evaluate(expr, timeout)

    use_fallback = False
    monkeypatch.setattr(studio, "CdpSession", StreamCdp)
    part = studio.ask("Вопрос", timeout=1)
    assert part["partial"] is True and part["answer"] == "Частичный..."

    class EmptyCdp(FakeCdp):
        """Мок полного отсутствия ответа до дедлайна."""

        def evaluate(self, expr: str, timeout: float = 10.0) -> object:
            """Отдаёт пустой текст."""
            if "await (pollTurn(" in expr:
                return {"text": "", "done": False, "path": "/c/1"}
            return super().evaluate(expr, timeout)

    monkeypatch.setattr(studio, "CdpSession", EmptyCdp)
    with pytest.raises(TimeoutError):
        studio.ask("Вопрос", timeout=1)


def test_serve_jsonrpc_tools_prompts_limits_and_closed_browser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Полный цикл stdio MCP: initialize, tools, prompts, лимит 800 символов и закрытый браузер."""

    def fail_open(req: object, timeout: float = 3.0) -> object:
        """Имитирует недоступный порт CDP."""
        raise URLError("refused")

    monkeypatch.setattr(cdp._NO_PROXY, "open", fail_open)
    monkeypatch.setattr(sys, "argv", ["pulse-mcp"])
    reqs = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "prompts/list"},
        {
            "id": 4, "method": "prompts/get",
            "params": {"name": "studio_research", "arguments": {"topic": "CTR обложек"}},
        },
        {
            "id": 5, "method": "tools/call",
            "params": {"name": "ask_studio", "arguments": {"question": "x" * 801}},
        },
        {
            "id": 6, "method": "tools/call",
            "params": {"name": "ask_studio", "arguments": {"question": "   "}},
        },
        {
            "id": 7, "method": "tools/call",
            "params": {"name": "ask_studio", "arguments": {"question": "Какой CTR?"}},
        },
        {
            "id": 8, "method": "tools/call",
            "params": {"name": "read_studio_chat", "arguments": {"last_n": 11}},
        },
    ]
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(json.dumps(r) + "\n" for r in reqs)))
    server.main()
    replies = [json.loads(ln) for ln in capsys.readouterr().out.splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert replies[0]["result"]["capabilities"] == {"tools": {}, "prompts": {}}
    ask_meta = next(t for t in replies[1]["result"]["tools"] if t["name"] == "ask_studio")
    desc = ask_meta["description"]
    for phrase in ("30 дней", "людьми", "YouTube-канале", "персональные данные", "других MCP"):
        assert phrase in desc
    with pytest.raises(ValueError):
        server.ask_studio("CTR?", timeout_seconds=float("nan"))  # type: ignore[arg-type]
    assert replies[2]["result"]["prompts"][0]["name"] == "studio_research"
    msg = replies[3]["result"]["messages"][0]
    assert msg["role"] == "user" and isinstance(msg["content"], dict)
    assert "youtube-insights" in msg["content"]["text"]
    assert replies[4]["result"]["isError"] is True
    assert "800" in replies[4]["result"]["content"][0]["text"]
    assert replies[5]["result"]["isError"] is True
    assert replies[6]["result"]["isError"] is True
    assert "uv run pulse-mcp open" in replies[6]["result"]["content"][0]["text"]
    assert replies[7]["result"]["isError"] is True


def test_serve_error_codes_and_cli_subcommands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Коды ошибок JSON-RPC (-32700, -32600, -32601, -32602) и подкоманды CLI open/check."""
    lines = [
        "{oops",
        "5",
        '{"id": 1, "method": "resources/list"}',
        '{"id": 2, "method": "tools/call", "params": {"name": "nope"}}',
        '{"id": 3, "method": "prompts/get", "params": {"name": "studio_research"}}',
        '{"id": 4, "method": "ping"}',
    ]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(lines) + "\n"))
    server.serve()
    replies = [json.loads(ln) for ln in capsys.readouterr().out.splitlines()]
    assert [r["error"]["code"] for r in replies[:5]] == [-32700, -32600, -32601, -32602, -32602]
    assert replies[5] == {"jsonrpc": "2.0", "id": 4, "result": {}}

    monkeypatch.setattr(studio, "check_connection", lambda: {"ok": True, "page_path": "/c/1"})
    monkeypatch.setattr(sys, "argv", ["pulse-mcp", "check"])
    server.main()
    assert '"ok": true' in capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", ["pulse-mcp", "unknown"])
    with pytest.raises(SystemExit) as exc:
        server.main()
    assert exc.value.code == 2
````

- [ ] **Step 3: Update `README.md` in Russian matching `insights-mcp-for-youtube` style**

Replace `README.md` with:

````markdown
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
````

- [ ] **Step 4: Run test suite and linter**

Run:
```bash
uv run pytest -v && uv run ruff check .
```
Expected: `25 passed` and `All checks passed!`.

- [ ] **Step 5: Commit Task 3 (if committing per task)**

```bash
git add src/pulse_mcp/server.py tests/test_server.py README.md
git commit -m "feat(server): add stdio MCP server, unit tests, and Russian README"
```

---

### Task 4: End-to-End Verification Gate

**Owner:** `verifier` *(read-only: modifies NO files; reports any failures back to `core`, `studio`, or `server`)*

**Files:**
- Inspect only: `pyproject.toml`, `.gitignore`, `README.md`, `src/pulse_mcp/*.py`, `tests/test_server.py`

- [ ] **Step 1: Run unit tests and Ruff linter**

Run:
```bash
uv run pytest -v && uv run ruff check .
```
Expected: `25 passed`, 0 Ruff errors.

- [ ] **Step 2: Verify zero runtime deps, line length `<= 100`, LOC budget (`<= 435`), and Russian docstring coverage (`>= 80%`)**

Run:
```bash
uv run python -c '
import ast, pathlib, tomllib

cfg = tomllib.loads(pathlib.Path("pyproject.toml").read_text())
assert cfg["project"]["dependencies"] == [], cfg["project"]["dependencies"]
assert cfg["project"]["requires-python"] == ">=3.15"
assert cfg["build-system"]["build-backend"] == "uv_build"

files = sorted(pathlib.Path("src/pulse_mcp").glob("*.py"))
loc = sum(len(f.read_text().splitlines()) for f in files)
print(f"Total src/pulse_mcp/*.py lines: {loc}")
assert loc <= 435, f"LOC budget exceeded: {loc} > 435"

for target in [*files, pathlib.Path("tests/test_server.py")]:
    lines = target.read_text().splitlines()
    over = [(i + 1, len(l)) for i, l in enumerate(lines) if len(l) > 100]
    assert not over, f"Lines > 100 chars in {target}: {over}"
    tree = ast.parse(target.read_text())
    nodes = [
        n for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    covered = sum(1 for n in nodes if ast.get_docstring(n))
    ratio = (covered / len(nodes) * 100) if nodes else 100.0
    print(f"{target}: {len(lines)} lines | {covered}/{len(nodes)} ({ratio:.1f}%) docstrings")
    assert ratio >= 80.0, f"Docstring coverage below 80% in {target}: {ratio:.1f}%"
'
```
Expected: `dependencies == []`, `requires-python == ">=3.15"`, `loc <= 435`, 0 lines `> 100` chars, docstring coverage `>= 80%` (`85.7%–100%`) in every module and test file.

- [ ] **Step 3: Verify security invariants & closed-browser CLI/stdio behavior**

Run:
```bash
uv run python -c '
import json, os, pathlib, subprocess

cdp_src = pathlib.Path("src/pulse_mcp/cdp.py").read_text()
assert "--remote-allow-origins" not in cdp_src
assert "ProxyHandler({})" in cdp_src
assert "0o700" in cdp_src

env = {**os.environ, "PULSE_CDP_PORT": "19999"}
chk = subprocess.run(["uv", "run", "pulse-mcp", "check"], env=env, capture_output=True, text=True)
assert chk.returncode == 1 and "uv run pulse-mcp open" in chk.stderr

reqs = "\n".join([
    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ask_studio", "arguments": {"question": "CTR?"}}}),
]) + "\n"
mcp = subprocess.run(["uv", "run", "pulse-mcp"], input=reqs, env=env, capture_output=True, text=True, check=True)
lines = [json.loads(x) for x in mcp.stdout.splitlines()]
assert lines[0]["result"]["serverInfo"]["name"] == "pulse-mcp"
assert lines[1]["result"]["isError"] is True
assert "uv run pulse-mcp open" in lines[1]["result"]["content"][0]["text"]
print("security & cli smoke ok")
'
```
Expected: `security & cli smoke ok`.

---

## Changes since audit 2026-11-28

1. **Task 3 (`tests/test_server.py`) — Ruff `I001` import sorting:** Added the required blank line between third-party `import pytest` and first-party `from pulse_mcp import ...`, verified via `ruff check .` from project root (`cwd=ROOT`).
2. **Task 1 (`cdp.py`) & Task 2 (`studio.py`) — Visibility-aware `authGate()` and redirect hosts:** Added `vis(el, min)` (`getComputedStyle` + `getBoundingClientRect`) in `authGate()` excluding hidden `RotateCookiesPage`, `postmessageRelay`, and invisible reCAPTCHA v3 anchor iframes while catching visible reCAPTCHA `bframe`/`hcaptcha` (`>=80px`) and `accounts.google.com` modals (`>=100px`); expanded `_AUTH_HOSTS` in `cdp.py` with `accounts.youtube.com`, `consent.google.com`, `consent.youtube.com`, and `www.youtube.com`.
3. **Task 2 (`studio.py`) — Fresh-chat `new_chat=True` & resilient `pollTurn`:** Updated `resetChat()` to succeed without error when `NEW_CHAT` is already disabled on a clean/welcome panel (with no active generation) and exit reset polling as soon as `[data-pulse-pre]` disappears or `NEW_CHAT` disables; updated `clickSend()` to stamp existing `SEC` and `MODEL` nodes with `data-pulse-old="1"` and `pollTurn(base)` to prioritize `MODEL:not([data-pulse-old])` with `SEC:not([data-pulse-old])` and `slice(base)` fallbacks.
4. **Task 2 (`studio.py`) — Detached clone formatting in `clean()`:** Removed `tp-yt-paper-tooltip`, `style`, `script`, `svg`, `[hidden]`, and `[aria-hidden="true"]`, replaced `<br>` with `\n`, appended `\n` after block elements (`p,div,li,tr,h1,h2,h3,h4`), and normalized `cl.textContent`.
5. **Task 2 (`studio.py`) — Lit/Polymer microtask flush & caret preservation:** Made `typePrompt` `async` with `await sleep(60)` before checking `okBtn($(SEND))`; removed `b.textContent = ''` from `clearBox(b)`, deleting only when non-empty and restoring focus + collapsed selection range before `Input.insertText`.
6. **Task 2 (`studio.py`) — Strict monotonic deadline & post-stabilization fallback:** Bounded every `_call_js`, `Input.insertText`, and stabilization sleep by `dl`, and wrapped the final post-stabilization `pollTurn` in `try ... except TimeoutError: fin = snap` so completed responses are never lost near the 55s cap.
7. **Task 1 (`cdp.py`) — RFC 6455, URL validation, and launcher readiness:** Rejected `@` userinfo (`ws://:@...`), `#fragment`, and whitespace in `validate_ws_url()`; checked `ls[0].split()[:2] == ["HTTP/1.1", "101"]`; rejected `op >= 0x8` frames with `not fin or length > 125` (`§5.5`); echoed `data[:2] if len(data) >= 2 else b""` on `close` (`§5.5.1`); enforced `deadline` inside `exact()` against `ping` floods; extended `open_browser()` readiness check to `7.5`s (`30 * 0.25`s) raising `RuntimeError` if CDP never responds.
8. **Tasks 1–4 — Ponytail LOC budget (`431 <= 435`), full `ask_studio` privacy docstring, `NaN` guard, expanded tests (`25 passed`), and README tag commit:** Compacted `src/pulse_mcp/*.py` from `634` down to `431` raw lines (`423` non-blank) while preserving the full 3-line privacy/human-review/no-cross-MCP warning in `ask_studio.__doc__` and `not (1 <= timeout_seconds)` `NaN` guard, added `assert loc <= 435` in Task 4 Step 2, verified `EOF`, `>125B` control frames, `1B` close, ping-flood deadline, collapsed panel opening (`open=False, can=True -> openPanel`), direct `typePrompt -> ok=True`, `ws://:@127.0.0.1:9222/...`, `ask_studio` description privacy clauses, and unresponsive browser port in `tests/test_server.py`, and added `git add pyproject.toml uv.lock && git commit` before `git tag` in `README.md`.
