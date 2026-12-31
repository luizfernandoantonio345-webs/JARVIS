"""Escuta melhor: pergunta antes de agir no que ouviu mal e diz como esta o microfone.

O audio e tratado em voice_v2/stt_precise (nivel, vocabulario, segunda tentativa).
Aqui ficam as duas partes que falam com o Senhor:

  - pedido de ACAO ouvido com confianca baixa: "Não entendi direito: o senhor disse
    “...”?". A escuta chama duvidar() e entrega o pedido pelo caminho de sempre
    (janela ou caixa de som); traduzir() o reconhece e o troca pela pergunta, antes
    que qualquer regra aja. So o "sim" devolve o pedido original.
  - "como está meu microfone?" e GET /x/escuta_melhor/diagnostico: medias das
    ultimas 50 frases. So numeros vao para o disco, nunca o que foi dito.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import deque
from pathlib import Path

from fastapi import APIRouter, Depends

import extras
from extras import so_deste_pc

log = logging.getLogger("jarvis.extras.escuta_melhor")
router = APIRouter()

DUVIDA_S = 10          # da escuta ate a conversa (janela, rede local)
RESPOSTA_S = 60
MAX_MEDIDAS = 50
MIN_MEDIDAS = 5
SCRIPT = "scripts/microfone_limpo.sh"

_trava = threading.Lock()


# ── "O senhor disse ...?" ────────────────────────────────────────────────────

_MARCA = "(confirmar o que foi ouvido)"
_MARCA_NAO = "(não era isso que foi dito)"
# O que quer_acao (services/agir) nao cobre: ordens curtas de som, janela e sistema.
_ORDEM = re.compile(
    r"^(?:(?:pode|quero que voce|por favor) )?(?:paus\w+|continu[ae]|proxim[ao]|anterior|pul[ae]r?|volume|mut[ae]|sil[ei]nci\w+|fech\w+|"
    r"deslig\w+|lig(?:a|ar|ue)|reinici\w+|bloque\w+|suspend\w+|minimiz\w+|maximiz\w+|troc\w+|mud[ae]r?|respond\w+|"
    r"escrev[ae]r?|digit\w+|envi\w+|mand[ae]r?|apag\w+|delet\w+|execut\w+|rod[ae]r?|instal\w+|compr\w+)\b")
_ENSINA = re.compile(r"^(?:quando|sempre que|se) eu (?:disser|falar|pedir)\b")
_CORRIGE = re.compile(r"^\W*n[aã]o\W+(?:eu )?(?:disse|falei|pedi|é|era|foi)\s+(?P<certo>.{3,})$", re.I)

_duvida: dict | None = None                  # o que a escuta acabou de entregar
_perguntas: dict[str, dict] = {}             # sessao -> pedido esperando o "sim"


def _norm(t: str) -> str:
    from services import agir
    return agir._sem_nome(agir._norm(t)).strip(" .,!?")


def _ativo() -> bool:
    if os.getenv("JARVIS_CONFIRMA_VOZ", "1").strip().lower() in ("0", "off", "nao", "não", "false"):
        return False
    # sem o extra ligado ninguem faria a pergunta, e o pedido duvidoso seria executado
    return any(extras.nome(m) == "escuta_melhor" for m in extras.modulos())


def e_acao(cmd: str) -> bool:
    from services import agir
    t = _norm(cmd)
    # ensinar atalho grava antes de os extras verem a frase: mal ouvido, melhor ignorar
    return not _ENSINA.match(t) and bool(_ORDEM.match(t) or agir.quer_acao(cmd))


def duvidar(cmd: str) -> bool:
    """A escuta ouviu `cmd` com confianca baixa. True: entregue, que eu pergunto."""
    global _duvida
    if not e_acao(cmd) or not _ativo():
        return False
    formas = [set(_norm(cmd).split())]
    try:
        from services import habilidades
        if (alvo := habilidades.traduzir(cmd)):          # o atalho e trocado antes dos extras
            formas.append(set(_norm(alvo).split()))
    except Exception as e:
        log.debug("[ESCUTA] atalho: %s", e)
    with _trava:
        _duvida = {"cmd": cmd, "formas": formas, "ate": time.time() + DUVIDA_S}
    return True


def _e_a_duvida(t: str) -> str | None:
    """A mensagem e o pedido mal ouvido que a escuta entregou? Consome a duvida."""
    global _duvida
    with _trava:
        d = _duvida
        if d and time.time() > d["ate"]:
            d = _duvida = None
        # outro extra pode ter trocado uma palavra ("isso" -> o assunto): basta a maioria
        ps = set(t.split())
        if not d or not any(len(ps & f) >= 0.6 * max(len(ps), len(f)) for f in d["formas"]):
            return None
        _duvida = None
        return d["cmd"]


def e_resposta(texto: str) -> bool:
    """"sim" ou "nao" a pergunta (e nao a TV falando no meio)."""
    from services import agir
    t = _norm(texto)
    return bool(agir._SIM.match(t) or agir._NAO.match(t) or _CORRIGE.match(texto or ""))


def traduzir(pergunta: str, sessao: str) -> str | None:
    if _duvida is None and sessao not in _perguntas:
        return None
    from services import agir
    from services.chat_service import _raw_query
    texto = _raw_query(pergunta)
    t = _norm(texto)
    agora = time.time()
    if (cmd := _e_a_duvida(t)):
        with _trava:
            _perguntas[sessao] = {"cmd": cmd, "ate": agora + RESPOSTA_S}
        return _MARCA
    with _trava:
        p = _perguntas.pop(sessao, None)                 # mudou de assunto: o "sim" de depois nao vale
    if not p or agora > p["ate"]:
        return None
    if (m := _CORRIGE.match(texto)):
        return m["certo"]
    if agir._NAO.match(t):
        return _MARCA_NAO
    if agir._SIM.match(t):
        from services import habilidades
        return habilidades.traduzir(p["cmd"]) or p["cmd"]
    return None


# ── Medidas ──────────────────────────────────────────────────────────────────

_medidas: deque | None = None


def _arquivo() -> Path:
    return extras.pasta_dados() / "escuta_medidas.json"


def _lidas() -> deque:
    global _medidas
    if _medidas is None:
        try:
            dados = json.loads(_arquivo().read_text(encoding="utf-8"))
            _medidas = deque((d for d in dados if isinstance(d, dict) and "conf" in d), MAX_MEDIDAS)
        except (OSError, ValueError, TypeError):
            _medidas = deque(maxlen=MAX_MEDIDAS)
    return _medidas


def registrar(res: dict) -> None:
    """So numeros de uma frase dita a Sexta-Feira (chamado por stt_precise.registrar)."""
    m = {"quando": int(time.time()), "conf": float(res["confidence"]), "ruido": res.get("ruido_db"),
         "fala": res.get("fala_db"), "segunda": bool(res.get("segunda"))}
    with _trava:
        lidas = _lidas()
        lidas.append(m)
        _arquivo().write_text(json.dumps(list(lidas)), encoding="utf-8")


def _media(ms: list[dict], campo: str) -> float | None:
    v = [m[campo] for m in ms if isinstance(m.get(campo), (int, float))]
    return sum(v) / len(v) if v else None


def _microfone_limpo() -> bool:
    return (Path.home() / ".config/pipewire/pipewire.conf.d/60-jarvis-mic-limpo.conf").exists()


def diagnostico() -> dict:
    from voice_v2 import stt_precise as stt
    from voice_v2.escuta_local import instancia
    with _trava:
        ms = list(_lidas())
    e = instancia()
    seg = getattr(e, "seg", None)
    fala, ruido = _media(ms, "fala"), _media(ms, "ruido")
    d = {
        "frases": len(ms),
        "confianca": round(100 * _media(ms, "conf")) if ms else None,
        "confianca_10": round(100 * _media(ms[-10:], "conf")) if ms else None,
        "baixas": sum(m["conf"] < 0.5 for m in ms),
        "ruido_db": round(ruido) if ruido is not None else None,
        "fala_db": round(fala) if fala is not None else None,
        "ruido_agora_db": round(stt.db(seg.piso)) if seg and seg.hist else None,
        "melhoradas": sum(bool(m.get("segunda")) for m in ms),
        "segunda_tentativa": stt._modo_segunda() or "desligada",
        "whisper": "GPU" if stt.rapido() else "CPU" if stt._modelo is not None or stt._so_cpu else "não carregado",
        "escuta_ligada": bool(e and e.ativo and seg),
        "microfone_limpo": _microfone_limpo(),
    }
    d["sugestao"] = _sugestao(d)
    return d


def _sugestao(d: dict) -> str:
    ruido = d["ruido_db"] if d["ruido_db"] is not None else d["ruido_agora_db"]
    fala = d["fala_db"]
    if ruido is not None and (ruido > -45 or (fala is not None and fala - ruido < 12)):
        if not d["microfone_limpo"]:
            return (f"O ambiente ou o microfone tem chiado alto. Rode `{SCRIPT}` no terminal: tira ruído e eco, "
                    f"explica o que muda e volta atrás com `{SCRIPT} desligar`.")
        return "O filtro de ruído já está ligado e ainda há chiado: afaste o ventilador ou use um fone com microfone."
    if fala is not None and fala < -38:
        return "Sua voz chega baixa: aumente o volume de entrada em Configurações > Som, ou fale mais perto do microfone."
    if d["frases"] < MIN_MEDIDAS:
        return "Ainda ouvi poucas frases para avaliar. Fale comigo mais um pouco e pergunte de novo."
    if d["confianca"] < 65:
        if d["segunda_tentativa"] in ("desligada", "beam"):
            return ("O som está bom, mas ainda erro palavras. Se sobrar processador, ponha JARVIS_STT_SEGUNDA=medium no .env: "
                    "um modelo maior confere as frases duvidosas.")
        return "O som está bom. Nomes que eu erro podem ir em JARVIS_STT_TERMOS, no .env."
    return "Está tudo certo, nada a mudar."


_PERGUNTA_MIC = re.compile(
    r"^(?:me diz |me fala |diz )?(?:"
    r"como (?:esta|ta|anda|vai) (?:o |a )?(?:meu |minha |seu |sua )?(?:microfone|mic|escuta|audicao)(?: hoje| agora)?"
    r"|(?:o )?meu (?:microfone|mic) (?:esta|ta) (?:bom|boa|ruim|ok|funcionando|chiando|limpo|baixo)(?: hoje| agora)?"
    r"|(?:faz(?:er)? |roda(?:r)? |mostra(?:r)? )?(?:o |um )?(?:diagnostico|teste) (?:do|de|da) (?:meu |sua )?(?:microfone|mic|escuta)"
    r"|(?:test[ae]|verific[ae]|confer[ae]) (?:o )?(?:meu )?(?:microfone|mic)"
    r"|(?:voce|vc) (?:esta|ta) me (?:ouvindo|escutando|entendendo) bem"
    r"|como (?:voce|vc) (?:esta|ta) me (?:ouvindo|escutando)"
    r")$")


def _relato() -> tuple[str, str]:
    d = diagnostico()
    linhas = ["**Microfone**"]
    if d["frases"]:
        linhas.append(f"- Confiança média: **{d['confianca']}%** nas últimas {d['frases']} frases ({d['confianca_10']}% nas 10 mais recentes)")
    if d["fala_db"] is not None and d["ruido_db"] is not None:
        linhas.append(f"- Voz em {d['fala_db']} dB e ruído em {d['ruido_db']} dB (quanto mais longe um do outro, melhor)")
    if d["ruido_agora_db"] is not None:
        linhas.append(f"- Ruído neste momento: {d['ruido_agora_db']} dB")
    if d["melhoradas"]:
        linhas.append(f"- A segunda tentativa salvou {d['melhoradas']} frase{'s' if d['melhoradas'] != 1 else ''}")
    if not d["escuta_ligada"]:
        linhas.append("- A escuta deste PC está desligada agora")
    linhas.append(f"- Sugestão: {d['sugestao']}")
    resumo = f"Entendo o senhor com {d['confianca']}% de confiança, em média. " if d["frases"] else ""
    return "\n".join(linhas), resumo + re.sub(r" Rode `.*", " O comando para limpar está na tela.", d["sugestao"])


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if pergunta == _MARCA_NAO:
        return ("Tudo bem, não fiz nada. O que o senhor disse?",) * 2
    if pergunta == _MARCA:
        p = _perguntas.get(sessao)
        return (f"Não entendi direito: o senhor disse “{p['cmd']}”?",) * 2 if p else None
    if len(pergunta) < 120 and _PERGUNTA_MIC.match(_norm(pergunta)):
        return _relato()
    return None


@router.get("/diagnostico", dependencies=[Depends(so_deste_pc)])
def rota_diagnostico() -> dict:
    return diagnostico()
