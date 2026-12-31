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


def modelo_carregado() -> tuple[str, int | None]:
    """(modelo de conversa, % dele na GPU); None = nao carregado. Levanta se o Ollama nao responde."""
    import httpx
    from ai.client import modelo_conversa, ollama_url
    modelo = modelo_conversa()
    r = httpx.get(f"{ollama_url()}/api/ps", timeout=2)
    r.raise_for_status()
    m = next((x for x in r.json().get("models", []) if x.get("name", "").startswith(modelo)), None)
    if not m:
        return modelo, None
    total = m.get("size", 0)
    return modelo, round(100 * m.get("size_vram", 0) / total) if total else 0


def _ollama() -> list[dict]:
    try:
        modelo, gpu = modelo_carregado()
    except Exception:
        return [{"nome": "Modelo (Ollama)", "ok": False, "detalhe": "Ollama não responde"}]
    if gpu is None:
        return [{"nome": "Modelo (Ollama)", "ok": False, "detalhe": f"{modelo} não carregado"}]
    return [{"nome": "Modelo na GPU", "ok": gpu >= 99,
             "detalhe": f"{modelo}: {gpu}% GPU" + ("" if gpu >= 99 else " (parte na CPU: mais lento)")}]


def vram() -> tuple[int, int] | None:
    """(MB usados, MB totais) da placa NVIDIA; None = nao da para medir."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=2).stdout.split("\n")[0].split(",")
        return int(out[0]), int(out[1])
    except Exception:
        return None


def _gpu() -> dict:
    v = vram()
    if not v:
        return {"nome": "VRAM", "ok": False, "detalhe": "nvidia-smi indisponível"}
    return {"nome": "VRAM", "ok": v[0] / v[1] < 0.95, "detalhe": f"{v[0]} de {v[1]} MB"}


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
        return {"nome": "Escuta local", "ok": False, "detalhe": "desligada: \"Sexta-Feira\" usa o Chrome"}
    return {"nome": "Escuta local", "ok": True, "detalhe": "\"Sexta-Feira\" ouvido no PC (sem Google)"}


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
    """Codigo que a Sexta-Feira escreve so roda isolado. No servico, o AppArmor do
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

    def _autodiagnostico() -> list[dict]:
        from extras import autodiagnostico
        return autodiagnostico.itens_de_saude() if autodiagnostico.ligado() else []
    for f in (_ollama, _gpu, _ouvido, _escuta, _voz, _spotify, _backup, _avisos, _celular, _prova, _semana,
              _isolamento, _autodiagnostico):
        try:
            r = f()
            itens += r if isinstance(r, list) else [r]
        except Exception as e:
            itens.append({"nome": f.__name__.strip("_"), "ok": False, "detalhe": str(e)[:60]})
    return {"ok": all(i["ok"] for i in itens), "itens": itens}
