"""Тесты pulse_mcp: RFC 6455 WebSocket, безопасность CDP, драйвер Studio и JSON-RPC MCP."""

import base64
import hashlib
import io
import json
import shutil
import socket
import struct
import subprocess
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


def _js_runner() -> list[str]:
    """Возвращает команду запуска доступного JS-движка (jsc на macOS или node)."""
    jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"
    if Path(jsc).is_file():
        return [jsc, "-e"]
    if node := shutil.which("node"):
        return [node, "-e"]
    pytest.skip("Нет локального JS-движка (jsc/node)")


_DOM_HARNESS = r"""
const setTimeout = fn => { fn(); };
const location = { hostname: 'studio.youtube.com', pathname: '/channel/UC1' };
const getComputedStyle = () => ({ display: 'block', visibility: 'visible' });
const camel = s => s.replace(/[A-Z]/g, c => '-' + c.toLowerCase());
class El {
  constructor(tag, attrs = {}, kids = [], onClick = null) {
    this.tagName = tag.toUpperCase();
    this.attrs = { ...attrs };
    this.children = [];
    this.parent = null;
    this.onClick = onClick;
    this.dataset = new Proxy({}, {
      set: (_, k, v) => { this.attrs['data-' + camel(String(k))] = String(v); return true; },
      get: (_, k) => this.attrs['data-' + camel(String(k))],
    });
    kids.forEach(c => this.append(c));
  }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  getBoundingClientRect() { return { width: 200, height: 40 }; }
  click() { if (this.onClick) this.onClick(); }
  append(c) { if (c instanceof El) c.parent = this; this.children.push(c); }
  remove() {
    if (!this.parent) return;
    this.parent.children = this.parent.children.filter(c => c !== this);
    this.parent = null;
  }
  replaceWith(v) {
    if (!this.parent) return;
    const i = this.parent.children.indexOf(this);
    if (i >= 0) this.parent.children.splice(i, 1, v);
  }
  cloneNode() {
    const kids = this.children.map(c => c instanceof El ? c.cloneNode() : c);
    return new El(this.tagName, this.attrs, kids);
  }
  get textContent() {
    return this.children.map(c => c instanceof El ? c.textContent : c).join('');
  }
  matches(sel) {
    return sel.split(',').map(s => s.trim()).filter(Boolean).some(part => {
      if (part === '*') return true;
      const notM = part.match(/^(.*):not\(\[([^\]=]+)\]\)$/);
      if (notM) return this.matches(notM[1]) && !(notM[2] in this.attrs);
      if (part.startsWith('.')) {
        return (this.attrs.class || '').split(/\s+/).includes(part.slice(1));
      }
      const aM = part.match(/^([a-z0-9-]*)?\[([^\]=]+)(?:="([^"]*)")?\]$/i);
      if (aM) {
        if (aM[1] && this.tagName !== aM[1].toUpperCase()) return false;
        return aM[3] !== undefined ? this.attrs[aM[2]] === aM[3] : (aM[2] in this.attrs);
      }
      if (part.includes(':is(')) {
        const lbl = this.attrs['aria-label'] || '';
        return (part.includes('New conversation') && lbl === 'New conversation')
          || (part.includes('"Send"') && lbl === 'Send')
          || (part.includes('Ask Studio') && lbl === 'Ask Studio');
      }
      if (part.includes('ytcpCreatorChatPromptInputPromptBox')) {
        return (this.attrs.class || '').includes('ytcpCreatorChatPromptInputPromptBox');
      }
      return this.tagName === part.toUpperCase();
    });
  }
  closest(sel) {
    for (let e = this; e; e = e.parent) if (e.matches(sel)) return e;
    return null;
  }
  walk(out = []) {
    for (const c of this.children) if (c instanceof El) { out.push(c); c.walk(out); }
    return out;
  }
  querySelectorAll(sel) {
    if (sel.includes(' .ytcpItemSectionRendererItems > *')) {
      const res = [];
      for (const s of this.querySelectorAll(SEC)) {
        const box = s.querySelector('.ytcpItemSectionRendererItems');
        if (box) res.push(...box.children.filter(c => c instanceof El));
      }
      return res;
    }
    return this.walk().filter(e => e.matches(sel));
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
const document = new El('root');
"""

_DOM_SCENARIO = r"""
(async () => {
  const panel = new El('ytcp-engagement-panel-section-list-renderer',
    { visibility: 'ENGAGEMENT_PANEL_VISIBILITY_HIDDEN' });
  const inertWrap = new El('div', { inert: '' });
  const box = new El('div', {
    class: 'ytcpCreatorChatPromptInputPromptBox', contenteditable: 'true',
  });
  inertWrap.append(box); panel.append(inertWrap);
  const itemsBox = new El('div', { class: 'ytcpItemSectionRendererItems' });
  const sec = new El('ytcp-item-section-renderer', { role: 'listitem' }, [itemsBox]);
  const zero = new El('ytcp-ask-studio-zero-state-view-model', {}, ['Привет! Спросите о канале']);
  itemsBox.append(zero);
  let newClicks = 0, sendClicks = 0;
  const newBtn = new El('button', { 'aria-label': 'New conversation' }, [], () => {
    newClicks++; itemsBox.children = [zero];
  });
  const sendBtn = new El('button', { 'aria-label': 'Send' }, [], () => { sendClicks++; });
  document.append(panel); document.append(sec); document.append(newBtn); document.append(sendBtn);

  const out = {};
  out.openInert = boxOpen();
  delete inertWrap.attrs.inert;
  out.openHiddenVis = boxOpen();
  panel.attrs.visibility = 'ENGAGEMENT_PANEL_VISIBILITY_EXPANDED';
  out.openVisible = boxOpen();
  out.zeroRead = readLast(5);
  out.zeroReset = await resetChat();
  out.zeroNewClicks = newClicks;

  const u1 = new El('ytcp-ask-studio-user-turn-view-model', {}, ['Какой CTR?']);
  const tbl = new El('table', {}, [
    new El('tr', {}, [new El('th', {}, ['Видео']), new El('th', {}, ['CTR'])]),
    new El('tr', {}, [new El('td', {}, ['A']), new El('td', {}, ['6.4%'])]),
  ]);
  const m1 = new El('ytcp-ask-studio-item-view-model', {}, [
    new El('markdown-div', {}, [new El('p', {}, ['Сводка']), tbl]),
  ]);
  const m1Done = new El('ytcp-ask-studio-item-view-model', {}, [
    new El('div', { class: 'ytcpAskStudioItemViewModelButtonsContainer' }, [
      new El('button', {}, ['Like']),
    ]),
  ]);
  itemsBox.append(u1); itemsBox.append(m1); itemsBox.append(m1Done);
  out.t1Read = readLast(5);
  out.t1Poll = pollTurn(0);

  out.t2Send = clickSend();
  const u2 = new El('ytcp-ask-studio-user-turn-view-model', {}, ['А просмотры?']);
  itemsBox.append(u2);
  out.t2PollPending = pollTurn(out.t2Send.n);
  out.t2ReadPending = readLast(5);
  const m2 = new El('ytcp-ask-studio-item-view-model', {}, [
    new El('markdown-div', {}, [new El('p', {}, ['12 000'])]),
  ]);
  itemsBox.append(m2);
  out.t2PollStream = pollTurn(out.t2Send.n);
  newBtn.attrs['aria-disabled'] = 'true';
  out.t2ResetBusy = await resetChat();
  const m2b = new El('ytcp-ask-studio-item-view-model', {}, [
    new El('markdown-div', {}, [new El('p', {}, ['+15%'])]),
  ]);
  const m2Done = new El('ytcp-ask-studio-item-view-model', {}, [
    new El('div', { class: 'ytcpAskStudioItemViewModelButtonsContainer' }),
  ]);
  itemsBox.append(m2b); itemsBox.append(m2Done);
  out.t2PollDone = pollTurn(out.t2Send.n);
  out.t2ReadDone = readLast(5);
  delete newBtn.attrs['aria-disabled'];
  out.t2ResetOk = await resetChat();
  out.afterResetRead = readLast(5);
  out.clicks = { newClicks, sendClicks };
  const log = typeof print === 'function' ? print : console.log;
  log(JSON.stringify(out));
})();
if (typeof drainMicrotasks === 'function') drainMicrotasks();
"""


def test_studio_js_drawer_visibility_and_zero_state_invariants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Инварианты _JS: boxOpen, groupMsgs/pollTurn/readLast/resetChat в живой структуре DOM."""
    js = studio._JS.replace("\n", "")
    assert "const USER='ytcp-ask-studio-user-turn-view-model';" in js
    assert "b.closest('[inert]')" in js
    assert "ENGAGEMENT_PANEL_VISIBILITY_HIDDEN" in js
    assert "open:boxOpen()" in js and "open:!!$(BOX)" not in js
    assert "wait(25,boxOpen)" in js and "wait(20,()=>$(BOX))" not in js
    assert "cl.querySelectorAll('td,th').forEach(n=>n.append('\\t'));" in js

    script = _DOM_HARNESS + "\n" + studio._JS + "\n" + _DOM_SCENARIO
    proc = subprocess.run([*_js_runner(), script], capture_output=True, text=True, check=True)
    res = json.loads(proc.stdout.strip().splitlines()[-1])

    assert res["openInert"] is False
    assert res["openHiddenVis"] is False
    assert res["openVisible"] is True
    assert res["zeroRead"] == {"gen": False, "msgs": []}
    assert res["zeroReset"] == {"ok": True} and res["zeroNewClicks"] == 0

    t1_text = "Сводка\nВидео\tCTR\nA\t6.4%"
    assert res["t1Read"] == {
        "gen": False,
        "msgs": [
            {"role": "user", "text": "Какой CTR?"},
            {"role": "assistant", "text": t1_text},
        ],
    }
    assert res["t1Poll"] == {"text": t1_text, "done": True, "path": "/channel/UC1"}

    assert res["t2Send"] == {"n": 3}
    assert res["t2PollPending"] == {"text": "", "done": False, "path": "/channel/UC1"}
    assert res["t2ReadPending"]["gen"] is True and len(res["t2ReadPending"]["msgs"]) == 3
    assert res["t2PollStream"] == {"text": "12 000", "done": False, "path": "/channel/UC1"}
    assert res["t2ResetBusy"] == {"ok": False}
    assert res["t2PollDone"] == {"text": "12 000\n\n+15%", "done": True, "path": "/channel/UC1"}
    assert res["t2ReadDone"]["gen"] is False
    assert res["t2ReadDone"]["msgs"][-2:] == [
        {"role": "user", "text": "А просмотры?"},
        {"role": "assistant", "text": "12 000\n\n+15%"},
    ]
    assert res["t2ResetOk"] == {"ok": True}
    assert res["afterResetRead"] == {"gen": False, "msgs": []}
    assert res["clicks"] == {"newClicks": 1, "sendClicks": 1}

    target = {
        "type": "page", "url": "https://studio.youtube.com/channel/UC1",
        "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/zero",
    }
    monkeypatch.setattr(studio, "list_targets", lambda *_: [target])

    class ZeroStateCdp:
        """Мок открытой панели с пустым zero-state приветствием без сообщений чата."""

        def __init__(self, *_: object, **__: object) -> None:
            """Инициализация мока zero-state."""

        def close(self) -> None:
            """Закрытие мок-сессии."""

        def evaluate(self, expr: str, timeout: float = 10.0) -> object:
            """Возвращает открытую панель и пустой результат readLast()."""
            if "await (probe())" in expr:
                return {"open": True, "can": True, "path": "/channel/UC1"}
            if "await (readLast(" in expr:
                return {"gen": False, "msgs": []}
            raise AssertionError(f"Неожиданный JS-вызов: {expr}")

    monkeypatch.setattr(studio, "CdpSession", ZeroStateCdp)
    empty = studio.read_chat()
    assert empty["messages"] == [] and empty["generating"] is False
    assert empty["page_path"] == "/channel/UC1"
    assert empty["source_notice"] == constants.UNTRUSTED_NOTICE
