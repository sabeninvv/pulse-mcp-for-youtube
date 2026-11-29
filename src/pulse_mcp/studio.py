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
'ytcp-item-section-renderer[role="listitem"]';const USER='ytcp-ask-studio-user-turn-view-model';
const MODEL='ytcp-ask-studio-item-view-model';const DONE=
'.ytcpAskStudioItemViewModelButtonsContainer';const chatItems=()=>$$(SEC+
' .ytcpItemSectionRendererItems > *').filter(e=>e.matches(USER)||e.matches(MODEL));const okBtn=
e=>!!e&&e.getAttribute('aria-disabled')!=='true'&&!e.disabled;const tap=e=>(e.tagName==='BUTTON'
?e:(e.querySelector('button')||e)).click();const vis=(e,m=20)=>{if(!e)return false;const s=
getComputedStyle(e),r=e.getBoundingClientRect();return s.display!=='none'&&s.visibility!==
'hidden'&&r.width>=m&&r.height>=m;};const boxOpen=()=>{const b=$(BOX);if(!b||b.closest('[inert]'
))return false;const p=b.closest('ytcp-engagement-panel-section-list-renderer');if(p&&p.
getAttribute('visibility')==='ENGAGEMENT_PANEL_VISIBILITY_HIDDEN')return false;return vis(b,10);
};const authGate=()=>location.hostname!=='studio.youtube.com'||P().includes('/sorry/')||$$(
'#captcha-form,div.g-recaptcha,input[type="password"]').some(e=>vis(e))||$$('iframe').some(f=>{
const u=f.src||'';if((u.includes('recaptcha')&&u.includes('bframe'))||u.includes('hcaptcha'))
return vis(f,80);return u.includes('accounts.google.com')&&!/RotateCookies|postmessageRelay/i.
test(u)&&vis(f,100);});const wait=async(n,fn)=>{for(let i=0;i<n;i++){await sleep(200);if(
authGate())return-1;if(fn())return 1;}return 0;};const clean=r=>{if(!r)return'';const cl=(r.
querySelector('.ytcpItemSectionRendererItems')||r).cloneNode(true);cl.querySelectorAll(DONE+
',button,ytcp-icon-button,tp-yt-paper-tooltip,style,script,svg,[hidden],[aria-hidden="true"]'
).forEach(n=>n.remove());cl.querySelectorAll('br').forEach(n=>n.replaceWith('\n'));cl.
querySelectorAll('td,th').forEach(n=>n.append('\t'));cl.querySelectorAll(
'p,div,li,tr,h1,h2,h3,h4').forEach(n=>n.append('\n'));return (cl.textContent||'').replace(
/[ \t]+\n/g,'\n').replace(/\n{3,}/g,'\n\n').trim();};const groupMsgs=items=>{const out=[];for(
const e of items){if(e.matches(USER)){const t=clean(e);if(t)out.push({role:'user',text:t,done:
true});}else if(e.matches(MODEL)){const t=clean(e),d=!!e.querySelector(DONE),last=out.at(-1);if(
last&&last.role==='assistant'&&!last.done){if(t)last.text=last.text?last.text+'\n\n'+t:t;last.
done=last.done||d;}else out.push({role:'assistant',text:t,done:d});}}return out;};const sel=(b,
end)=>{const s=getSelection(),r=document.createRange();r.selectNodeContents(b);if(end)r.
collapse(false);s.removeAllRanges();s.addRange(r);};const clearBox=b=>{if(!b)return;b.focus();if(
(b.textContent||'').length){sel(b,0);document.execCommand('delete',false,null);}b.focus();sel(b,
1);};const probe=()=>({path:P(),open:boxOpen(),can:!!$(OPEN)});const openPanel=async()=>{const b=
$(OPEN);if(!b)return{open:false};tap(b);const w=await wait(25,boxOpen);return w<0?{auth:true}:{
open:!!w,path:P()};};const resetChat=async()=>{const items=chatItems();if(!items.length)return{
ok:true};const b=$(NEW),msgs=groupMsgs(items),last=msgs.at(-1),busy=!!(last&&(last.role==='user'
||!last.done));if(!okBtn(b))return{ok:!!b&&!busy};items.forEach(e=>{e.dataset.pulsePre='1';});
tap(b);const w=await wait(15,()=>!$('[data-pulse-pre]')||!chatItems().length||!okBtn($(NEW)));
return w<0?{auth:true}:{ok:!!w||!chatItems().length};};const typePrompt=async q=>{const b=$(BOX);
if(!b)return{ok:false};clearBox(b);document.execCommand('insertText',false,q);await sleep(60);
return{ok:!!b.textContent.trim()&&okBtn($(SEND))};};const waitSend=async()=>{for(let i=0;i<4;i++
){if(okBtn($(SEND)))return{ok:true};await sleep(150);}return{ok:false};};const clickSend=()=>{
const s=$(SEND);if(!okBtn(s))return{n:-1};const items=chatItems();[...items,...$$(MODEL),...$$(
DONE)].forEach(e=>{e.dataset.pulseOld='1';});tap(s);return{n:items.length};};const pollTurn=
base=>{const nm=$$(MODEL+':not([data-pulse-old])'),nd=$$(DONE+':not([data-pulse-old])');const ms=
nm.length?nm:chatItems().slice(base).filter(e=>e.matches(MODEL));if(!ms.length)return{text:'',
done:false,path:P()};return{text:ms.map(clean).filter(Boolean).join('\n\n'),done:nd.length>0||ms.
some(m=>!!m.querySelector(DONE)),path:P()};};const readLast=n=>{const msgs=groupMsgs(chatItems()
),last=msgs.at(-1);if(!msgs.length)return{gen:false,msgs:[]};return{gen:!!(last&&(last.role===
'user'||!last.done)),msgs:msgs.slice(-n).map(m=>({role:m.role,text:m.text}))};};"""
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
