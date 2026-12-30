"""Painel de saude: o que a interface mostra em SERVICOS.

Cada item: {"nome", "ok", "detalhe"}. Checagens baratas (< ~150 ms no total),
chamadas a cada 30 s pela interface.
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from fastapi import APIRouter

router = APIRouter(tags=["saude"])


def _ollama() -> list[dict]:
    import httpx
    from config import get_config
    cfg = get_config()
    from ai.client import modelo_conversa
    modelo = modelo_conversa()
    try:
        ps = httpx.get(f"{cfg.ollama_url}/api/ps", timeout=2).json().get("models", [])
    except Exception:
        return [{"nome": "Modelo (Ollama)", "ok": False, "detalhe": "Ollama não responde"}]
    m = next((x for x in ps if x.get("name", "").startswith(modelo)), None)
    if not m:
        return [{"nome": "Modelo (Ollama)", "ok": False, "detalhe": f"{modelo} não carregado"}]
    total, vram = m.get("size", 0), m.get("size_vram", 0)
    gpu = round(100 * vram / total) if total else 0
    return [{"nome": "Modelo na GPU", "ok": gpu >= 99,
             "detalhe": f"{modelo}: {gpu}% GPU" + ("" if gpu >= 99 else " (parte na CPU: mais lento)")}]


def _gpu() -> dict:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=2).stdout.split(",")
        usado, total = int(out[0]), int(out[1])
        return {"nome": "VRAM", "ok": usado / total < 0.95, "detalhe": f"{usado} de {total} MB"}
    except Exception:
        return {"nome": "VRAM", "ok": False, "detalhe": "nvidia-smi indisponível"}


def _ouvido() -> dict:
    try:
        from voice_v2 import input as stt
        m = stt._whisper_model
        if m is None:
            return {"nome": "Ouvido (Whisper)", "ok": False, "detalhe": "não carregado"}
        dev = getattr(getattr(m, "model", None), "device", "?")
        return {"nome": "Ouvido (Whisper)", "ok": True, "detalhe": f"small em {dev}"}
    except Exception as e:
        return {"nome": "Ouvido (Whisper)", "ok": False, "detalhe": str(e)[:60]}


def _voz() -> dict:
    try:
        from routes import jarvis_tts as t
        if time.time() - t._edge_falhou_em < 60:
            return {"nome": "Voz", "ok": True, "detalhe": "voz local (Piper): serviço da Microsoft fora do ar"}
        return {"nome": "Voz", "ok": True, "detalhe": "Francisca (Microsoft) + efeito IA"}
    except Exception:
        return {"nome": "Voz", "ok": False, "detalhe": "rota de voz não carregou"}


def _spotify() -> dict:
    from services import spotify_control as sp
    if not sp.configurado():
        return {"nome": "Spotify", "ok": False, "detalhe": "sem chaves no .env (toca no YouTube)"}
    if sp.bloqueado_pelo_apparmor():
        return {"nome": "Spotify", "ok": False, "detalhe": "AppArmor recusou: rode pelo serviço, não pelo VS Code"}
    return {"nome": "Spotify", "ok": True, "detalhe": "API conectada"}


def _escuta() -> dict:
    from voice_v2.escuta_local import instancia
    e = instancia()
    if not e or not e.ativo:
        return {"nome": "Escuta local", "ok": False, "detalhe": "desligada: \"Friday\" usa o Chrome"}
    return {"nome": "Escuta local", "ok": True, "detalhe": "\"Friday\" ouvido no PC (sem Google)"}


def _backup() -> dict:
    pasta = Path.home() / ".local/share/jarvis/backups"
    ultimos = sorted(pasta.glob("jarvis-*.tar.gz"))
    if not ultimos:
        return {"nome": "Backup", "ok": False, "detalhe": "nenhum backup ainda"}
    idade_h = (time.time() - ultimos[-1].stat().st_mtime) / 3600
    return {"nome": "Backup", "ok": idade_h < 48, "detalhe": f"último há {idade_h:.0f} h ({len(ultimos)} guardados)"}


def _avisos() -> dict:
    from services import notificacoes
    n = len(notificacoes.aparelhos())
    # opcional: sem aparelho inscrito nao e falha
    return {"nome": "Avisos no celular", "ok": True,
            "detalhe": f"{n} aparelho{'s' if n != 1 else ''}" if n else "nenhum (ative no app do iPhone)"}


def _isolamento() -> dict:
    """Codigo que a Friday escreve so roda isolado. No servico, o AppArmor do
    Ubuntu 24.04 exige o perfil do bwrap (scripts/isolamento_bwrap.sh)."""
    from services import programador
    i = programador.isolamento()
    if i["ok"]:
        return {"nome": "Isolamento do código", "ok": True,
                "detalhe": "desligado (JARVIS_SEM_ISOLAMENTO=1)" if i.get("desligado") else "ok (sem internet, sem a pasta pessoal)"}
    return {"nome": "Isolamento do código", "ok": False,
            "detalhe": f"bloqueado pelo Ubuntu: rode {programador.COMO_LIBERAR}"}


@router.get("/saude")
def saude():
    itens = [{"nome": "Backend", "ok": True, "detalhe": "online"}]
    from services.celular import item_de_saude as _celular
    from services.prova_noturna import item_de_saude as _prova
    from services.semana import item_de_saude as _semana
    for f in (_ollama, _gpu, _ouvido, _escuta, _voz, _spotify, _backup, _avisos, _celular, _prova, _semana,
              _isolamento):
        try:
            r = f()
            itens += r if isinstance(r, list) else [r]
        except Exception as e:
            itens.append({"nome": f.__name__.strip("_"), "ok": False, "detalhe": str(e)[:60]})
    return {"ok": all(i["ok"] for i in itens), "itens": itens}
