"""Aulas e reunioes: grava (ou recebe um arquivo), transcreve, resume e tira as tarefas.

    "grava essa aula de cálculo"      microfone do PC; "grava o som do computador" = o que esta tocando
    "para a gravação"                 transcreve e resume em segundo plano; a nota vai para Notas da Sexta-Feira
    "transcreve o áudio entrevista"   arquivo que ja esta nas pastas do Senhor
    "apaga a gravação"                depois do "sim"

So grava a pedido, com a tela avisando o tempo todo (frontend/extras/reunioes.js).
Som e texto nunca saem deste PC. As pecas ficam em extras/_reunioes.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from pathlib import Path

from fastapi import APIRouter

import extras
from extras._reunioes import gravador, trabalho
from extras._reunioes.gravador import BYTES_S, Gravador, SemFonte
from extras._reunioes.resumo import relogio
from services import ferramentas as fx
from services.ferramentas import Resultado, _norm, ferramenta

NOME = "reunioes"
PASSO = "Procurando o áudio"
router = APIRouter()
log = logging.getLogger("jarvis.reunioes")

LIMITE_MAX_S = 3 * 3600
AVISO = "Gravando. Avise quem estiver com o senhor."

_trava = threading.RLock()
_gravando: tuple[int, Gravador] | None = None       # (id do trabalho, gravador)
_escuta = None                                      # (escuta local, entregar original) enquanto grava


def ligado() -> bool:
    return os.getenv("JARVIS_REUNIOES", "1") != "0"


def limite_s() -> float:
    try:
        return min(LIMITE_MAX_S, max(60.0, 60 * float(os.getenv("JARVIS_REUNIOES_MAX_MIN", "").replace(",", ".") or 180)))
    except ValueError:
        return LIMITE_MAX_S


# ── O que o Senhor disse ─────────────────────────────────────────────────────

_ANTES = (r"(?:(?:ei |ok |oi )?(?:friday|jarvis)[ ,.:!]+)?(?:por favor,? )?(?:(?:voce )?(?:pode|consegue|poderia) |"
          r"(?:eu )?(?:quero|queria) que voce |(?:ja )?(?:comeca|comece) a |vai )?")
_DEPOIS = r"(?:,? (?:por favor|pra mim|para mim|agora|friday|senhora?))*"
_QUE = r"aula|reuniao|palestra|call|chamada|entrevista|apresentacao"
_PC = r"(?:computador|pc|notebook|micro|sistema)"
_GRAVAR = re.compile(
    rf"{_ANTES}grav(?:a|e|ar) (?:pra mim )?(?:"
    rf"(?:ess[ae]|est[ae]|[ao]|minha|nossa) (?P<que>{_QUE})(?P<pc> (?:que esta |que ta )?(?:n?d?o|pelo) {_PC})?(?: (?:de|do|da|com|sobre) (?P<titulo>.{{2,60}}?))?"
    rf"|(?:o )?(?:som|audio) (?P<fonte>d[oe] (?:meu )?{_PC}|do microfone|do ambiente|da sala|ambiente))"
    rf"(?:,? e (?:depois |ai |ja )?(?:me )?(?:resum|transcrev|anot|tir|faz|mand)\w*(?: .{{0,40}})?)?{_DEPOIS}")
_PARAR = re.compile(
    rf"{_ANTES}(?:(?:par[ae]r?|encerr[ae]r?|termin[ae]r?|finaliz[ae]r?) (?:a |essa |com a |de )?(?:gravacao|gravar)|(?:ja )?acab(?:ou|a) (?:a |de )(?:gravacao|gravar))"
    rf"(?: (?:d?ess[ae]|d?est[ae]|d?[ao])(?: (?:{_QUE}|audio|som)))?{_DEPOIS}")
_APAGAR = re.compile(
    rf"{_ANTES}(?:apag(?:a|ue|ar)|descart[ae]r?|cancel[ae]r?|exclu(?:i|a|ir)|delet[ae]r?|jog(?:a|ue) fora) (?:a |o audio d?a |essa |minha )?(?:ultima )?gravacao"
    rf"(?: d?(?:a|ess[ae]) (?:{_QUE}))?{_DEPOIS}")
_ANDAMENTO = re.compile(
    rf"{_ANTES}(?:(?:como (?:esta|ta|anda|vai)|quanto falta (?:pra|para)(?: terminar)?|(?:ja )?(?:terminou|acabou)|ficou pronta) (?:a |o )?"
    rf"(?:transcricao|gravacao|resumo d[ae] (?:{_QUE}))(?: d?(?:a|ess[ae]) (?:{_QUE}))?|(?:voce )?(?:ainda )?(?:esta|ta) (?:gravando|transcrevendo)){_DEPOIS}")
_CRIAR = re.compile(rf"{_ANTES}(?:cri[ae]r?|adicion[ae]r?|anot[ae]r?) as (?:\d+ )?tarefas d(?:a|ess[ae]) (?:ultima )?(?:{_QUE}|gravacao){_DEPOIS}")
_CONTINUAR = re.compile(rf"{_ANTES}(?:continu[ae]r?|retom[ae]r?|refaz|refaca|tent[ae]r?(?: de novo)?) a transcricao(?: de novo)?{_DEPOIS}")
_TRANSCREVER = re.compile(
    rf"{_ANTES}(?:(?P<so>transcrev[ae]r?)(?: e (?:me )?resum\w+)?|resum[aeior]+|faz(?:er)? a transcricao d(?=[oae])) (?:pra mim |para mim )?"
    rf"(?:(?:o|a|esse|essa|este|esta|meu|minha) )?(?P<ultimo>ultim[oa] )?(?P<que>audio|gravacao|video|arquivo|podcast|aula|reuniao|entrevista|palestra)?"
    rf"(?: (?:de audio|gravad[oa]))?(?: ?(?P<nome>.{{2,120}}?))?{_DEPOIS}")
_EXT = re.compile(r"\.(?:mp3|m4a|wav|ogg|oga|opus|flac|aac|wma|webm|amr|mp4|mkv|mov|avi|3gp)\b")
# "grava a reunião de amanhã às 10h": quer marcar, nao gravar
_MARCAR = re.compile(r"\b(?:amanha|hoje|segunda|terca|quarta|quinta|sexta|sabado|domingo|agenda|calendario|lembrete|semana|mes|dia \d|\d{1,2} ?h|\d{1,2}:\d\d|"
                     r"no (?:youtube|spotify)|video)\b")
_PERTO = re.compile(r"\bgrav|\btranscr|\bresum|\btarefas d")


def _limpo(pergunta: str) -> str:
    return _norm(pergunta).strip(" .,!?…")


def _titulo(m: re.Match, pergunta: str) -> str:
    """O titulo com os acentos que o Senhor usou."""
    n = len((m.group("titulo") or "").split())
    fim = len(m.string[m.end("titulo"):].split()) if n else 0
    ws = pergunta.strip(" .,!?…").split()
    t = " ".join(ws[len(ws) - n - fim:len(ws) - fim]) if n else ""
    return t[:1].upper() + t[1:]


# ── Na hora ──────────────────────────────────────────────────────────────────

def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    prova = (sessao or "").startswith("prova-")
    if not prova:
        trabalho.ultima_conversa = time.monotonic()
    if len(pergunta) > 200:
        return None
    t = _limpo(pergunta)
    if not _PERTO.search(t):
        return None
    if (m := _GRAVAR.fullmatch(t)) and not _MARCAR.search(m.group("titulo") or ""):
        if prova:
            return ("(simulado) gravaria o som.",) * 2
        pc = bool(m.group("pc")) or bool(re.search(_PC, m.group("fonte") or ""))
        que = m.group("que") or ""
        return comecar("aula" if que in ("aula", "palestra") else "reuniao", _titulo(m, pergunta),
                       "computador" if pc else "microfone", sessao)
    if prova:
        return None
    if _PARAR.fullmatch(t):
        return parar(sessao) if _gravando else None          # sem gravacao de som: pode ser a da tela
    if _APAGAR.fullmatch(t):
        return _pedir_para_apagar(sessao)
    if _ANDAMENTO.fullmatch(t):
        return andamento()
    if _CRIAR.fullmatch(t):
        return _oferecer(trabalho.ultimo("estado='pronto'"), sessao)
    if _CONTINUAR.fullmatch(t):
        return _continuar()
    return None


def _nome(t: dict) -> str:
    que = "aula" if t["tipo"] == "aula" else "reunião"
    return f"a {que} “{t['titulo']}”" if t["titulo"] else f"a {que}"


def comecar(tipo: str, titulo: str, fonte: str, sessao: str) -> tuple[str, str]:
    global _gravando
    with _trava:
        if _gravando:
            r = f"Já estou gravando há {relogio(_gravando[1].segundos)}, senhor. Diga “para a gravação” para terminar."
            return r, r
        limite = limite_s()
        precisa = int(limite * BYTES_S) + gravador.RESERVA
        if (tem := gravador.livre(trabalho.pasta())) < precisa:
            r = f"Falta espaço em disco para gravar, senhor: preciso de {precisa // 1_000_000} MB e há {tem // 1_000_000} MB livres."
            return r, r
        arquivo = trabalho.pasta() / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**6:06d}.pcm"
        g = Gravador(fonte, arquivo, limite, lambda motivo: _acabou_sozinha(motivo))
        try:
            g.comecar()
        except SemFonte as e:
            r = f"Não comecei a gravar, senhor: {e}."
            return r, r
        _gravando = (trabalho.novo(tipo, titulo, sessao, "gravando", arquivo), g)
        _so_ouvir_o_fim()
    de = "o som do computador" if fonte == "computador" else "pelo microfone do computador"
    log.info("[REUNIAO] gravando (%s)", fonte)
    return (f"{AVISO}\n\nEstou gravando {de}, por até {relogio(limite)}. Para terminar, diga “Sexta-Feira, para a gravação” ou toque em Parar na tela.", AVISO)


def _encerrar(motivo: str = "") -> tuple[int, float] | None:
    """Fecha o arquivo e manda transcrever. -> (id, segundos) ou None."""
    global _gravando
    with _trava:
        if not _gravando:
            return None
        tid, g = _gravando
        g.parar()
        _gravando = None
        _voltar_a_ouvir()
        if g.bytes < BYTES_S:
            trabalho.apagar(tid)
            return tid, 0.0
        avisos = [_MOTIVOS[motivo][1]] if motivo in _MOTIVOS else []
        trabalho.mudar(tid, "gravando", estado="transcrevendo", bytes=g.bytes, avisos=avisos)
    trabalho.acordar()
    return tid, g.segundos


def parar(sessao: str = "") -> tuple[str, str]:
    r = _encerrar()
    if not r:
        return ("Não estou gravando nada, senhor.",) * 2
    tid, s = r
    if not s:
        return ("Parei, mas não chegou nem um segundo de som. Não guardei nada, senhor.",) * 2
    if sessao:
        trabalho.mudar(tid, sessao=sessao)                   # o "sim" das tarefas vem de quem parou
    return (f"Gravação encerrada: {relogio(s)}. Estou transcrevendo em segundo plano e aviso quando o resumo ficar pronto.",
            "Parei de gravar, senhor. Aviso quando o resumo ficar pronto.")


_MOTIVOS = {
    "limite": ("Cheguei ao limite de tempo e parei de gravar, senhor.", "A gravação parou no limite de tempo."),
    "disco": ("Parei de gravar, senhor: o disco está quase cheio.", "A gravação parou porque o disco estava quase cheio."),
    "sem_som": ("Parei de gravar, senhor: o microfone deixou de mandar som.", "A gravação parou porque o microfone deixou de mandar som."),
    "fonte": ("Parei de gravar, senhor: perdi o som do computador.", "A gravação parou porque o som do computador foi interrompido."),
}


def _acabou_sozinha(motivo: str) -> None:
    r = _encerrar(motivo)
    if r:
        extras.avisar(_MOTIVOS[motivo][0] + (" Vou transcrever o que gravei." if r[1] else ""))


# ── A escuta do "Sexta-Feira" durante a gravacao ──────────────────────────────────

def _liberado(cmd: str) -> bool:
    """O que vale por voz no meio da aula: parar, apagar, e o sim ou nao de apagar."""
    from services import agir
    t = _limpo(cmd)
    if _PARAR.fullmatch(t) or _APAGAR.fullmatch(t) or _ANDAMENTO.fullmatch(t):
        return True
    esperando = any(n == "apagar_gravacao" for p in agir._pendentes.values() if time.time() < p["ate"] for n, _ in p["chamadas"])
    return esperando and bool(agir._SIM.match(t) or agir._NAO.match(t))


def _so_ouvir_o_fim() -> None:
    global _escuta
    from voice_v2.escuta_local import instancia
    inst = instancia()
    if inst is None:
        return
    original = inst.entregar

    async def filtrado(cmd: str):
        if _liberado(cmd):
            await original(cmd)
        else:
            log.info("[REUNIAO] fala da aula com o nome dela, ignorada")
    inst.entregar = filtrado
    _escuta = (inst, original)


def _voltar_a_ouvir() -> None:
    global _escuta
    if _escuta:
        _escuta[0].entregar = _escuta[1]
        _escuta = None


# ── Andamento, apagar, continuar ─────────────────────────────────────────────

_ESTADOS = {"importando": "Abrindo o áudio", "transcrevendo": "Transcrevendo", "resumindo": "Resumindo"}


def andamento() -> tuple[str, str]:
    li = []
    if _gravando:
        li.append(f"Gravando há {relogio(_gravando[1].segundos)}.")
    for t in trabalho.abertos():
        espera = " Tentei e falhou; tento de novo em alguns minutos." if t["tentar_em"] > time.time() else ""
        li.append(f"{_ESTADOS[t['estado']]} {_nome(t)}: {trabalho.porcento(t)}%.{espera}")
    if not li:
        u = trabalho.ultimo()
        li = [{"pronto": f"Já terminei {_nome(u)}. A nota está em {u['nota']}.",
               "erro": f"A transcrição d{_nome(u)} falhou: {u['erro']}.",
               "vazio": "Não entendi nenhuma fala na última gravação."}[u["estado"]] if u else "Não há gravação nem transcrição em andamento, senhor."]
    r = "\n".join(li)
    return r, r if len(r) < 200 else li[0]


def _alvo_de_apagar() -> dict | None:
    """A gravacao aberta; senao a ultima que ainda tem audio ou trabalho."""
    if _gravando:
        return trabalho.um(_gravando[0])
    return next((t for t in trabalho._ler("estado NOT IN ('apagado') ORDER BY id DESC LIMIT 20")
                 if t["estado"] in trabalho.ABERTOS or Path(t["arquivo"]).exists()), None)


def _pedir_para_apagar(sessao: str) -> tuple[str, str]:
    t = _alvo_de_apagar()
    if not t:
        return ("Não há gravação guardada, senhor. O áudio é apagado depois da transcrição; as notas continuam nas suas anotações.",
                "Não há gravação guardada, senhor.")
    oque = f"a gravação em andamento, de {relogio(_gravando[1].segundos)}" if _gravando else (
        f"o áudio d{_nome(t)}, de {relogio(t['bytes'] / BYTES_S)}" if t["estado"] in ("pronto", "vazio", "erro")
        else f"{_nome(t)}, que estou transcrevendo")
    return extras.confirmar(sessao, "apagar_gravacao", {"id": t["id"]}, f"Apago {oque}? Não dá para desfazer.")


@ferramenta("apagar_gravacao", "Apaga a gravação de aula ou reunião e cancela a transcrição.", {"id": {"type": "integer"}},
            acao=True, rotulo="Apagando a gravação", confirma=True, disponivel=lambda: _alvo_de_apagar() is not None,
            quando=r"\b(?:apag|descart|delet|exclu)\w* .{0,20}\bgravac(?:ao|oes)\b")
def apagar_gravacao(id: int | None = None) -> Resultado:
    global _gravando
    t = trabalho.um(int(id)) if id else _alvo_de_apagar()
    if not t:
        return Resultado(False, "Não achei a gravação, senhor.")
    with _trava:
        if _gravando and _gravando[0] == t["id"]:
            _gravando[1].parar()
            _gravando = None
            _voltar_a_ouvir()
    trabalho.apagar(t["id"])
    if Path(t["arquivo"]).exists():
        return Resultado(False, "Não consegui apagar o arquivo da gravação, senhor.")
    return Resultado(True, "Gravação apagada, senhor." + (" A nota continua nas suas anotações." if t["estado"] == "pronto" else ""))


def _continuar() -> tuple[str, str]:
    t = trabalho.ultimo("estado='erro'")
    if t and (t["feito"] or t["bytes"]) and Path(t["arquivo"]).exists():
        trabalho.mudar(t["id"], "erro", estado="transcrevendo", falhas=0, tentar_em=0, erro="")
    elif (espera := trabalho.abertos()):
        for t in espera:
            trabalho.mudar(t["id"], tentar_em=0)
    else:
        return ("Não há transcrição parada, senhor.",) * 2
    trabalho.acordar()
    return ("Retomei a transcrição, senhor. Aviso quando terminar.",) * 2


# ── Pronto: avisar e oferecer as tarefas ─────────────────────────────────────

def _n_tarefas(n: int) -> str:
    return "1 tarefa" if n == 1 else f"{n} tarefas"


def _pergunta(t: dict) -> str:
    n = len(t["tarefas"])
    return "Quer que eu crie a tarefa?" if n == 1 else f"Quer que eu crie as {_n_tarefas(n)}?"


def _oferecer(t: dict | None, sessao: str) -> tuple[str, str]:
    if not t:
        return ("Ainda não tenho nenhuma aula ou reunião resumida, senhor.",) * 2
    if not t["tarefas"]:
        return (f"Não achei tarefas n{_nome(t)}, senhor.",) * 2
    q = _pergunta(t)
    _, fala = extras.confirmar(sessao, "criar_tarefas", {"itens": t["tarefas"]}, q)
    return "\n".join(f"- {x}" for x in t["tarefas"]) + f"\n\n{q}", fala


def anunciar(t: dict) -> None:
    from services import agir
    msg = f"Terminei {_nome(t)}, senhor. O resumo está nas suas anotações."
    if any(a.startswith("Sem resumo") for a in t["avisos"]):
        msg = f"Transcrevi {_nome(t)}, senhor, mas sem resumo: o modelo local não respondeu. A nota está nas suas anotações."
    if t["tarefas"] and fx.CATALOGO["criar_tarefas"].disponivel():
        msg += f" Achei {_n_tarefas(len(t['tarefas']))}. "
        pendente = agir._pendentes.get(t["sessao"])
        if pendente and time.time() < pendente["ate"]:       # o proximo "sim" e de outra pergunta
            msg += "Diga “cria as tarefas da reunião” quando quiser."
        else:
            extras.confirmar(t["sessao"], "criar_tarefas", {"itens": t["tarefas"]}, "")
            msg += _pergunta(t)
    extras.avisar(msg)


# ── Arquivo que ja existe ────────────────────────────────────────────────────

def _pedido_de_arquivo(pergunta: str) -> re.Match | None:
    t = _limpo(pergunta)
    m = _TRANSCREVER.fullmatch(t) if len(t) < 200 and _PERTO.search(t) else None
    if not m or re.search(r"https?:|www\.|youtube|whatsapp", t):
        return None
    if _EXT.search(t):
        return m
    # sem a extensao, so "áudio"/"gravação"; "transcreve" tambem aceita vídeo, aula...
    return m if m.group("que") in ("audio", "gravacao") or (m.group("so") and m.group("que")) else None


def serve(pergunta: str, sessao: str) -> bool:
    return _pedido_de_arquivo(pergunta) is not None


def _achar_audios(nome: str) -> list[Path]:
    termos = [w for w in re.split(r"[\s_.\-“”\"']+", _norm(nome)) if w and w not in ("o", "a", "de", "do", "da", "chamado", "chamada", "nome", "com")]
    achados, vistos = [], 0
    for raiz in fx.pastas():
        for d, subs, arqs in os.walk(raiz):
            subs[:] = [s for s in subs if not s.startswith(".") and s not in fx._IGNORAR]
            vistos += len(arqs)
            achados += [p for a in arqs if Path(a).suffix.lower() in trabalho.AUDIO and all(w in _norm(a) for w in termos)
                        and fx._permitido(p := Path(d) / a)]
            if vistos > fx.MAX_VARRER:
                break
    return sorted(dict.fromkeys(achados), key=lambda p: -p.stat().st_mtime)


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    m = _pedido_de_arquivo(pergunta)
    if not m:
        return None
    nome = m.group("nome") or ""
    if not nome and not m.group("ultimo"):
        return ("Qual áudio, senhor? Diga o nome do arquivo ou “transcreve o último áudio”.",) * 2
    achados = _achar_audios("" if m.group("ultimo") else nome)
    if not achados:
        r = f"Não achei áudio com “{nome}” nas pastas do senhor." if nome else "Não achei nenhum áudio nas pastas do senhor."
        return r, r
    exatos = [p for p in achados if _norm(nome) in (_norm(p.name), _norm(p.stem))]
    if len(achados) > 1 and not m.group("ultimo") and len(exatos) != 1:
        return (f"Achei {len(achados)} áudios:\n" + "\n".join(f"- {p.name}" for p in achados[:6]) + "\n\nQual deles, senhor?",
                f"Achei {len(achados)} áudios com esse nome. Qual deles, senhor?")
    p = exatos[0] if len(exatos) == 1 else achados[0]
    if (sessao or "").startswith("prova-"):
        return (f"(simulado) transcreveria {p.name}.",) * 2
    if gravador.livre(trabalho.pasta()) < int(limite_s() * BYTES_S) + gravador.RESERVA:
        return ("Falta espaço em disco para transcrever, senhor.",) * 2
    tipo = "aula" if re.search(r"\b(?:aula|palestra)\b", _norm(f"{p.stem.replace('_', ' ').replace('-', ' ')} {m.group('que') or ''}")) else "reuniao"
    destino = trabalho.pasta() / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**6:06d}.pcm"
    trabalho.novo(tipo, re.sub(r"[_\-]+", " ", p.stem).strip(), sessao, "importando", destino, origem=str(p))
    trabalho.acordar()
    return (f"Estou transcrevendo {p.name} em segundo plano. Aviso quando o resumo ficar pronto; o arquivo original não muda.",
            "Estou transcrevendo, senhor. Aviso quando o resumo ficar pronto.")


# ── Tela e laco ──────────────────────────────────────────────────────────────
# Sem so_deste_pc: o iPhone tambem precisa ver que o PC grava e poder parar.

@router.get("/estado")
def estado() -> dict:
    atual = _gravando
    t = trabalho.um(atual[0]) if atual else None
    return {"gravando": {"id": t["id"], "tipo": t["tipo"], "titulo": t["titulo"], "fonte": atual[1].fonte,
                         "segundos": round(atual[1].segundos, 1), "limite": atual[1].limite_s} if t else None,
            "trabalhos": [{"id": x["id"], "titulo": x["titulo"], "etapa": _ESTADOS[x["estado"]], "porcento": trabalho.porcento(x)}
                          for x in trabalho.abertos()]}


@router.post("/parar")
def rota_parar() -> dict:
    card, fala = parar()
    return {"card": card, "fala": fala}


async def laco() -> None:
    """Retoma o que um reinicio cortou e tenta de novo o que falhou."""
    salvas = await asyncio.to_thread(trabalho.retomar_interrompidas)
    await asyncio.sleep(60)                                  # o modelo de conversa sobe para a GPU antes do Whisper
    for s in salvas:
        extras.avisar(f"A gravação foi interrompida quando eu reiniciei, senhor. Salvei {relogio(s)} e vou transcrever.")
    while True:
        if await asyncio.to_thread(trabalho.abertos):
            trabalho.acordar()
        await asyncio.sleep(30)
