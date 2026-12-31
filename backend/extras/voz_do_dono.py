"""Voz do dono: "aprende a minha voz" e ela passa a separar o Senhor da TV e das visitas.

A escuta do PC (voice_v2/escuta_local) pergunta aqui de quem e cada fala:
  - outra voz sem "Sexta-Feira", no meio da conversa: ignorada;
  - outra voz com "Sexta-Feira": responde o que e comum;
  - outra voz pedindo algo que exige confirmacao, ou dizendo o "sim": recusada, e o
    Senhor pode confirmar digitando na tela.
So RESTRINGE: nao libera nada e nao substitui nenhuma confirmacao, porque uma gravacao
engana. Texto digitado nunca passa por aqui. Sem cadastro, ou com erro, tudo fica como antes.

Guarda so numeros da voz do proprio dono (0600), nunca o audio. Nao identifica mais ninguem.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
from fastapi import APIRouter, Depends

import extras
from extras import conversa_continua, so_deste_pc
from extras._voz_do_dono import vetor as vz
from services.ferramentas import CATALOGO, Resultado, ferramenta

log = logging.getLogger("jarvis.extras.voz_do_dono")
router = APIRouter()

FRASES = ("Sexta-Feira, quero saber como vai ficar o tempo amanhã.",
          "Abre a minha lista de tarefas e toca uma música calma.",
          "Hoje eu trabalhei bastante e preciso descansar um pouco.",
          "Me lembra de ligar para o banco na sexta às dez horas.",
          "Sexta-Feira, sim, eu confirmo.")           # ela vai ouvir justo isto nas confirmacoes
_ORDINAL = ("Primeira", "Segunda", "Terceira", "Quarta", "Quinta")
ESPERA_S = 90.0            # sem ouvir a frase, o cadastro termina sozinho
MIN_VOZ_S = 0.8            # menos que isso nao descreve a voz de ninguem
MIN_SNR_DB = 9.0
RECUSA_S = 120.0
LETRAS_S = 20.0            # ela nao le mais rapido que isso: antes disso, a voz e a dela
AVISO = ("Isso não é uma senha: uma gravação ou uma voz parecida engana. "
         "Serve para filtrar; as confirmações de sempre continuam.")
FRACO = ("Sem um modelo de voz instalado, uso um jeito simples, que confunde vozes parecidas: "
         "ele só restringe, nunca libera nada.")

_trava = threading.RLock()


def ligado() -> bool:
    return os.getenv("JARVIS_VOZ_DONO", "1").strip().lower() not in ("0", "off", "nao", "não", "false")


def _ativo() -> bool:
    return ligado() and any(extras.nome(m) == "voz_do_dono" for m in extras.modulos())


# ── O que fica guardado ──────────────────────────────────────────────────────

_guardado: tuple | None = None               # ((arquivo, mtime), dados)


def _arquivo() -> Path:
    return extras.pasta_dados() / "voz_do_dono.json"


def _dados() -> dict | None:
    global _guardado
    p = _arquivo()
    try:
        chave = (p, p.stat().st_mtime_ns)
    except OSError:
        return None
    g = _guardado
    if g is None or g[0] != chave:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            d["ref"] = vz.Referencia(np.array(d["vetor"]), np.array(d["escala"]) if d["escala"] else None,
                                     float(d["alto"]), float(d["baixo"]), [])
        except (ValueError, KeyError, TypeError, OSError) as e:
            log.warning("[VOZ] cadastro ilegivel: %s", e)
            d = None
        g = _guardado = (chave, d)
    return g[1]


def _gravar(r: vz.Referencia, tipo: str) -> None:
    p = _arquivo()
    novo = p.with_suffix(".tmp")
    novo.unlink(missing_ok=True)
    with os.fdopen(os.open(novo, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump({"tipo": tipo, "vetor": r.vetor.tolist(), "escala": [] if r.escala is None else r.escala.tolist(),
                   "alto": r.alto, "baixo": r.baixo, "em": time.time()}, f)
    os.replace(novo, p)


def cadastrado() -> bool:
    return _ativo() and _dados() is not None


# ── De quem e esta fala? ─────────────────────────────────────────────────────

class Voz(NamedTuple):
    quem: str                # dono | duvida | outra | curta
    nota: float = 0.0


def conferir(audio: np.ndarray) -> Voz | None:
    """None = nao da para dizer (sem cadastro, modelo trocado, erro): vale como antes."""
    try:
        d = _dados()
        if d is None or d["tipo"] != vz.tipo():
            return None
        f = vz.analisar(audio)
        if f is None or f.segundos < MIN_VOZ_S:
            return Voz("curta")
        r = d["ref"]
        n = vz.nota(vz.vetor(f), r.vetor, r.escala)
        return Voz("dono" if n >= r.alto else "outra" if n < r.baixo else "duvida", n)
    except Exception as e:
        log.warning("[VOZ] nao deu para conferir a voz: %s", e)
        return None


# ── O que so ele pode pedir por voz ──────────────────────────────────────────

_SIM_LONGO = re.compile(r"^(?:sim )?(?:pode |eu )?(?:confirmo|confirmado|autorizo|autorizado|pode (?:executar|mandar|enviar|apagar|fazer))"
                        r"(?: (?:sim|senhora?|friday|por favor|o envio|a acao|tudo))*$")
_AUTORIZA = re.compile(r"\b(?:autoriz\w+|confirmo|confirmado|pode executar)\b")
_PEDE_SIM = re.compile(
    r"^(?:(?:por favor|pode|quero que voce|voce pode) )?(?:"
    r"(?:envi\w+|mand\w+|respond\w+|escrev\w+) (?:\w+ ){0,3}?(?:e ?mails?|mensage(?:m|ns)|whatsapp)|"
    r"(?:apag|delet|exclu|remov)\w* (?:\w+ ){0,3}?(?:gravac(?:ao|oes)|arquivos?|pastas?|e ?mails?|tudo|todos|todas)|"
    r"cancel\w+ (?:tudo|(?:todos )?os (?:meus )?lembretes)|preench\w+ (?:\w+ ){0,3}?formulario)\b")
_MINHA_VOZ = r"(?:o cadastro d)?(?:a )?minha voz"
_FIM = r"(?: (?:de novo|novamente|outra vez|agora|por favor|senhora?|friday))*$"
_INICIO = r"^(?:(?:por favor|pode|quero que voce|voce pode|entao|agora) )*"
_APRENDE = re.compile(rf"{_INICIO}(?:aprend(?:e|a|er)|cadastr(?:a|e|ar)|decor(?:a|e|ar)|memoriz(?:a|e|ar)) {_MINHA_VOZ}{_FIM}")
_ESQUECE = re.compile(rf"{_INICIO}(?:esquec(?:e|a|er)|apag(?:a|ue|ar)|remov(?:e|a|er)|delet(?:a|e|ar)) {_MINHA_VOZ}{_FIM}")
_ESTADO = re.compile(rf"^(?:friday )?(?:(?:voce|vc) )?(?:(?:ja|ainda) )?(?:reconhece|reconheceu|conhece|sabe reconhecer|"
                     rf"consegue reconhecer|aprendeu) {_MINHA_VOZ}{_FIM}")
_CANCELA = re.compile(r"^(?:cancel(?:a|e|ar)|par(?:a|e|ar)|deixa)(?: (?:o )?cadastro)?(?: d?a (?:minha )?voz)?(?: por favor)?$")

_recusada: dict | None = None                # {"cmd", "ate"}: espera o "sim" digitado


def _norm(t: str) -> str:
    return conversa_continua._norm(t)


def _esperando_sim() -> bool:
    from extras import cerebro_hibrido
    from services import agir
    agora = time.time()
    return (any(p["ate"] > agora for p in list(agir._pendentes.values()))
            or any(ate > agora for _, ate in list(cerebro_hibrido._pendentes.values())) or _recusa_viva() is not None)


def _recusa_viva() -> dict | None:
    r = _recusada
    return r if r and r["ate"] > time.time() else None


def sensivel(cmd: str) -> str:
    """"sim" (aprova algo), "pedido" (vai exigir o sim) ou "" (comum)."""
    from extras import planejar
    from services import agir
    t = _norm(cmd)
    if len(t) <= 60:
        sim = planejar._e_sim(t) or _SIM_LONGO.match(t)
        # "autorizo" tambem vale para um pedido que so a janela conhece
        if _AUTORIZA.search(t) and sim or sim and _esperando_sim():
            return "sim"
    if _APRENDE.match(t) or _ESQUECE.match(t) or _PEDE_SIM.match(t):
        return "pedido"
    if any(f.confirma and f.quando and re.search(f.quando, t) for f in list(CATALOGO.values())) and agir.quer_acao(cmd):
        return "pedido"
    return ""


def decidir(cmd: str, tipo: str, v: Voz | None) -> tuple[str, str]:
    """(comando, "") = segue; ("", frase) = recusado."""
    global _recusada
    if v is None or v.quem == "dono" or tipo == "pedido" and v.quem == "curta":
        if tipo == "sim":                        # "sim, eu confirmo": quem espera so le a forma curta,
            return ("confirmo" if _AUTORIZA.search(_norm(cmd)) else "sim"), ""     # e a janela so le "confirmo"
        return cmd, ""
    with _trava:
        _recusada = {"cmd": cmd if tipo == "pedido" else "", "ate": time.time() + RECUSA_S}
    log.info("[VOZ] pedido que exige o dono recusado (%s, %.2f)", v.quem, v.nota)     # nunca o texto
    if v.quem == "curta":
        return "", "Foi curto demais para eu reconhecer a sua voz. Diga “Sexta-Feira, sim, eu confirmo”, ou digite “sim” na tela."
    porque = "Não tenho certeza de que é a voz do senhor" if v.quem == "duvida" else "Não reconheci a voz do senhor"
    return "", f"{porque}, então não fiz. Se for o senhor, digite “sim” na tela."


def conferir_gravacao(dados: bytes, res: dict) -> dict:
    """Para /voice/transcribe: o "sim" que a janela do PC gravou segue a mesma regra."""
    try:
        if not res.get("accepted") or not cadastrado() or not (tipo := sensivel(res.get("text") or "")):
            return res
        with wave.open(io.BytesIO(dados)) as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (vz.SR, 1, 2):
                return res
            x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        cmd, recusa = decidir(res["text"], tipo, conferir(x))
        if recusa:
            extras.avisar(recusa)
            return {**res, "accepted": False, "text": "", "reason": "voz_desconhecida"}
        return {**res, "text": cmd}
    except Exception as e:
        log.warning("[VOZ] nao deu para conferir a gravacao: %s", e)
        return res


# ── Confirmar na tela o que a voz nao pode ───────────────────────────────────

def _prova(sessao: str) -> bool:
    return (sessao or "").startswith("prova-")


def traduzir(pergunta: str, sessao: str) -> str | None:
    """O "sim" digitado devolve o pedido recusado, que ainda passa pela confirmacao dele."""
    global _recusada
    if _recusada is None or _prova(sessao):
        return None
    from services import agir
    from services.chat_service import _raw_query
    pergunta = _raw_query(pergunta)
    t = _norm(pergunta) if len(pergunta) <= 60 else ""
    with _trava:
        r = _recusa_viva()
        if r and r["cmd"] and agir._SIM.match(t):
            _recusada = None
            return r["cmd"]
        if r is None or not (agir._SIM.match(t) or agir._NAO.match(t)):
            _recusada = None                     # mudou de assunto: o "sim" de depois nao vale
    return None


def _da_outra_conversa(t: str, sessao: str) -> tuple[str, str] | None:
    """Sem janela aberta, o pedido ficou esperando na conversa da voz, e nao nesta da tela."""
    global _recusada
    from services import agir, permissoes
    if permissoes.contexto(sessao).celular and agir._SIM.match(t):
        return None                              # o "ok" do iPhone nao aprova o que a voz do PC pediu
    with _trava:
        if _recusa_viva() is None or not (agir._SIM.match(t) or agir._NAO.match(t)):
            return None
        _recusada = None
    p = agir._pendentes.get("voz_local")
    if p and not p.get("plano") and p["ate"] > time.time():
        return agir.responder_confirmacao(t, "voz_local")
    return ("Tudo bem, não fiz nada.",) * 2 if agir._NAO.match(t) else None


# ── Cadastro ─────────────────────────────────────────────────────────────────

@dataclass
class Cadastro:
    ate: float
    ouvir_de: float                              # antes disso quem fala e ela
    tipo: str
    qual: int = 0
    vetores: dict[int, np.ndarray] = field(default_factory=dict)
    avisou: bool = False                         # ja disse que nao ouviu esta frase


_cadastro: Cadastro | None = None


def cadastrando() -> bool:
    global _cadastro
    c = _cadastro
    if c and time.time() > c.ate:
        _cadastro = None
        log.info("[VOZ] cadastro terminou sem todas as frases")
        return False
    return c is not None


def _pedir(c: Cadastro, antes: str = "") -> str:
    msg = f"{antes}{_ORDINAL[c.qual]} frase: “{FRASES[c.qual]}”"
    agora = time.time()
    c.ate, c.ouvir_de, c.avisou = agora + ESPERA_S, agora + len(msg) / LETRAS_S, False
    return msg


def _comecar(sessao: str) -> tuple[str, str]:
    global _cadastro
    from voice_v2.escuta_local import instancia
    e = instancia()
    if e is None or not e.ativo:
        return ("A escuta deste PC está desligada, senhor. Preciso dela para aprender a sua voz.",) * 2
    if sessao not in ("voz_local", e.conversa.sessao):     # o microfone que vale e o do PC
        return ("Eu aprendo a voz pelo microfone do PC, senhor. Peça pela janela de lá, ou falando.",) * 2
    c = Cadastro(0, 0, vz.tipo())
    fala = _pedir(c, "Vou pedir cinco frases curtas, senhor. Fale normalmente, sem música nem TV ligada. ")
    _cadastro = c
    lista = "\n".join(f"{i}. {f}" for i, f in enumerate(FRASES, 1))
    return (f"**Aprendendo a sua voz.** Leia uma frase de cada vez, quando eu pedir, sem música nem TV:\n{lista}\n\n"
            "Guardo só os números que descrevem a voz, nunca o áudio. Para desistir: “cancela”."), fala


def _problema(f: vz.Fala | None, v: np.ndarray | None) -> str:
    if f is None or f.segundos < MIN_VOZ_S:
        return "Ficou curta demais."
    if f.estourado > 0.01:
        return "O som estourou; fale um pouco mais longe do microfone."
    if f.snr < MIN_SNR_DB:
        return "Tem barulho demais; chegue mais perto ou desligue o som em volta."
    if v is None or not np.isfinite(v).all():
        return "Não peguei bem a sua voz; fale normalmente, sem sussurrar."
    return ""


def receber(audio: np.ndarray, texto: str, inicio: float) -> str | None:
    """Uma fala durante o cadastro -> o que dizer (None = nao era a frase)."""
    global _cadastro
    with _trava:
        c = _cadastro
        if c is None or inicio < c.ouvir_de:
            return None
        t = _norm(texto)
        if _CANCELA.match(t):
            _cadastro = None
            return "Cancelei o cadastro da voz, senhor."
        pedida = set(_norm(FRASES[c.qual]).split())
        if len(pedida & set(t.split())) < 0.5 * len(pedida):
            if c.avisou:
                return None                      # TV ou conversa: nao fica respondendo
            msg = _pedir(c, "Não ouvi a frase que pedi, senhor. ")
            c.avisou = True
            return msg
        f = vz.analisar(audio)
        v = vz.vetor(f) if f and f.segundos >= MIN_VOZ_S else None
        if (ruim := _problema(f, v)):
            return _pedir(c, f"{ruim} De novo. ")
        c.vetores[c.qual] = v
        falta = next((i for i in range(len(FRASES)) if i not in c.vetores), None)
        if falta is not None:
            c.qual = falta
            return _pedir(c, "Certo. ")
        return _terminar(c)


def _terminar(c: Cadastro) -> str:
    global _cadastro
    simples = c.tipo == vz.NUMPY
    r = vz.calibrar([c.vetores[i] for i in range(len(FRASES))], simples)
    if (i := vz.destoante(r, simples)) is not None:
        ruins = [k for k, n in enumerate(r.notas) if n < vz._MINIMA[simples]]
        if len(ruins) > 2:                       # nao e uma frase ruim: sao vozes ou ruidos diferentes
            _cadastro = None
            return ("As frases ficaram diferentes demais entre si, senhor, e não guardei nada. "
                    "Tente de novo num momento mais silencioso: “aprende a minha voz”.")
        del c.vetores[i]
        c.qual = i
        return _pedir(c, "Uma delas saiu diferente das outras. ")
    _cadastro = None
    try:
        _gravar(r, c.tipo)
    except OSError as e:
        log.warning("[VOZ] nao gravou o cadastro: %s", e)
        return "Ouvi as frases, senhor, mas não consegui guardar o cadastro no disco."
    return ("Pronto, senhor, aprendi a sua voz. Ações que pedem confirmação agora só aceitam a sua, ou a tela. "
            + ("É um reconhecimento simples: confunde vozes parecidas e não serve de senha." if simples else
               "Não é uma senha: uma gravação pode me enganar."))


# ── Conversa ─────────────────────────────────────────────────────────────────

@ferramenta("esquecer_voz", "Apaga o cadastro da voz do Senhor.", {}, acao=True, rotulo="Esquecendo a sua voz",
            confirma=True, quando=r"(?!)")       # nunca oferecida ao modelo
def esquecer_voz() -> Resultado:
    global _cadastro
    _cadastro = None
    try:
        _arquivo().unlink()
    except FileNotFoundError:
        return Resultado(False, "Não há voz guardada, senhor.")
    except OSError as e:
        return Resultado(False, f"Não consegui apagar o cadastro da voz: {e.strerror}.")
    return Resultado(True, "Esqueci a sua voz, senhor. A escuta volta a aceitar qualquer pessoa.")


def _situacao() -> dict:
    d = _dados()
    tipo = vz.tipo()
    return {"cadastrada": d is not None, "em": d["em"] if d else None, "modo": "simples" if tipo == vz.NUMPY else "modelo",
            "refazer": d is not None and d["tipo"] != tipo, "cadastrando": cadastrando(), "aviso": AVISO}


def _estado() -> tuple[str, str]:
    s = _situacao()
    if not s["cadastrada"]:
        return ("Ainda não, senhor. Diga “aprende a minha voz” e eu peço cinco frases curtas.",) * 2
    if s["refazer"]:
        return ("Tenho o cadastro, mas o modelo de voz mudou e ele não vale mais. Diga “aprende a minha voz” de novo, senhor.",) * 2
    quando = time.strftime("%d/%m/%Y", time.localtime(s["em"]))
    return (f"**Reconheço a sua voz**, senhor (aprendi em {quando}).\n"
            "- Outra voz sem “Sexta-Feira”: ignoro.\n- Outra voz com “Sexta-Feira”: respondo o que é comum.\n"
            "- O que pede confirmação: só com a sua voz, ou digitando na tela.\n\n"
            + (FRACO + " " if s["modo"] == "simples" else "") + AVISO,
            "Reconheço, senhor, mas " + ("de um jeito simples, que confunde vozes parecidas. " if s["modo"] == "simples" else "")
            + ("Não" if s["modo"] == "simples" else "não") + " serve de senha: uma gravação me engana.")


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    global _cadastro
    if len(pergunta) > 90 or _prova(sessao):
        return None
    if _recusada is not None and (r := _da_outra_conversa(_norm(pergunta), sessao)):
        return r
    if "voz" not in pergunta.lower():
        return None
    t = _norm(pergunta)
    if _APRENDE.match(t):
        return _comecar(sessao)
    if _ESTADO.match(t):
        return _estado()
    if _ESQUECE.match(t):
        if _dados() is None:
            return ("Não há voz guardada, senhor.",) * 2
        return extras.confirmar(sessao, "esquecer_voz", {}, "Apago o que aprendi da sua voz, senhor? Depois a escuta aceita qualquer pessoa.")
    if _cadastro is not None and "cadastro" in t and _CANCELA.match(t):
        _cadastro = None
        return ("Cancelei o cadastro da voz, senhor.",) * 2
    return None


@router.get("/estado", dependencies=[Depends(so_deste_pc)])
def estado() -> dict:
    return _situacao()


async def laco() -> None:
    """Carrega o modelo antes do primeiro "Sexta-Feira"."""
    if cadastrado():
        await asyncio.to_thread(vz.tipo)
