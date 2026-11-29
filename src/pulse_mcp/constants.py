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
