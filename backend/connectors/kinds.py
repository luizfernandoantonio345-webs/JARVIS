"""
Tipos de conexao. Cada um declara campos (os secretos vao para o cofre),
um teste e acoes. Acao "write" (envia algo para fora ou tem efeito
desconhecido) so roda depois de preview + confirmacao explicita na tela.

HTTP sempre via features.http (timeout 5 s, retry curto, cache, falha
silenciosa). IMAP/SMTP com timeout de socket proprio, fora do event loop.
"""
from __future__ import annotations

import asyncio
import email
import email.utils
import imaplib
import json
import os
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.header import decode_header, make_header
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from features.http import SourceUnavailable, request

from . import mcp

Cfg = dict[str, Any]
Sec = dict[str, str]
Run = Callable[[Cfg, Sec, dict[str, Any]], Awaitable[Any]]
MAIL_TIMEOUT_S = 10.0


class ConnectorError(Exception):
    """Erro para mostrar ao usuario (ja sem segredos)."""


@dataclass
class Field:
    name: str
    label: str
    secret: bool = False
    required: bool = True
    placeholder: str = ""
    default: str = ""


@dataclass
class Action:
    name: str
    label: str
    run: Run
    params: dict[str, str] = field(default_factory=dict)   # nome -> rotulo
    write: bool = False
    preview: Callable[[Cfg, dict[str, Any]], str] | None = None


@dataclass
class Kind:
    id: str
    label: str
    descricao: str
    fields: list[Field]
    test: Callable[[Cfg, Sec], Awaitable[str]]
    actions: dict[str, Action]

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "descricao": self.descricao,
                "fields": [f.__dict__ for f in self.fields],
                "actions": [{"name": a.name, "label": a.label, "params": a.params, "write": a.write}
                            for a in self.actions.values()]}


def _url(v: str) -> str:
    v = (v or "").strip().rstrip("/")
    if not re.match(r"^https?://[^\s/]+", v):
        raise ConnectorError("URL inválida (use http:// ou https://)")
    return v


def _need(args: dict, name: str, maxlen: int = 4000) -> str:
    v = str(args.get(name) or "").strip()
    if not v:
        raise ConnectorError(f"Faltou: {name}")
    if len(v) > maxlen:
        raise ConnectorError(f"{name} grande demais (máx. {maxlen})")
    return v


async def _call(method: str, url: str, **kw: Any) -> Any:
    try:
        return await request(method, url, **kw)
    except SourceUnavailable as exc:
        msg = str(exc)
        if "HTTP 401" in msg or "HTTP 403" in msg:
            raise ConnectorError("credencial recusada pelo serviço") from exc
        if "HTTP 404" in msg:
            raise ConnectorError("não encontrado no serviço (confira URL/instância)") from exc
        raise ConnectorError(f"serviço indisponível ({httpx.URL(url).host})") from exc


# ── WhatsApp (Evolution API) ─────────────────────────────────────────────────

def _wa_number(v: str) -> str:
    n = re.sub(r"\D", "", v or "")
    if not 10 <= len(n) <= 15:
        raise ConnectorError("número inválido: use DDI+DDD+número, ex.: 5511999998888")
    return n


async def _wa_test(cfg: Cfg, sec: Sec) -> str:
    d = await _call("GET", f"{_url(cfg['url'])}/instance/connectionState/{cfg['instance']}",
                    headers={"apikey": sec.get("apikey", "")})
    state = (d.get("instance") or d).get("state", "?") if isinstance(d, dict) else "?"
    if state != "open":
        raise ConnectorError(f"instância não conectada ao WhatsApp (estado: {state})")
    return "instância conectada"


async def _wa_send(cfg: Cfg, sec: Sec, args: dict) -> Any:
    body = {"number": _wa_number(_need(args, "numero")), "text": _need(args, "texto")}
    await _call("POST", f"{_url(cfg['url'])}/message/sendText/{cfg['instance']}",
                headers={"apikey": sec.get("apikey", "")}, json_body=body, timeout=10)
    return {"enviado": True}


def _wa_preview(cfg: Cfg, args: dict) -> str:
    return f"Enviar WhatsApp (instância {cfg.get('instance')}) para +{_wa_number(_need(args, 'numero'))}:\n" \
           f"«{_need(args, 'texto')}»"


# ── E-mail (IMAP/SMTP) ───────────────────────────────────────────────────────

def _hdr(v: Any) -> str:
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:
        return str(v or "")


def _imap(cfg: Cfg, sec: Sec) -> imaplib.IMAP4:
    port = int(cfg.get("imap_port") or 993)
    try:
        box: imaplib.IMAP4
        if port == 993:
            box = imaplib.IMAP4_SSL(cfg["imap_host"], port, ssl_context=ssl.create_default_context(),
                                    timeout=MAIL_TIMEOUT_S)
        else:
            box = imaplib.IMAP4(cfg["imap_host"], port, timeout=MAIL_TIMEOUT_S)
            box.starttls(ssl.create_default_context())
        box.login(cfg["user"], sec.get("password", ""))
        return box
    except imaplib.IMAP4.error as exc:
        raise ConnectorError("login IMAP recusado (para Gmail use uma senha de app)") from exc
    except OSError as exc:
        raise ConnectorError(f"servidor IMAP inacessível ({cfg.get('imap_host')})") from exc


def _unread_sync(cfg: Cfg, sec: Sec, limit: int) -> list[dict]:
    box = _imap(cfg, sec)
    try:
        box.select("INBOX", readonly=True)        # so le: nada e marcado como lido
        _typ, data = box.search(None, "UNSEEN")
        ids = (data[0] or b"").split()[-limit:]
        out = []
        for i in reversed(ids):
            _t, msg = box.fetch(i.decode(), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            raw = msg[0][1] if msg and isinstance(msg[0], tuple) else b""
            h = email.message_from_bytes(raw)
            out.append({"de": _hdr(h.get("From")), "assunto": _hdr(h.get("Subject")) or "(sem assunto)",
                        "data": h.get("Date", "")})
        return out
    finally:
        try:
            box.logout()
        except Exception:
            pass


async def _thread(fn: Callable[..., Any], *a: Any) -> Any:
    try:
        return await asyncio.wait_for(asyncio.to_thread(fn, *a), MAIL_TIMEOUT_S + 5)
    except asyncio.TimeoutError as exc:
        raise ConnectorError("o servidor de e-mail demorou demais") from exc


async def _mail_test(cfg: Cfg, sec: Sec) -> str:
    n = len(await _thread(_unread_sync, cfg, sec, 1))
    return "IMAP ok" + (", há não lidos" if n else "")


async def _mail_unread(cfg: Cfg, sec: Sec, args: dict) -> Any:
    return await _thread(_unread_sync, cfg, sec, max(1, min(30, int(args.get("limite") or 10))))


_EMAIL = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")


def _mail_msg(cfg: Cfg, args: dict) -> EmailMessage:
    to = _need(args, "para", 200)
    subject = _need(args, "assunto", 200)
    if not _EMAIL.match(to):
        raise ConnectorError("destinatário inválido")
    if "\n" in subject or "\r" in subject:
        raise ConnectorError("assunto não pode ter quebra de linha")
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = cfg["user"], to, subject
    m["Date"] = email.utils.formatdate(localtime=True)
    m.set_content(_need(args, "texto", 20000))
    return m


def _send_sync(cfg: Cfg, sec: Sec, m: EmailMessage) -> None:
    port = int(cfg.get("smtp_port") or 465)
    ctx = ssl.create_default_context()
    try:
        s: smtplib.SMTP
        if port == 465:
            s = smtplib.SMTP_SSL(cfg["smtp_host"], port, context=ctx, timeout=MAIL_TIMEOUT_S)
        else:
            s = smtplib.SMTP(cfg["smtp_host"], port, timeout=MAIL_TIMEOUT_S)
            s.starttls(context=ctx)
        with s:
            s.login(cfg["user"], sec.get("password", ""))
            s.send_message(m)
    except smtplib.SMTPAuthenticationError as exc:
        raise ConnectorError("login SMTP recusado") from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise ConnectorError(f"falha no envio SMTP ({type(exc).__name__})") from exc


async def _mail_send(cfg: Cfg, sec: Sec, args: dict) -> Any:
    await _thread(_send_sync, cfg, sec, _mail_msg(cfg, args))
    return {"enviado": True}


def _mail_preview(cfg: Cfg, args: dict) -> str:
    m = _mail_msg(cfg, args)
    return f"Enviar e-mail de {m['From']} para {m['To']}\nAssunto: {m['Subject']}\n\n{args.get('texto')}"


# ── GitHub ───────────────────────────────────────────────────────────────────
_GH = "https://api.github.com"


def _gh_h(sec: Sec) -> dict:
    return {"Authorization": f"Bearer {sec.get('token', '')}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


async def _gh_test(cfg: Cfg, sec: Sec) -> str:
    d = await _call("GET", f"{_GH}/user", headers=_gh_h(sec))
    return f"conectado como {d.get('login')}"


async def _gh_notifications(cfg: Cfg, sec: Sec, args: dict) -> Any:
    d = await _call("GET", f"{_GH}/notifications", params={"per_page": 20}, headers=_gh_h(sec), ttl=60)
    return [{"titulo": n["subject"]["title"], "tipo": n["subject"]["type"], "repo": n["repository"]["full_name"],
             "motivo": n.get("reason"), "quando": n.get("updated_at")} for n in d]


async def _gh_search(sec: Sec, q: str) -> list[dict]:
    d = await _call("GET", f"{_GH}/search/issues", params={"q": q, "per_page": 20, "sort": "updated"},
                    headers=_gh_h(sec), ttl=60)
    return [{"titulo": i["title"], "url": i["html_url"], "repo": i["repository_url"].split("/repos/")[-1],
             "quando": i.get("updated_at")} for i in d.get("items", [])]


async def _gh_prs(cfg: Cfg, sec: Sec, args: dict) -> Any:
    return await _gh_search(sec, "is:open is:pr author:@me archived:false")


async def _gh_reviews(cfg: Cfg, sec: Sec, args: dict) -> Any:
    return await _gh_search(sec, "is:open is:pr review-requested:@me archived:false")


async def _gh_issues(cfg: Cfg, sec: Sec, args: dict) -> Any:
    return await _gh_search(sec, "is:open is:issue assignee:@me archived:false")


# ── Notion ───────────────────────────────────────────────────────────────────
_NOTION = "https://api.notion.com/v1"


def _no_h(sec: Sec) -> dict:
    return {"Authorization": f"Bearer {sec.get('token', '')}", "Notion-Version": "2022-06-28"}


async def _no_test(cfg: Cfg, sec: Sec) -> str:
    d = await _call("GET", f"{_NOTION}/users/me", headers=_no_h(sec))
    return f"integração {d.get('name') or 'ok'}"


def _no_title(obj: dict) -> str:
    for p in (obj.get("properties") or {}).values():
        if isinstance(p, dict) and p.get("type") == "title":
            return "".join(t.get("plain_text", "") for t in p.get("title", [])) or "(sem título)"
    t = obj.get("title")
    if isinstance(t, list):
        return "".join(x.get("plain_text", "") for x in t) or "(sem título)"
    return "(sem título)"


async def _no_search(cfg: Cfg, sec: Sec, args: dict) -> Any:
    q = str(args.get("busca") or "").strip()[:200]
    d = await _call("POST", f"{_NOTION}/search", headers=_no_h(sec), json_body={"query": q, "page_size": 15}, ttl=30)
    return [{"titulo": _no_title(r), "tipo": r.get("object"), "url": r.get("url"),
             "editado": r.get("last_edited_time")} for r in d.get("results", [])]


# ── Pasta do PC ──────────────────────────────────────────────────────────────
_SYSTEM_DIRS = {"/", "/etc", "/bin", "/sbin", "/usr", "/lib", "/lib64", "/sys", "/proc", "/dev", "/boot",
                "/var", "/root", "/run", "/snap"}
MAX_READ = 200_000
MAX_WALK = 5000


def _root(cfg: Cfg) -> Path:
    p = Path(os.path.expanduser(str(cfg.get("path") or ""))).resolve()
    s = str(p)
    win = s.lower().replace("/", "\\")
    if (s in _SYSTEM_DIRS or p == Path(p.anchor) or p == Path.home()
            or win.startswith(("c:\\windows", "c:\\program files"))):
        raise ConnectorError("escolha uma pasta específica (raiz, home ou pasta do sistema não)")
    if not p.is_dir():
        raise ConnectorError("a pasta não existe")
    return p


def _inside(root: Path, rel: str) -> Path:
    target = (root / (rel or ".")).resolve()     # resolve segue links: o destino real tem que estar dentro
    if target != root and root not in target.parents:
        raise ConnectorError("caminho fora da pasta conectada")
    return target


async def _fs_test(cfg: Cfg, sec: Sec) -> str:
    root = _root(cfg)
    return f"{sum(1 for _ in root.iterdir())} itens em {root.name}"


def _entry(root: Path, p: Path) -> dict:
    st = p.stat()
    return {"nome": p.name, "caminho": p.relative_to(root).as_posix(), "pasta": p.is_dir(),
            "tamanho": st.st_size if p.is_file() else None, "modificado": st.st_mtime}


async def _fs_list(cfg: Cfg, sec: Sec, args: dict) -> Any:
    root = _root(cfg)
    d = _inside(root, str(args.get("subpasta") or ""))
    if not d.is_dir():
        raise ConnectorError("não é uma pasta")
    items = sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:500]
    return [_entry(root, p) for p in items if not p.name.startswith(".")]


async def _fs_search(cfg: Cfg, sec: Sec, args: dict) -> Any:
    root = _root(cfg)
    q = _need(args, "nome", 100).lower()

    def walk() -> list[dict]:
        out, seen = [], 0
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if not x.startswith(".")]
            for f in files:
                seen += 1
                if q in f.lower():
                    out.append(_entry(root, Path(dirpath) / f))
                if len(out) >= 50 or seen >= MAX_WALK:
                    return out
        return out
    return await asyncio.to_thread(walk)


async def _fs_read(cfg: Cfg, sec: Sec, args: dict) -> Any:
    root = _root(cfg)
    p = _inside(root, _need(args, "arquivo", 500))
    if not p.is_file():
        raise ConnectorError("arquivo não encontrado")
    if p.stat().st_size > MAX_READ:
        raise ConnectorError(f"arquivo grande demais (máx. {MAX_READ // 1000} KB)")
    raw = p.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ConnectorError("arquivo binário")
    return {"arquivo": p.relative_to(root).as_posix(), "texto": raw.decode("utf-8", errors="replace")[:20000]}


# ── Context7 (documentacao de bibliotecas) ───────────────────────────────────
_C7 = "https://context7.com/api/v1"


def _c7_h(sec: Sec) -> dict:
    return {"Authorization": f"Bearer {sec['api_key']}"} if sec.get("api_key") else {}


async def _c7_find(sec: Sec, lib: str) -> dict:
    d = await _call("GET", f"{_C7}/search", params={"query": lib}, headers=_c7_h(sec), ttl=3600)
    res = d.get("results") or []
    if not res:
        raise ConnectorError(f"nenhuma biblioteca encontrada para '{lib}'")
    return res[0]


async def _c7_test(cfg: Cfg, sec: Sec) -> str:
    r = await _c7_find(sec, "react")
    return f"ok ({r.get('title') or r.get('id')})"


async def _c7_docs(cfg: Cfg, sec: Sec, args: dict) -> Any:
    lib = await _c7_find(sec, _need(args, "biblioteca", 100))
    params = {"type": "txt", "tokens": 4000}
    if args.get("assunto"):
        params["topic"] = str(args["assunto"])[:100]
    text = await _call("GET", f"{_C7}/{str(lib['id']).lstrip('/')}", params=params, headers=_c7_h(sec),
                       parse="text", ttl=3600, timeout=10)
    return {"biblioteca": lib.get("title") or lib["id"], "id": lib["id"], "texto": text[:12000]}


# ── MCP personalizado (HTTP) ─────────────────────────────────────────────────

async def _mcp_test(cfg: Cfg, sec: Sec) -> str:
    tools = await mcp.list_tools(_url(cfg["url"]), sec.get("token"))
    return f"{len(tools)} ferramentas"


async def _mcp_tools(cfg: Cfg, sec: Sec, args: dict) -> Any:
    return await mcp.list_tools(_url(cfg["url"]), sec.get("token"))


def _mcp_args(args: dict) -> tuple[str, dict]:
    name = _need(args, "ferramenta", 120)
    raw = args.get("argumentos") or "{}"
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError as exc:
        raise ConnectorError("argumentos precisam ser JSON") from exc
    if not isinstance(data, dict):
        raise ConnectorError("argumentos precisam ser um objeto JSON")
    return name, data


async def _mcp_call(cfg: Cfg, sec: Sec, args: dict) -> Any:
    name, data = _mcp_args(args)
    return await mcp.call_tool(_url(cfg["url"]), sec.get("token"), name, data)


def _mcp_preview(cfg: Cfg, args: dict) -> str:
    name, data = _mcp_args(args)
    dump = json.dumps(data, ensure_ascii=False, indent=1)
    return f"Chamar a ferramenta MCP '{name}' em {_url(cfg['url'])} com:\n{dump}"


async def _wrap_mcp(fn: Callable[..., Awaitable[Any]], *a: Any) -> Any:
    try:
        return await fn(*a)
    except mcp.MCPError as exc:
        raise ConnectorError(str(exc)) from exc


def _m(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    async def inner(*a: Any) -> Any:
        return await _wrap_mcp(fn, *a)
    return inner


KINDS: dict[str, Kind] = {k.id: k for k in [
    Kind("whatsapp", "WhatsApp (Evolution API)", "Envia mensagens pela sua instância da Evolution API.",
         [Field("url", "URL da Evolution API", placeholder="http://localhost:8080"),
          Field("instance", "Instância", placeholder="minha-instancia"),
          Field("apikey", "API key", secret=True)],
         _wa_test,
         {"send_text": Action("send_text", "Enviar mensagem", _wa_send, {"numero": "Número", "texto": "Mensagem"},
                              write=True, preview=_wa_preview)}),
    Kind("email", "E-mail (IMAP/SMTP)", "Lê os não lidos (sem marcar como lido) e envia e-mails.",
         [Field("imap_host", "Servidor IMAP", placeholder="imap.gmail.com"),
          Field("imap_port", "Porta IMAP", default="993"),
          Field("smtp_host", "Servidor SMTP", placeholder="smtp.gmail.com"),
          Field("smtp_port", "Porta SMTP", default="465"),
          Field("user", "Usuário (e-mail)"),
          Field("password", "Senha (de app)", secret=True)],
         _mail_test,
         {"unread": Action("unread", "Não lidos", _mail_unread, {"limite": "Quantos (máx. 30)"}),
          "send": Action("send", "Enviar e-mail", _mail_send, {"para": "Para", "assunto": "Assunto", "texto": "Texto"},
                         write=True, preview=_mail_preview)}),
    Kind("github", "GitHub", "Suas notificações, PRs e issues (token pessoal, só leitura basta).",
         [Field("token", "Token pessoal", secret=True)], _gh_test,
         {"notifications": Action("notifications", "Notificações", _gh_notifications),
          "prs": Action("prs", "Meus PRs abertos", _gh_prs),
          "reviews": Action("reviews", "Revisões pedidas a mim", _gh_reviews),
          "issues": Action("issues", "Issues atribuídas a mim", _gh_issues)}),
    Kind("notion", "Notion", "Busca nas páginas compartilhadas com a sua integração.",
         [Field("token", "Token da integração", secret=True)], _no_test,
         {"search": Action("search", "Buscar", _no_search, {"busca": "Texto"})}),
    Kind("folder", "Pasta do PC", "Lista, busca e lê arquivos de texto de uma pasta (só leitura).",
         [Field("path", "Caminho da pasta", placeholder="~/Documentos/projetos")], _fs_test,
         {"list": Action("list", "Listar", _fs_list, {"subpasta": "Subpasta"}),
          "search": Action("search", "Buscar por nome", _fs_search, {"nome": "Nome contém"}),
          "read": Action("read", "Ler arquivo", _fs_read, {"arquivo": "Caminho relativo"})}),
    Kind("context7", "Context7", "Documentação atualizada de bibliotecas (chave opcional).",
         [Field("api_key", "API key (opcional)", secret=True, required=False)], _c7_test,
         {"docs": Action("docs", "Documentação", _c7_docs, {"biblioteca": "Biblioteca", "assunto": "Assunto"})}),
    Kind("mcp", "Servidor MCP (HTTP)", "Qualquer servidor MCP por HTTP: lista e chama as ferramentas dele.",
         [Field("url", "URL do endpoint MCP", placeholder="http://localhost:3001/mcp"),
          Field("token", "Token Bearer (opcional)", secret=True, required=False)],
         _m(_mcp_test),
         {"tools": Action("tools", "Ferramentas", _m(_mcp_tools)),
          "call": Action("call", "Chamar ferramenta", _m(_mcp_call),
                         {"ferramenta": "Ferramenta", "argumentos": "Argumentos (JSON)"},
                         write=True, preview=_mcp_preview)}),
]}
