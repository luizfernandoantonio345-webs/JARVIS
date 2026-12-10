"""
Conexoes salvas, execucao de acoes e o fluxo preview -> confirmacao.

- Configuracao comum em JSON; segredos no cofre (Fernet). A API so ve
  "configurado"/"faltando" para cada segredo.
- Acao de leitura roda direto. Acao "write" (enviar WhatsApp/e-mail, chamar
  ferramenta MCP) primeiro gera um preview com token de uso unico (10 min);
  so o token + confirmacao executa, com os argumentos do preview.
- Mensagens de erro passam por _scrub: nenhum segredo sai em texto.
- Log de toda acao "write" (sem o conteudo da mensagem nem segredos).
"""
from __future__ import annotations

import json
import secrets as _secrets
import threading
import time
from typing import Any

from features import actionlog, storage as db

from . import vault
from .kinds import KINDS, ConnectorError, Kind

db.schema("""
CREATE TABLE IF NOT EXISTS v6_connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    config TEXT NOT NULL DEFAULT '{}',
    secret TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL,
    last_test REAL,
    last_ok INTEGER,
    last_msg TEXT
);
""")

PREVIEW_TTL_S = 600
_pending: dict[str, dict[str, Any]] = {}
_plock = threading.Lock()


def _kind(kind: str) -> Kind:
    k = KINDS.get(kind)
    if k is None:
        raise ConnectorError(f"tipo de conexão desconhecido: {kind}")
    return k


def _scrub(msg: str, sec: dict[str, str]) -> str:
    for v in sec.values():
        if v and len(v) >= 4:
            msg = msg.replace(v, "•••")
    return msg[:300]


def _row(cid: int) -> dict:
    r = db.one("SELECT * FROM v6_connections WHERE id = ?", (cid,))
    if r is None:
        raise KeyError(cid)
    return r


def view(r: dict) -> dict:
    k = KINDS.get(r["kind"])
    try:
        have = set(vault.open_(r["secret"]))
        legivel = True
    except vault.VaultError:
        have, legivel = set(), False
    return {
        "id": r["id"], "kind": r["kind"], "tipo": k.label if k else r["kind"], "name": r["name"],
        "config": json.loads(r["config"]),
        "segredos": {f.name: ("configurado" if f.name in have else "faltando")
                     for f in (k.fields if k else []) if f.secret},
        "cofre_ok": legivel,
        "last_test": r["last_test"], "last_ok": None if r["last_ok"] is None else bool(r["last_ok"]),
        "last_msg": r["last_msg"],
        "actions": k.public()["actions"] if k else [],
    }


def list_all() -> list[dict]:
    return [view(r) for r in db.rows("SELECT * FROM v6_connections ORDER BY name")]


def get(cid: int) -> dict:
    return view(_row(cid))


def find(name_or_kind: str) -> dict | None:
    """Por nome; se nao achar, a primeira do tipo (para voz/ferramenta)."""
    r = db.one("SELECT * FROM v6_connections WHERE name = ?", (name_or_kind,))
    r = r or db.one("SELECT * FROM v6_connections WHERE kind = ? ORDER BY id LIMIT 1", (name_or_kind,))
    return r


def _split(k: Kind, values: dict[str, Any], old_cfg: dict, old_sec: dict) -> tuple[dict, dict]:
    cfg, sec = dict(old_cfg), dict(old_sec)
    names = {f.name for f in k.fields}
    extra = set(values) - names
    if extra:
        raise ConnectorError(f"campos desconhecidos: {', '.join(sorted(extra))}")
    for f in k.fields:
        if f.name not in values:
            continue
        v = str(values[f.name] if values[f.name] is not None else "").strip()
        if len(v) > 2000:
            raise ConnectorError(f"{f.label}: valor grande demais")
        if f.secret:
            if v:                 # vazio na edicao = manter o segredo atual
                sec[f.name] = v
        else:
            cfg[f.name] = v
    for f in k.fields:
        if not f.secret and not cfg.get(f.name) and f.default:
            cfg[f.name] = f.default
        have = sec.get(f.name) if f.secret else cfg.get(f.name)
        if f.required and not have:
            raise ConnectorError(f"Faltou: {f.label}")
    return cfg, sec


def create(kind: str, name: str, values: dict[str, Any]) -> dict:
    k = _kind(kind)
    name = (name or "").strip()[:60] or k.label
    if db.one("SELECT id FROM v6_connections WHERE name = ?", (name,)):
        raise ConnectorError("já existe uma conexão com esse nome")
    cfg, sec = _split(k, values, {}, {})
    now = time.time()
    cid = db.execute("INSERT INTO v6_connections(kind, name, config, secret, created, updated) VALUES(?,?,?,?,?,?)",
                     (kind, name, json.dumps(cfg), vault.seal(sec), now, now))
    actionlog.record("connections", "create", {"id": cid, "kind": kind, "name": name}, dry_run=False)
    return get(cid)


def update(cid: int, values: dict[str, Any], name: str | None = None) -> dict:
    r = _row(cid)
    k = _kind(r["kind"])
    cfg, sec = _split(k, values, json.loads(r["config"]), vault.open_(r["secret"]))
    new_name = (name or r["name"]).strip()[:60] or r["name"]
    if db.one("SELECT id FROM v6_connections WHERE name = ? AND id != ?", (new_name, cid)):
        raise ConnectorError("já existe uma conexão com esse nome")
    db.execute("UPDATE v6_connections SET name=?, config=?, secret=?, updated=?, last_test=NULL, last_ok=NULL,"
               " last_msg=NULL WHERE id=?", (new_name, json.dumps(cfg), vault.seal(sec), time.time(), cid))
    actionlog.record("connections", "update", {"id": cid, "kind": r["kind"], "name": new_name,
                                               "campos": sorted(values)}, dry_run=False)
    return get(cid)


def delete(cid: int) -> None:
    r = _row(cid)
    db.execute("DELETE FROM v6_connections WHERE id = ?", (cid,))
    actionlog.record("connections", "delete", {"id": cid, "kind": r["kind"], "name": r["name"]}, dry_run=False)


def _open(r: dict) -> tuple[Kind, dict, dict]:
    try:
        return _kind(r["kind"]), json.loads(r["config"]), vault.open_(r["secret"])
    except vault.VaultError as exc:
        raise ConnectorError(str(exc)) from exc


async def test(cid: int) -> dict:
    r = _row(cid)
    sec: dict[str, str] = {}
    try:
        k, cfg, sec = _open(r)
        msg, ok = await k.test(cfg, sec), True
    except ConnectorError as exc:
        msg, ok = _scrub(str(exc), sec), False
    except Exception as exc:  # erro inesperado: nunca derruba a tela, nunca vaza o segredo
        msg, ok = _scrub(f"falha inesperada ({type(exc).__name__})", sec), False
    db.execute("UPDATE v6_connections SET last_test=?, last_ok=?, last_msg=? WHERE id=?",
               (time.time(), int(ok), msg, cid))
    return {"ok": ok, "mensagem": msg}


async def run(cid: int, action: str, args: dict[str, Any]) -> Any:
    """Acao de leitura. Acao write passa por preview()/confirm()."""
    r = _row(cid)
    k, cfg, sec = _open(r)
    a = k.actions.get(action)
    if a is None:
        raise ConnectorError(f"ação desconhecida: {action}")
    if a.write:
        raise ConnectorError("essa ação envia algo: gere o preview e confirme")
    try:
        return await a.run(cfg, sec, args)
    except ConnectorError as exc:
        raise ConnectorError(_scrub(str(exc), sec)) from None
    except Exception as exc:
        raise ConnectorError(_scrub(f"falha inesperada ({type(exc).__name__})", sec)) from None


def _sweep(now: float) -> None:
    for t in [t for t, p in _pending.items() if now - p["ts"] > PREVIEW_TTL_S]:
        _pending.pop(t, None)


def preview(cid: int, action: str, args: dict[str, Any], origem: str = "tela") -> dict:
    r = _row(cid)
    k, cfg, _sec = _open(r)
    a = k.actions.get(action)
    if a is None or not a.write or a.preview is None:
        raise ConnectorError("essa ação não precisa de confirmação")
    texto = a.preview(cfg, args)            # valida os argumentos (levanta ConnectorError)
    token = _secrets.token_urlsafe(18)
    now = time.time()
    p = {"token": token, "id": cid, "name": r["name"], "kind": r["kind"], "action": action, "label": a.label,
         "args": dict(args), "preview": texto, "ts": now, "origem": origem}
    with _plock:
        _sweep(now)
        _pending[token] = p
    actionlog.record("connections", action, {"name": r["name"], "kind": r["kind"], "origem": origem,
                                             "alvo": _alvo(r["kind"], args)}, dry_run=True)
    return {k_: p[k_] for k_ in ("token", "id", "name", "kind", "action", "label", "preview", "ts", "origem")}


def pending() -> list[dict]:
    with _plock:
        _sweep(time.time())
        return [{k: p[k] for k in ("token", "id", "name", "kind", "action", "label", "preview", "ts", "origem")}
                for p in sorted(_pending.values(), key=lambda x: -x["ts"])]


def discard(token: str) -> bool:
    with _plock:
        return _pending.pop(token, None) is not None


def _alvo(kind: str, args: dict) -> str:
    """O que vai para o log: destino mascarado, nunca o conteudo."""
    if kind == "whatsapp":
        n = "".join(c for c in str(args.get("numero", "")) if c.isdigit())
        return f"+{n[:4]}…{n[-2:]}" if len(n) > 6 else "?"
    if kind == "email":
        to = str(args.get("para", ""))
        user, _, dom = to.partition("@")
        return f"{user[:2]}…@{dom}" if dom else "?"
    if kind == "mcp":
        return str(args.get("ferramenta", ""))[:60]
    return ""


async def confirm(token: str) -> Any:
    with _plock:
        p = _pending.pop(token, None)       # uso unico, mesmo se falhar
    if p is None or time.time() - p["ts"] > PREVIEW_TTL_S:
        raise ConnectorError("preview expirado ou já usado: gere de novo")
    r = _row(p["id"])
    k, cfg, sec = _open(r)
    a = k.actions[p["action"]]
    detail = {"name": r["name"], "kind": r["kind"], "origem": p["origem"], "alvo": _alvo(r["kind"], p["args"])}
    try:
        out = await a.run(cfg, sec, p["args"])
    except ConnectorError as exc:
        actionlog.record("connections", p["action"], {**detail, "erro": _scrub(str(exc), sec)}, dry_run=False, ok=False)
        raise ConnectorError(_scrub(str(exc), sec)) from None
    except Exception as exc:
        msg = _scrub(f"falha inesperada ({type(exc).__name__})", sec)
        actionlog.record("connections", p["action"], {**detail, "erro": msg}, dry_run=False, ok=False)
        raise ConnectorError(msg) from None
    actionlog.record("connections", p["action"], detail, dry_run=False)
    return out


def reset_for_tests() -> None:
    with _plock:
        _pending.clear()
