"""Abertura do JARVIS: um trecho de musica ao abrir a janela e a saudacao.

A musica e do proprio usuario (direito autoral: nao vem no projeto). Ele poe
o arquivo em data/intro/ (fora do git) ou aponta JARVIS_INTRO_ARQUIVO. Sem
arquivo, a abertura e so a saudacao falada. So o arquivo configurado e
servido: a rota nao recebe caminho nenhum da requisicao.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

try:
    from backend.config import get_config
except ImportError:
    from config import get_config

router = APIRouter()

RAIZ = Path(__file__).resolve().parents[2]
PASTA = RAIZ / "data" / "intro"
TIPOS = {
    ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
    ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav", ".flac": "audio/flac",
    ".webm": "audio/webm",
}


def arquivo() -> Path | None:
    """O audio da abertura: o configurado ou o primeiro de data/intro/."""
    cfg = get_config()
    if cfg.intro_arquivo.strip():
        p = Path(cfg.intro_arquivo.strip()).expanduser()
        if not p.is_absolute():
            p = RAIZ / p
        return p if p.is_file() and p.suffix.lower() in TIPOS else None
    if PASTA.is_dir():
        for p in sorted(PASTA.iterdir()):
            if p.is_file() and p.suffix.lower() in TIPOS:
                return p
    return None


def saudacao(agora: datetime | None = None) -> str:
    h = (agora or datetime.now()).hour
    periodo = "Bom dia" if 5 <= h < 12 else "Boa tarde" if 12 <= h < 18 else "Boa noite"
    titulo = (get_config().user_title or "senhor").strip().lower()
    return f"{periodo}, {titulo}. Todos os sistemas online."


@router.get("")
async def info() -> dict:
    cfg = get_config()
    if not cfg.intro_enabled:
        return {"ativo": False}
    a = arquivo()
    return {
        "ativo": True,
        "audio": "/intro/audio" if a else None,
        "segundos": max(3.0, min(float(cfg.intro_segundos), 120.0)),
        "inicio": max(0.0, float(cfg.intro_inicio)),
        "volume": max(0.0, min(float(cfg.intro_volume), 1.0)),
        "saudacao": saudacao() if cfg.intro_saudacao else "",
    }


@router.get("/audio")
async def audio() -> FileResponse:
    a = arquivo() if get_config().intro_enabled else None
    if not a:
        raise HTTPException(404, "Sem musica de abertura (ponha um audio em data/intro/)")
    return FileResponse(a, media_type=TIPOS[a.suffix.lower()], headers={"Cache-Control": "no-store"})
