"""Que modelo faz cada tarefa, e de quem e a vez na GPU.

    from ai import modelos
    modelos.modelo_para("codigo")             conversa | codigo | visao | rapido

    with modelos.pesado("visao", "olhando a tela") as modelo:       # troca, trava e devolve a GPU
        extras.local([{"role": "user", "content": "...", "images": [b64]}], modelo=modelo, tempo=120)

    with modelos.pesado("codigo", "montando o site", longa=True) as modelo:   # minutos
        with modelos.passo():                 # uma geracao; entre dois passos a conversa entra
            ...

Nos 6 GB cabe um modelo de ~4,7 GB por vez e trocar custa de 5 a 15 s. Por isso:
uma tarefa pesada por vez, a conversa passa na frente entre os passos, e no fim o
modelo de conversa volta sozinho. Toda espera tem limite: vencido, quem pediu
recebe `ModeloIndisponivel` (o texto dela e a frase pronta para o Senhor) ou, na
conversa, segue assim mesmo e o Ollama poe na fila dele.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator
from urllib.parse import urlparse

import requests

log = logging.getLogger("jarvis.modelos")

TAREFAS = {"conversa": "conversa", "codigo": "código", "visao": "imagem", "rapido": "respostas rápidas"}


class ModeloIndisponivel(RuntimeError):
    """Nao da para usar o modelo pedido; o texto e a frase para o Senhor."""


class SemModelo(ModeloIndisponivel):
    """Nenhum modelo instalado faz essa tarefa."""


class GpuOcupada(ModeloIndisponivel):
    """Outra tarefa pesada segurou a GPU alem do tempo de espera."""


# ── O que esta instalado ─────────────────────────────────────────────────────

VALIDADE_S = 60
_cache: dict = {"lista": None, "em": 0.0}


def anotar(lista: list[dict]) -> None:
    """Guarda o `models` de um /api/tags que alguem ja buscou."""
    _cache.update(lista=[{"nome": str(m.get("name") or m.get("model")), "gb": (m.get("size") or 0) / 1e9,
                          "familias": (m.get("details") or {}).get("families") or [],
                          "fora": bool(m.get("remote_host")) or str(m.get("name")).lower().endswith("cloud")} for m in lista],
                  em=time.monotonic())


def conhecidos() -> list[dict] | None:
    """A ultima lista, sem rede. None = o Ollama ainda nao respondeu nenhuma vez."""
    return _cache["lista"]


def instalados() -> list[dict] | None:
    """[{"nome", "gb", "familias", "fora"}] (fora = roda na nuvem). Ollama fora do ar: a ultima lista conhecida, ou None."""
    if _cache["em"] and time.monotonic() - _cache["em"] < VALIDADE_S:
        return _cache["lista"]
    from ai.client import ollama_url
    try:
        r = requests.get(f"{ollama_url()}/api/tags", timeout=(1, 3))
        r.raise_for_status()
        anotar(r.json().get("models") or [])
    except Exception as e:
        log.debug("[MODELOS] /api/tags: %s", e)
        _cache["em"] = time.monotonic() - VALIDADE_S + 10      # fora do ar: so pergunta de novo em 10 s
    return _cache["lista"]


def _completo(nome: str) -> str:
    return nome if ":" in nome.rsplit("/", 1)[-1] else nome + ":latest"      # como o Ollama entende


def _tem(nome: str, lista: list[dict]) -> bool:
    return any(_completo(m["nome"]) == _completo(nome) for m in lista)


# ── A escolha ────────────────────────────────────────────────────────────────

# O que instalar quando falta, e o tamanho do download.
IDEAL = {"codigo": ("qwen2.5-coder:7b", "4,7 GB"), "visao": ("qwen2.5vl:3b", "3,2 GB")}
FORCAR = {"conversa": "JARVIS_MODEL", "codigo": "JARVIS_MODEL_CODIGO", "visao": "JARVIS_MODEL_VISAO",
          "rapido": "JARVIS_MODEL_RAPIDO"}
# Do melhor para o pior em portugues, entre os que existem no Ollama.
_ORDEM = {
    "codigo": (r"qwen2\.5-coder", r"qwen3-coder", r"devstral|codestral", r"deepseek-coder", r"codegemma", r"codellama", r"coder"),
    "visao": (r"qwen[\d.]+-?vl", r"gemma3(?!n|.*(?:270m|1b))", r"mistral-small3", r"minicpm-v", r"llama[\d.]+-vision", r"llava", r"vision", r"moondream"),
}
_EMBEDDING = re.compile(r"embed|bge-|minilm|e5-|gte-", re.I)
_FAMILIA_VISAO = {"clip", "mllama", "qwen25vl", "qwen3vl"}
MIN_CODIGO_GB = 2.5


def _forcado(tarefa: str) -> str:
    antigo = os.getenv("JARVIS_MODELO_VISAO", "") if tarefa == "visao" else ""       # nome antigo da mesma variavel
    return os.getenv(FORCAR[tarefa], "").strip() or antigo.strip()


def _cabe(m: dict) -> bool:
    try:
        gpu = float(os.getenv("JARVIS_GPU_GB", "").strip().replace(",", ".") or 6)
    except ValueError:
        gpu = 6
    return m["gb"] <= gpu - 0.9      # contexto + Whisper


def _nota(m: dict, tarefa: str) -> int | None:
    """Posicao na ordem de preferencia (0 = melhor); None = nao faz essa tarefa."""
    nome = m["nome"].lower()
    if _EMBEDDING.search(nome):
        return None
    if tarefa == "codigo" and m["gb"] and (m["gb"] < MIN_CODIGO_GB or not _cabe(m)):
        return None                      # pequeno escreve pior e grande roda na CPU: melhor o de conversa
    for i, padrao in enumerate(_ORDEM[tarefa]):
        if re.search(padrao, nome):
            return i
    return len(_ORDEM[tarefa]) if tarefa == "visao" and _FAMILIA_VISAO & set(m["familias"]) else None


def _melhor(tarefa: str, lista: list[dict]) -> str:
    """O melhor instalado para codigo ou imagem; "" = nenhum serve."""
    notas = [(not _cabe(m), n, -m["gb"], m["nome"]) for m in lista if (n := _nota(m, tarefa)) is not None]
    return min(notas)[-1] if notas else ""


def _reserva_conversa(padrao: str) -> str:
    """O modelo de conversa configurado, ou o melhor instalado se ele nao existe no
    Ollama. Sem rede enquanto esta tudo certo: usa a lista que a partida ja buscou."""
    lista = conhecidos()
    if lista is None or _tem(padrao, lista):
        return padrao
    lista = instalados() or []           # faltou: confere se instalaram nesse meio-tempo
    if _tem(padrao, lista):
        return padrao
    comuns = [m for m in lista if not _EMBEDDING.search(m["nome"])]
    gerais = [m for m in comuns if _nota(m, "codigo") is None and _nota(m, "visao") is None] or comuns
    if not gerais:
        return padrao
    outro = min(gerais, key=lambda m: (not _cabe(m), -m["gb"]))["nome"]
    if _cache.get("avisei") != (padrao, outro):
        _cache["avisei"] = (padrao, outro)
        log.warning("[MODELOS] %s nao esta no Ollama; conversando com %s. Para instalar: ollama pull %s",
                    padrao, outro, padrao)
    return outro


def modelo_para(tarefa: str) -> str:
    """O modelo instalado para `tarefa`. Levanta SemModelo so para imagem: o de
    conversa nao enxerga e inventaria o que esta na foto."""
    from ai.client import modelo_conversa
    if tarefa not in TAREFAS:
        raise ValueError(f"tarefa desconhecida: {tarefa}")
    forcado = _forcado(tarefa)
    if tarefa == "conversa" or (tarefa == "rapido" and not forcado):
        return modelo_conversa()         # rapido = o que ja esta na GPU: trocar custa mais que responder
    lista = instalados()
    if lista is None:                    # sem Ollama nao da para conferir: a chamada dira o erro
        return forcado or IDEAL[tarefa][0]
    if forcado and _tem(forcado, lista):
        return forcado
    if tarefa == "rapido":
        return modelo_conversa()
    if tarefa == "visao" and any(m["nome"] == modelo_conversa() and _nota(m, "visao") is not None for m in lista):
        return modelo_conversa()
    if (nome := _melhor(tarefa, lista)):
        return nome
    if tarefa == "visao":
        raise SemModelo(f"Não tenho um modelo que enxerga imagens, senhor. Para instalar: {como_instalar('visao')}")
    return modelo_conversa()


def daqui(modelo: str) -> bool:
    """O modelo roda neste PC? O Ollama pode apontar para outra maquina, e os "-cloud" rodam fora."""
    from ai.client import ollama_url
    return urlparse(ollama_url()).hostname in ("127.0.0.1", "localhost", "::1") and not modelo.lower().endswith("cloud")


def visao_local() -> str:
    """O modelo que enxerga imagens SEM elas sairem deste PC, ou "". A tela e os
    arquivos do Senhor so vao para ele."""
    lista = [m for m in instalados() or [] if not m["fora"] and daqui(m["nome"])]
    if (forcado := _forcado("visao")):
        return next((m["nome"] for m in lista if _completo(m["nome"]) == _completo(forcado)), "")
    return _melhor("visao", lista)


def como_instalar(tarefa: str) -> str:
    """O comando que falta para `tarefa` ter o modelo dela; "" = nao falta nada (ou nao
    da para saber). A Sexta-Feira nunca baixa sozinha: sao gigabytes."""
    from ai.client import padrao_conversa
    lista = instalados()
    forcado = _forcado(tarefa) or (padrao_conversa() if tarefa == "conversa" else "")
    if lista is None or (forcado and _tem(forcado, lista)):
        return ""
    if forcado:
        return f"ollama pull {forcado}"
    if tarefa not in IDEAL or _melhor(tarefa, lista):
        return ""
    return "ollama pull {} ({})".format(*IDEAL[tarefa])


# ── Escolha do Senhor para a sessao ("usa o modelo de codigo") ───────────────

ESCOLHA_S = 1800
_escolha: dict | None = None     # sessao, tarefa, modelo, ate
_sessao = ""                     # de quem e a mensagem da vez


def conversa_agora(padrao: str) -> str:
    """O modelo da conversa neste momento (ai.client.modelo_conversa chama aqui)."""
    e = _escolha
    return e["modelo"] if e and _vale(e, _sessao) else _reserva_conversa(padrao)


def _vale(e: dict, sessao: str) -> bool:
    return e["sessao"] == sessao and time.monotonic() < e["ate"]


def escolhida(sessao: str) -> str:
    """A tarefa cujo modelo o Senhor escolheu para esta sessao; "" = o normal."""
    e = _escolha
    return e["tarefa"] if e and _vale(e, sessao) else ""


def escolher(sessao: str, tarefa: str) -> str:
    """A partir de agora esta sessao conversa com o modelo de `tarefa`; "conversa" volta
    ao normal. Vence apos 30 min sem uso. A troca comeca ja, em segundo plano."""
    global _escolha, _sessao
    novo = None if tarefa == "conversa" else {
        "sessao": sessao, "tarefa": tarefa, "modelo": modelo_para(tarefa), "ate": time.monotonic() + ESCOLHA_S}
    with _acompanha_troca():
        _escolha, _sessao = novo, sessao
    from ai.client import modelo_conversa
    return modelo_conversa()


def sessao_da_vez(sessao: str) -> None:
    """Chamado a cada mensagem: outra sessao (o celular) segue com o modelo normal."""
    global _sessao
    e = _escolha
    if not e:
        _sessao = sessao
        return
    with _acompanha_troca():
        if _vale(e, sessao):
            e["ate"] = time.monotonic() + ESCOLHA_S
        _sessao = sessao


def expirar() -> None:
    """Sessao esquecida no modelo de codigo volta ao normal."""
    global _escolha
    e = _escolha
    if e and time.monotonic() >= e["ate"]:
        _escolha = None
        from ai.client import modelo_conversa
        if e["modelo"] != modelo_conversa():
            _em_segundo_plano(e["modelo"])


@contextmanager
def _acompanha_troca() -> Iterator[None]:
    from ai.client import modelo_conversa
    antes = modelo_conversa()
    yield
    if modelo_conversa() != antes:
        _em_segundo_plano(antes)


def _em_segundo_plano(sai: str) -> None:
    def trocar():
        try:
            _entrar({"tarefa": "conversa", "modelo": "", "oque": "trocando o modelo da conversa"}, 600)
        except GpuOcupada:
            return                       # quem esta na GPU recarrega o de conversa quando acabar
        _devolver(sai)
    threading.Thread(target=trocar, name="modelos-troca", daemon=True).start()


# ── A vez na GPU ─────────────────────────────────────────────────────────────

CONVERSA_ESPERA_S = 90       # a conversa espera no maximo isto por um passo pesado
CEDE_S = 45                  # e o trabalho pesado, no maximo isto pela conversa

_cond = threading.Condition()
_dono: dict | None = None    # tarefa pesada da vez: tarefa, modelo, oque, thread
_passo = False               # a GPU esta gerando (ou trocando de modelo) para ela
_esperando = _falando = 0    # conversas na fila e em andamento
_entrou_conversa = False     # o modelo de conversa pode ter voltado a GPU no meio


def _sou_dono() -> bool:
    return bool(_dono) and _dono["thread"] == threading.get_ident()


def em_andamento() -> str:
    """O que a tarefa pesada esta fazendo ("montando o site"); "" = GPU livre."""
    d = _dono
    return d["oque"] if d else ""


def na_gpu_agora() -> str:
    """O modelo da tarefa pesada em andamento; "" = nenhuma."""
    d = _dono
    return d["modelo"] if d else ""


def conversa_espera() -> bool:
    """Uma pergunta feita agora esperaria?"""
    return _passo and not _sou_dono()


@contextmanager
def conversa(modelo: str | None = None) -> Iterator[None]:
    """Em volta de um pedido ao modelo de conversa: espera o passo pesado acabar e
    segura o proximo. Pedido com outro modelo e da tarefa pesada: passa direto."""
    global _esperando, _falando, _entrou_conversa
    from ai.client import modelo_conversa
    if _sou_dono() or (modelo and modelo != modelo_conversa()):
        yield
        return
    with _cond:
        _esperando += 1
        try:
            if not _cond.wait_for(lambda: not _passo, CONVERSA_ESPERA_S):
                log.warning("[MODELOS] conversa esperou %d s pela GPU; segue assim mesmo", CONVERSA_ESPERA_S)
        finally:
            _esperando -= 1
        _falando += 1
        _entrou_conversa = True
    try:
        yield
    finally:
        with _cond:
            _falando -= 1
            _cond.notify_all()


def _tomar_o_passo() -> None:
    """Com _cond na mao. Quem esta conversando termina antes, ate CEDE_S."""
    global _passo
    if _passo:                           # ja e nosso: quem espera so entra quando soltarmos
        return
    _cond.wait_for(lambda: not (_esperando or _falando), CEDE_S)
    _passo = True


def _soltar_o_passo() -> None:
    global _passo
    with _cond:
        _passo = False
        _cond.notify_all()


@contextmanager
def passo() -> Iterator[None]:
    """Uma geracao dentro de `pesado(..., longa=True)`. Fora dele nao faz nada."""
    global _entrou_conversa
    if not _sou_dono() or _passo:
        yield
        return
    with _cond:
        _tomar_o_passo()
        voltou, _entrou_conversa = _entrou_conversa, False
    try:
        from ai.client import modelo_conversa
        if voltou and _dono["modelo"] != modelo_conversa():
            _tirar(modelo_conversa())
        yield
    finally:
        _soltar_o_passo()


def _entrar(quem: dict, espera: float) -> None:
    global _dono, _entrou_conversa
    with _cond:
        if not _cond.wait_for(lambda: _dono is None, espera):
            raise GpuOcupada(f"A placa de vídeo está ocupada, senhor: ainda estou {_dono['oque']}. "
                             "Peça de novo quando eu terminar.")
        _dono = {**quem, "thread": threading.get_ident()}
        _tomar_o_passo()
        _entrou_conversa = False


def _sair() -> None:
    global _dono
    with _cond:
        _dono = None
    _soltar_o_passo()


@contextmanager
def pesado(tarefa: str, oque: str = "", *, espera: float = 60, longa: bool = False,
           modelo: str | None = None, aviso: Callable[[str], object] | None = None) -> Iterator[str]:
    """Uma tarefa por vez na GPU, com o modelo certo carregavel; devolve o nome dele.

    oque     gerundio que a Sexta-Feira diz a quem esperar ("montando o site")
    espera   segundos na fila antes de desistir com GpuOcupada
    longa    minutos de trabalho: libera a GPU inteira (Whisper na CPU) e deixa a
             conversa entrar entre um passo() e outro
    aviso    recebe uma frase quando a troca de modelo vai demorar
    """
    from ai.client import modelo_conversa
    nome = modelo or modelo_para(tarefa)
    if _sou_dono():                      # tarefa dentro de tarefa: na mesma thread a fila travaria
        if nome != _dono["modelo"]:
            raise GpuOcupada(f"Preciso terminar antes, senhor: ainda estou {_dono['oque']}.")
        yield nome
        return
    _entrar({"tarefa": tarefa, "modelo": nome, "oque": oque or f"usando o modelo de {TAREFAS.get(tarefa, tarefa)}"}, espera)
    troca = nome != modelo_conversa()
    try:
        if troca:
            if aviso:
                aviso(frase_troca(tarefa))
            _tirar(modelo_conversa())
        if longa:
            _whisper_na_cpu()
            _soltar_o_passo()
        yield nome
    finally:
        if troca or longa:
            _voltar(nome)
        else:
            _sair()


def frase_troca(tarefa: str) -> str:
    return f"Trocando para o modelo de {TAREFAS.get(tarefa, tarefa)}, uns 10 segundos"


def _voltar(sai: str) -> None:
    """Recarrega o modelo de conversa sem segurar a resposta. A vez so e solta depois:
    outra tarefa pesada no meio da carga dividiria a GPU."""
    with _cond:
        _dono["thread"] = None
        _dono["oque"] = "voltando ao modelo de conversa"
    try:
        threading.Thread(target=_devolver, args=(sai,), name="modelos-volta", daemon=True).start()
    except RuntimeError:                 # interpretador fechando
        _sair()


def _devolver(sai: str) -> None:
    try:
        with _cond:
            _tomar_o_passo()
        _recarregar_conversa(sai)
    except Exception as e:
        log.warning("[MODELOS] nao recarreguei o modelo de conversa: %s", e)
    finally:
        _sair()


# ── Ollama e Whisper ─────────────────────────────────────────────────────────

def _tirar(nome: str) -> None:
    """Descarrega e espera sair da VRAM: carregar por cima joga parte na CPU."""
    from ai.client import ollama_url
    try:
        requests.post(f"{ollama_url()}/api/generate", json={"model": nome, "keep_alive": 0}, timeout=(3, 30))
        for _ in range(20):
            ps = requests.get(f"{ollama_url()}/api/ps", timeout=(1, 5)).json().get("models") or []
            if not any(_completo(str(m.get("name", ""))) == _completo(nome) for m in ps):
                return
            time.sleep(0.5)
    except Exception as e:
        log.debug("[MODELOS] descarregar %s: %s", nome, e)


def _whisper_na_cpu() -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    try:
        from voice_v2.stt_precise import whisper_na_cpu
        whisper_na_cpu()
    except Exception as e:
        log.warning("[MODELOS] Whisper continuou na GPU: %s", e)


def _recarregar_conversa(sai: str) -> None:
    from ai.client import carregar_modelo_sync, modelo_conversa

    def carregar():
        if sai != modelo_conversa():
            _tirar(sai)
        carregar_modelo_sync()
    stt = sys.modules.get("voice_v2.stt_precise")
    if stt and os.getenv("JARVIS_NO_DESKTOP") != "1" and (stt._modelo is not None or stt._so_cpu):
        stt.llm_antes_do_whisper(carregar)
    else:                                # voz desligada: nao ha Whisper para tirar da GPU
        carregar()
