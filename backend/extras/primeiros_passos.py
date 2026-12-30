"""O que falta configurar, e o guia curto da primeira abertura.

    "o que falta configurar?"  "como configuro o e-mail?"
    GET /x/primeiros_passos    cada recurso com ligado/falta e o passo

Cada item e conferido na hora (programa, arquivo, variavel, Ollama); nada aqui
muda a configuracao, e valor de senha ou endereco nunca entra na resposta. O guia
(frontend/extras/primeiros_passos.js) some depois de concluido ou dispensado, e
quem ja conversava com ela antes nunca o ve.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import time
from importlib.util import find_spec
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends

import extras
from services.ferramentas import _norm

log = logging.getLogger("jarvis.primeiros_passos")

NOME = "primeiros_passos"
PASSO = "Conferindo o que está configurado"
router = APIRouter(dependencies=[Depends(extras.so_deste_pc)])

RAIZ = Path(__file__).resolve().parents[2]
_NO_ENV = "preencha {} no arquivo .env e me reinicie"
_INSTALAR = "./scripts/instalar.sh"

# (ligado, detalhe, passo, comando). Detalhe so quando ajuda; passo e comando so valem se faltar.
Achado = tuple[bool, str, str, str]


# ── Conferir cada recurso ────────────────────────────────────────────────────

def _modelos() -> list[str] | None:
    """Os modelos do Ollama; None = ele nao respondeu."""
    import requests
    from ai.client import ollama_url
    try:
        r = requests.get(f"{ollama_url()}/api/tags", timeout=(1, 3))
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models") or [] if m.get("name")]
    except (requests.RequestException, ValueError, AttributeError, TypeError):
        return None


def _modelo() -> Achado:
    from ai.client import modelo_conversa
    quero, lista = modelo_conversa(), _modelos()
    if lista is None:
        return False, "", "o Ollama não respondeu; ligue-o" if shutil.which("ollama") else "instale o Ollama e o modelo", \
            "sudo systemctl start ollama" if shutil.which("ollama") else _INSTALAR
    if quero not in lista and f"{quero}:latest" not in lista:
        return False, "", f"baixe o modelo {quero}", f"ollama pull {quero}"
    return True, quero, "", ""


def _voz_ligada() -> bool:
    return os.getenv("JARVIS_VOICE_ENABLED", "true").strip().lower() not in ("0", "false", "off", "nao")


def _voz() -> Achado:
    if not _voz_ligada():
        return False, "", _NO_ENV.format("JARVIS_VOICE_ENABLED=true"), ""
    return bool(find_spec("edge_tts")), "", "instale as bibliotecas de voz", _INSTALAR


def _tem_microfone() -> bool:
    try:
        import sounddevice as sd
        return bool(sd.query_devices(kind="input"))
    except Exception:            # sem PortAudio (OSError) ou sem entrada de som (ValueError)
        return False


def _escuta() -> Achado:
    if not _voz_ligada():
        return False, "", _NO_ENV.format("JARVIS_VOICE_ENABLED=true"), ""
    if not find_spec("faster_whisper"):
        return False, "", "instale o reconhecimento de fala", _INSTALAR
    if not (RAIZ / "models/whisper/models--Systran--faster-whisper-small").is_dir():
        return False, "", "baixe o modelo de reconhecimento de fala", _INSTALAR
    return _tem_microfone(), "", "conecte um microfone e escolha-o nas configurações de som do sistema", ""


def _voz_reserva() -> Achado:
    from extras._voz_offline import reserva
    motivo = reserva.falta()
    return not motivo, "", f"{motivo}; veja JARVIS_PIPER_VOZ no .env.example", ""


def _ocr() -> Achado:
    return bool(shutil.which("tesseract")), "", "instale o Tesseract", "sudo apt install tesseract-ocr tesseract-ocr-por"


def _visao() -> Achado:
    from extras._ver_tela.leitura import modelo_visao
    m = modelo_visao()
    return bool(m), m, "baixe um modelo de visão", "ollama pull qwen2.5vl:3b"


def _email() -> Achado:
    from extras._email_agenda import correio
    return bool(correio.conta()), "", _NO_ENV.format("JARVIS_EMAIL_ENDERECO e JARVIS_EMAIL_SENHA_APP (uma senha de app)"), ""


def _agenda() -> Achado:
    from extras._email_agenda import agenda
    return agenda.ligada(), "", _NO_ENV.format("JARVIS_ICAL_URL (o endereço secreto iCal da sua agenda)"), ""


def _casa() -> Achado:
    from extras._casa import ha
    return ha.configurada(), "", _NO_ENV.format("JARVIS_CASA_URL e JARVIS_CASA_TOKEN (Home Assistant)"), ""


def _spotify() -> Achado:
    tem = all(os.getenv(f"JARVIS_SPOTIFY_CLIENT_{x}", "").strip() for x in ("ID", "SECRET"))
    return tem, "", _NO_ENV.format("JARVIS_SPOTIFY_CLIENT_ID e JARVIS_SPOTIFY_CLIENT_SECRET") + "; sem elas uso o YouTube", ""


def _celular() -> Achado:
    if not (shutil.which("tailscale") or shutil.which("tailscale.exe")):
        return False, "", "instale o Tailscale (tailscale.com/download) e siga o guia de instalação", "./scripts/configurar_tailscale.sh"
    return bool(os.getenv("JARVIS_SECRET_KEY", "").strip()), "", "crie a chave de acesso dos aparelhos", \
        ".venv/bin/python scripts/seguranca.py"


def _push() -> Achado:
    from services import notificacoes
    n = len(notificacoes.aparelhos())
    return n > 0, f"{n} {'aparelho' if n == 1 else 'aparelhos'}", "abra a Friday no celular e aceite os avisos", ""


# id, nome, essencial, como pode ser chamado em "como configuro ...?", quem confere
_RECURSOS: tuple[tuple[str, str, bool, str, Callable[[], Achado]], ...] = (
    ("modelo", "Modelo de linguagem", True, r"modelo(?: de linguagem| local)?|ollama", lambda: _modelo()),
    ("voz", "Voz", True, r"(?:sua )?voz|fala", lambda: _voz()),
    ("microfone", "Microfone e escuta", False, r"(?:meu )?microfone|escuta|whisper", lambda: _escuta()),
    ("voz_reserva", "Voz sem internet", False, r"voz (?:sem internet|offline|de reserva)", lambda: _voz_reserva()),
    ("ocr", "Ler texto de imagem e da tela", False, r"ocr|tesseract|leitura (?:da tela|de imagem)", lambda: _ocr()),
    ("visao", "Entender foto", False, r"visao|modelo de visao", lambda: _visao()),
    ("email", "E-mail", False, r"(?:meu )?e-?mail", lambda: _email()),
    ("agenda", "Agenda", False, r"(?:minha )?(?:agenda|calendario)|google agenda", lambda: _agenda()),
    ("casa", "Casa inteligente", False, r"(?:minha )?casa(?: inteligente)?|home assistant", lambda: _casa()),
    ("spotify", "Spotify", False, r"spotify", lambda: _spotify()),
    ("celular", "Acesso pelo celular", False, r"(?:meu |acesso (?:pelo|do) )?(?:celular|iphone)|tailscale", lambda: _celular()),
    ("push", "Avisos no celular", False, r"push|notificacoes|avisos no celular", lambda: _push()),
)


def conferir(so: str = "") -> list[dict]:
    lista = []
    for id_, nome, essencial, _, f in _RECURSOS:
        if so and id_ != so:
            continue
        try:
            ligado, detalhe, passo, comando = f()
        except Exception as e:
            log.warning("[PASSOS] %s: %s", id_, type(e).__name__)
            ligado, detalhe, passo, comando = False, "", "não consegui conferir; veja o registro da Friday", ""
        lista.append({"id": id_, "nome": nome, "essencial": essencial, "ligado": ligado,
                      "detalhe": detalhe if ligado else "", "passo": "" if ligado else passo, "comando": "" if ligado else comando})
    return lista


# ── Guia da primeira abertura ────────────────────────────────────────────────

def _arquivo() -> Path:
    return extras.pasta_dados() / "primeiros_passos.json"


def _estado() -> dict:
    try:
        d = json.loads(_arquivo().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _gravar(**campos) -> None:
    _arquivo().write_text(json.dumps({**_estado(), **campos}), encoding="utf-8")


def _ja_conversou() -> bool:
    from services import session_store
    if not Path(session_store._DB_PATH).is_file():
        return False
    try:
        c = sqlite3.connect(session_store._DB_PATH, timeout=3)
        try:
            return c.execute("SELECT 1 FROM session_messages WHERE role = 'user' AND session_id NOT LIKE 'prova-%' LIMIT 1").fetchone() is not None
        finally:
            c.close()
    except sqlite3.OperationalError:        # banco novo, ainda sem a tabela
        return False


def mostrar_guia() -> bool:
    """So na instalacao nova: quem tem historico na primeira checagem ja usa."""
    e = _estado()
    if e.get("fim"):
        return False
    if not e.get("inicio"):
        _gravar(**{"fim" if _ja_conversou() else "inicio": time.time()})
        return not _estado().get("fim")
    return True


@router.get("")
def ver() -> dict:
    lista, conversou = conferir(), _ja_conversou()
    guia = mostrar_guia()
    if guia and conversou and all(x["ligado"] for x in lista if x["essencial"]):
        _gravar(fim=time.time())
        guia = False
    return {"recursos": lista, "conversou": conversou, "guia": guia}


@router.get("/guia")
def guia() -> dict:
    """Leve: a tela pergunta isto a cada abertura e so entao confere os recursos."""
    return {"guia": mostrar_guia()}


@router.post("/dispensar")
def dispensar() -> dict:
    _gravar(fim=time.time())
    return {"ok": True}


# ── Conversa ─────────────────────────────────────────────────────────────────

_CHAMA = r"(?:(?:ei|oi|ok|hey) )?(?:(?:friday|jarvis)[ ,:!]+)?"
_MIM = r"(?:me )?(?:diz|diga|fala|fale|mostra|mostre|lista|liste)(?: (?:pra|para) mim)? "
_EM = r"(?: (?:em voce|na friday|no jarvis|da friday))"
_LISTA = re.compile(
    rf"{_CHAMA}(?:{_MIM})?(?:"
    rf"o que (?:ainda )?falta(?: (?:eu|(?:pra|para) (?:eu|mim)))?(?: (?:pra|para))? (?:configurar{_EM}?|(?:ligar|ativar|instalar){_EM})"
    rf"|(?:ainda )?falta (?:eu )?configurar (?:alguma coisa|algo|mais alguma coisa){_EM}?"
    rf"|(?:quais|que) recursos (?:seus )?(?:estao (?:ligados|desligados|configurados|faltando)|faltam)"
    rf"|(?:os |o guia de )?primeiros passos)(?: ainda)?(?:,? (?:por favor|friday|jarvis))?")
_COMO = re.compile(
    rf"{_CHAMA}(?:me (?:ensina|explica) )?como (?:que )?(?:eu )?(?:faco (?:pra|para) )?(?:configur\w{{1,2}}|ativ\w{{1,2}}|habilit\w{{1,2}}) "
    rf"(?:o |a |os |as )?(?P<x>.{{2,40}}?){_EM}?(?:,? (?:por favor|friday|jarvis))?")


def _pedido(pergunta: str) -> str | None:
    """"" = a lista toda; id = um recurso; None = nao e comigo."""
    if len(pergunta) > 120:
        return None
    t = re.sub(r"\s+", " ", re.sub(r"[?!.]+", " ", _norm(pergunta))).strip()
    if _LISTA.fullmatch(t):
        return ""
    if (m := _COMO.fullmatch(t)):
        return next((r[0] for r in _RECURSOS if re.fullmatch(r[3], m["x"])), None)
    return None


def serve(pergunta: str, sessao: str) -> bool:
    return _pedido(pergunta) is not None


def _linha(x: dict) -> str:
    return f"{x['nome']}: {x['passo']}" + (f": `{x['comando']}`" if x["comando"] else "") + "."


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    qual = _pedido(pergunta)
    if qual is None:
        return None
    lista = conferir(qual)
    if qual:
        x = lista[0]
        if x["ligado"]:
            r = f"{x['nome']} já está configurado, senhor" + (f": {x['detalhe']}." if x["detalhe"] else ".")
            return r, r
        return f"Para configurar, senhor. {_linha(x)}", f"Falta um passo, senhor: {x['passo']}." + (" O comando está na tela." if x["comando"] else "")
    faltam = [x for x in lista if not x["ligado"]]
    if not faltam:
        r = "Está tudo configurado, senhor."
        return r, r
    base = [x for x in faltam if x["essencial"]]
    resto = [x for x in faltam if not x["essencial"]]
    partes = []
    if base:
        partes.append("Essencial:\n" + "\n".join(f"- {_linha(x)}" for x in base))
    if resto:
        partes.append("Opcional:\n" + "\n".join(f"- {_linha(x)}" for x in resto))
    if (prontos := [x["nome"] for x in lista if x["ligado"]]):
        partes.append("Já ligado: " + ", ".join(prontos) + ".")
    if base:
        fala = "Falta o essencial, senhor: " + " e ".join(x["nome"].lower() for x in base) + ". Os passos estão na tela."
    else:
        n = len(resto)
        fala = f"O essencial está pronto, senhor. {'Falta um recurso opcional' if n == 1 else f'Faltam {n} recursos opcionais'}; os passos estão na tela."
    return "\n\n".join(partes), fala
