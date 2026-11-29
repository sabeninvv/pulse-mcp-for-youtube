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
