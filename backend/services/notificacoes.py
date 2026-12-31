"""Notificacoes no iPhone (Web Push), mesmo com o app da Sexta-Feira fechado.

Como funciona:
  - o iPhone (Sexta-Feira na Tela de Inicio, iOS 16.4+) pede permissao e se
    inscreve com a chave publica VAPID deste PC;
  - o PC assina cada aviso com a chave privada e entrega ao servico de push da
    Apple, que acorda o iPhone. O conteudo vai cifrado de ponta a ponta (so o
    aparelho inscrito le).

Chaves e aparelhos ficam em backend/data/push/ (fora do git, chmod 600).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger("jarvis.push")

MAX_APARELHOS = 10
_trava = threading.Lock()


def _pasta() -> Path:
    p = Path(os.getenv("JARVIS_PUSH_DIR") or Path(__file__).resolve().parent.parent / "data" / "push")
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def _privado(caminho: Path, texto: str) -> None:
    caminho.write_text(texto)
    os.chmod(caminho, 0o600)


# ── Chaves VAPID ──────────────────────────────────────────────────────────────

def _vapid():
    from py_vapid import Vapid
    pem = _pasta() / "vapid_privada.pem"
    if not pem.exists():
        v = Vapid()
        v.generate_keys()
        v.save_key(str(pem))
        os.chmod(pem, 0o600)
        log.info("[PUSH] chaves VAPID novas criadas")
    return Vapid.from_file(str(pem))


def chave_publica() -> str:
    """applicationServerKey do navegador: ponto EC sem compressao, base64url."""
    from cryptography.hazmat.primitives import serialization
    pub = _vapid().public_key.public_bytes(serialization.Encoding.X962,
                                           serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(pub).decode().rstrip("=")


def _contato() -> str:
    """'sub' do VAPID: a Apple exige mailto: ou https. Usa o endereco do
    propria Sexta-Feira no Tailscale (nenhum dado pessoal sai daqui)."""
    for o in (os.getenv("JARVIS_CORS_ORIGINS") or "").split(","):
        o = o.strip()
        if o.startswith("https://"):
            return o
    return "mailto:jarvis@example.com"


# ── Aparelhos ─────────────────────────────────────────────────────────────────

def _arquivo() -> Path:
    return _pasta() / "aparelhos.json"


def aparelhos() -> list[dict]:
    try:
        return json.loads(_arquivo().read_text())
    except Exception:
        return []


def _salvar(lista: list[dict]) -> None:
    _privado(_arquivo(), json.dumps(lista, ensure_ascii=False, indent=1))


def valida(sub: dict) -> bool:
    try:
        return (isinstance(sub, dict) and str(sub["endpoint"]).startswith("https://")
                and bool(sub["keys"]["p256dh"]) and bool(sub["keys"]["auth"]) and len(json.dumps(sub)) < 4000)
    except Exception:
        return False


def inscrever(sub: dict, nome: str = "") -> bool:
    if not valida(sub):
        return False
    with _trava:
        lista = [a for a in aparelhos() if a["sub"]["endpoint"] != sub["endpoint"]]
        lista.append({"sub": {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"],
                                                                     "auth": sub["keys"]["auth"]}},
                      "nome": (nome or "aparelho")[:60], "desde": time.strftime("%Y-%m-%d %H:%M")})
        _salvar(lista[-MAX_APARELHOS:])
    log.info("[PUSH] aparelho inscrito: %s (%d no total)", nome or "aparelho", len(lista))
    return True


def remover(endpoint: str) -> None:
    with _trava:
        _salvar([a for a in aparelhos() if a["sub"]["endpoint"] != endpoint])


# ── Envio ─────────────────────────────────────────────────────────────────────

def enviar(titulo: str, corpo: str, url: str = "/", tag: str = "jarvis") -> int:
    """Entrega a todos os aparelhos inscritos. Devolve quantos receberam.
    Aparelho que saiu (app removido, permissao tirada) e descartado."""
    lista = aparelhos()
    if not lista:
        return 0
    from pywebpush import WebPushException, webpush
    dados = json.dumps({"title": titulo[:80], "body": corpo[:240], "url": url, "tag": tag}, ensure_ascii=False)
    vapid = _vapid()
    ok = 0
    for a in lista:
        try:
            webpush(a["sub"], data=dados, vapid_private_key=vapid,
                    vapid_claims={"sub": _contato()}, ttl=3600, timeout=10)
            ok += 1
        except WebPushException as e:
            cod = getattr(e.response, "status_code", None)
            if cod in (404, 410):
                log.info("[PUSH] aparelho %s saiu; removido", a.get("nome"))
                remover(a["sub"]["endpoint"])
            else:
                log.warning("[PUSH] falhou para %s (%s): %s", a.get("nome"), cod, str(e)[:120])
        except Exception as e:
            log.warning("[PUSH] falhou para %s: %s", a.get("nome"), str(e)[:120])
    if ok:
        log.info("[PUSH] aviso entregue a %d aparelho(s): %s", ok, titulo[:40])
    return ok


def enviar_em_segundo_plano(titulo: str, corpo: str, url: str = "/", tag: str = "jarvis") -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1" and not os.getenv("JARVIS_PUSH_DIR"):
        return
    threading.Thread(target=enviar, args=(titulo, corpo, url, tag), name="push", daemon=True).start()
