"""
Servico de LLM: escolhe o provedor e prepara a conversa.

Roteamento (JARVIS_CEREBRO, ver extras/_cerebro.py):
  perguntar (padrao) -> tudo local; o modelo grande so por perguntar_ao_grande(),
                        depois do "sim" do Senhor (extras/cerebro_hibrido.py)
  local              -> tudo local, sempre
  auto               -> pergunta dificil da conversa vai ao modelo grande
  force_local=True   -> Ollama em qualquer modo
  force_api=True     -> em auto, dispensa a nota de dificuldade. NAO e permissao.

Para fora vai so um Envio (a pergunta). Tarefa de agente, documento ou JSON
depende de um prompt que nao sai do PC, entao fica sempre no modelo local.

  interno=True      -> chamada de maquina (JSON de intencao, roteador, agentes,
                       planejador, geracao de codigo): vai ao modelo como veio,
                       sem persona e sem compactacao. Falha levanta LLMIndisponivel.
  interno=False     -> conversa com o Senhor: entra a persona (a curta no modelo
                       local). Falha devolve o aviso "Sexta-Feira offline".

As duas chaves sao opcionais; sem elas tudo roda local.
"""

from __future__ import annotations

import logging
import math
import os
import re
from enum import Enum
from functools import lru_cache

import httpx

from ai.client import OllamaErro, OllamaIndisponivel, get_ai_client, is_ollama_available
from config import get_config
from core.jarvis_persona import inject_system_persona
from extras import _cerebro as cerebro
from extras._cerebro import Envio, SemGrande

log = logging.getLogger(__name__)

_config = get_config()
OPENAI_MODEL = _config.openai_model
CLAUDE_MODEL = _config.claude_model

_OPENAI_KEY = _config.openai_api_key
_ANTHROPIC_KEY = _config.anthropic_api_key

COMPLEX_THRESHOLD = float(os.getenv("COMPLEX_THRESHOLD", "0.45"))
API_TIMEOUT = int(os.getenv("LLM_API_TIMEOUT", "45"))
USE_FINE_TUNED_MODEL = os.getenv("JARVIS_USE_FINE_TUNED_MODEL", "0").lower() in {"1", "true", "yes"}
OPENAI_API_URL = os.getenv("OPENAI_API_URL", "https://api.openai.com/v1/chat/completions")


class LLMIndisponivel(RuntimeError):
    """Nenhum provedor respondeu (chamada interna)."""


def mensagem_offline() -> str:
    return (f"Sexta-Feira offline - Ollama nao responde em {_config.ollama_url}. "
            "Verifique se o servico esta rodando e se JARVIS_OLLAMA_URL esta correto.")


# Quem respondeu a ultima chamada ("ollama:qwen3:8b", "claude:...", ...).
# O caderno (services/caderno.py) guarda isso: respostas do Claude ficam fora
# do treino do modelo proprio (termos de uso). Um usuario so, uma conversa por
# vez: um valor global basta.
_ultima_origem = ""


def _origem(valor: str) -> None:
    global _ultima_origem
    _ultima_origem = valor


def ultima_origem() -> str:
    return _ultima_origem


def _origem_local() -> None:
    _origem("ollama:" + get_ai_client().model)


# ── Complexidade (so decide quando ha chave de API) ───────────────────────────

class ComplexityLevel(str, Enum):
    SIMPLE = "simple"
    MEDIUM = "medium"
    COMPLEX = "complex"


_COMPLEX_SIGNALS: list[tuple[str, float]] = [
    (r"\b(design|architect|compare|trade[-\s]?off|pros and cons|when to use|arquitetura|compar[ae])\b", 0.25),
    (r"```[\s\S]{300,}```", 0.30),
    (r"\b(traceback|stack.?trace|exception|segfault|memory.?leak)\b", 0.20),
    (r"\?.*\?.*\?", 0.15),
    (r"\b(vantagens e desvantagens|pr[oó]s e contras|quando (?:vale a pena )?usar)\b", 0.20),
    (r"\b(demonstr(?:e|ar) (?:que|o|a)|prov[ae] que|projet[ae]r? (?:um|uma|o|a))\b", 0.30),
    (r"\b(microsservi[cç]os?|sistemas? distribu[ií]d[oa]s?|escalabilidade|concorr[eê]ncia|consist[eê]ncia|idempot[eê]ncia|"
     r"complexidade|algoritmos?|teorema|event sourcing|cqrs|sharding|deadlocks?|race conditions?)\b", 0.20),
    (r"\b(refactor|optimize|migrate|implement|build|create a system|refator\w*|otimiz\w*|migr\w*|implement\w*)\b", 0.20),
]

_SIMPLE_SIGNALS: list[tuple[str, float]] = [
    (r"^(hi|hello|hey|oi|olá|tudo bem|como vai)[^a-z]*$", 0.40),
    (r"^.{1,40}$", 0.20),
    (r"\b(is|are|do (?:you|i|we)|does|can|will|should)\b.{0,60}\?$", 0.15),
]


def score_complexity(messages: list[dict]) -> float:
    """Pontuacao em [0, 1]; maior = mais complexo = prefere a API externa."""
    text = " ".join(str(m.get("content", "")) for m in messages if m.get("role") == "user")
    total_chars = sum(len(str(m.get("content", ""))) for m in messages)
    return _score_complexity_cached(text, total_chars)


@lru_cache(maxsize=256)
def _score_complexity_cached(text: str, total_chars: int) -> float:
    score = min(math.log1p(total_chars) / math.log1p(4000) * 0.35, 0.35)
    for pattern, weight in _COMPLEX_SIGNALS:
        if re.search(pattern, text, re.IGNORECASE):
            score += weight
    for pattern, weight in _SIMPLE_SIGNALS:
        if re.search(pattern, text.strip(), re.IGNORECASE):
            score -= weight
    return max(0.0, min(1.0, score))


def classify_complexity(messages: list[dict]) -> ComplexityLevel:
    score = score_complexity(messages)
    if score >= COMPLEX_THRESHOLD:
        return ComplexityLevel.COMPLEX
    if score >= COMPLEX_THRESHOLD * 0.5:
        return ComplexityLevel.MEDIUM
    return ComplexityLevel.SIMPLE


def dificil(pergunta: str) -> bool:
    """So a pergunta conta: a persona e o historico deixavam qualquer "oi" com cara de dificil."""
    return classify_complexity([{"role": "user", "content": pergunta}]) == ComplexityLevel.COMPLEX


# ── Modelo grande: quando pode ────────────────────────────────────────────────

NOMES = {"claude": "Claude", "openai": "ChatGPT"}


def grande(quem: str = "") -> str:
    """O provedor a usar ("claude", "openai" ou ""). `quem` = o que o Senhor pediu pelo nome."""
    com_chave = [n for n, chave in (("claude", _ANTHROPIC_KEY), ("openai", _OPENAI_KEY)) if chave]
    return next((n for n in com_chave if quem in ("", n)), "")


def por_que_nao_grande(quem: str = "") -> str:
    """Frase para o Senhor quando o modelo grande nao pode ser usado; "" = pode."""
    if cerebro.modo() == "local":
        return "O modelo grande está desligado (JARVIS_CEREBRO=local no .env), senhor: respondo só com o modelo local."
    if not grande(quem):
        nome = NOMES.get(quem, "modelo grande")
        chave = "JARVIS_OPENAI_API_KEY" if quem == "openai" else "JARVIS_ANTHROPIC_API_KEY"
        return f"Não tenho a chave do {nome} ({chave} no .env), senhor: sem ela respondo só com o modelo local."
    if cerebro.usadas_hoje() >= cerebro.limite():
        return cerebro.frase_limite()
    return ""


# O que veio da internet ou dos documentos fica aqui; sem isso a resposta de fora seria pior.
_COM_MATERIAL = ("RESULTADOS DA INTERNET", "[CONTEXTO RELEVANTE")


def _envio_automatico(messages: list[dict], force_local: bool, force_api: bool) -> Envio | None:
    """No modo auto: a pergunta que pode sair sem consultar o Senhor, ou None (fica local)."""
    if force_local or cerebro.modo() != "auto" or not grande():
        return None
    from services.session_store import SYSTEM_PROMPT
    sistemas = [str(m.get("content", "")) for m in messages if m.get("role") == "system"]
    if sistemas and not sistemas[0].startswith(SYSTEM_PROMPT):
        return None                              # prompt de agente ou de tarefa: nao e a conversa
    if any(marca in x for x in sistemas for marca in _COM_MATERIAL):
        return None
    pergunta = str(messages[-1].get("content", "")) if messages and messages[-1].get("role") == "user" else ""
    if not cerebro.vai_sozinha(pergunta) or not (force_api or dificil(pergunta)):
        return None
    return Envio(pergunta)


# ── Provedores ────────────────────────────────────────────────────────────────

def _call_ollama(messages: list[dict], timeout: int | None = None, compactar: bool = True) -> str:
    """Resposta do modelo local. Levanta OllamaIndisponivel/OllamaErro."""
    from core.resposta_guard import sanitizar
    return sanitizar(get_ai_client().responder(messages, timeout=timeout, compactar=compactar))


def _conferir(envio: Envio) -> Envio:
    """Ultima porta antes da rede: quem chama direto com uma lista de mensagens nao passa."""
    if not isinstance(envio, Envio):
        raise SemGrande("Isso não sai deste PC sem a permissão do senhor.")
    return envio


def _uso(uso: dict, dados, entrada: str, saida: str) -> None:
    pega = dados.get if isinstance(dados, dict) else lambda k: getattr(dados, k, None)
    uso["entrada"], uso["saida"] = pega(entrada) or 0, pega(saida) or 0


def _call_openai(envio: Envio) -> str:
    msgs = _conferir(envio).mensagens
    with cerebro.chamada("openai:" + OPENAI_MODEL) as uso:
        resp = httpx.post(
            OPENAI_API_URL,
            headers={"Authorization": f"Bearer {_OPENAI_KEY}"},
            json={"model": OPENAI_MODEL, "messages": msgs, "temperature": 0.7},
            timeout=API_TIMEOUT,
        )
        resp.raise_for_status()
        dados = resp.json()
        _uso(uso, dados.get("usage") or {}, "prompt_tokens", "completion_tokens")
        return dados["choices"][0]["message"]["content"]


# Claude pelo SDK oficial (anthropic). Recusa do modelo: o proprio servidor
# tenta o modelo reserva (fallbacks="default"); se ainda falhar, quem chamou
# cai no modelo local.
CLAUDE_MAX_TOKENS = int(os.getenv("JARVIS_CLAUDE_MAX_TOKENS", "16000"))
CLAUDE_EFFORT = os.getenv("JARVIS_CLAUDE_EFFORT", "medium").strip() or "medium"
CLAUDE_TIMEOUT = float(os.getenv("JARVIS_CLAUDE_TIMEOUT", "120"))
_BETAS_CLAUDE = ["server-side-fallback-2026-07-01"]
_claude_cliente = None


def _cliente_claude():
    global _claude_cliente
    if _claude_cliente is None:
        import anthropic
        _claude_cliente = anthropic.Anthropic(api_key=_ANTHROPIC_KEY or None, timeout=CLAUDE_TIMEOUT)
    return _claude_cliente


def _pedido_claude(envio: Envio) -> dict:
    sistema, pergunta = _conferir(envio).mensagens
    return {"model": CLAUDE_MODEL, "max_tokens": CLAUDE_MAX_TOKENS, "system": sistema["content"], "messages": [pergunta],
            "output_config": {"effort": CLAUDE_EFFORT}, "betas": _BETAS_CLAUDE, "fallbacks": "default"}


def _call_claude(envio: Envio) -> str:
    pedido = _pedido_claude(envio)
    with cerebro.chamada("claude:" + CLAUDE_MODEL) as uso:
        r = _cliente_claude().beta.messages.create(**pedido)
        _uso(uso, getattr(r, "usage", None), "input_tokens", "output_tokens")
        if r.stop_reason == "refusal":
            raise RuntimeError("Claude recusou o pedido")
        return "".join(b.text for b in r.content if b.type == "text")


def perguntar_ao_grande(pergunta: str, quem: str = "") -> str:
    """Manda SO a pergunta a UM provedor. Quem chama ja tem a permissao do Senhor para
    esse provedor; por isso a falha do Claude nao passa a pergunta para a OpenAI.
    Levanta SemGrande com a frase do motivo."""
    if (motivo := por_que_nao_grande(quem)):
        raise SemGrande(motivo)
    nome = grande(quem)
    chamar, modelo = (_call_claude, CLAUDE_MODEL) if nome == "claude" else (_call_openai, OPENAI_MODEL)
    try:
        texto = (chamar(Envio(pergunta)) or "").strip()
    except SemGrande:
        raise
    except Exception as exc:
        log.warning("%s falhou: %s", nome, exc)
        texto = ""
    if not texto:
        raise SemGrande(f"O {NOMES[nome]} não respondeu agora, senhor.")
    _origem(f"{nome}:{modelo}")
    return texto


# ── API publica ───────────────────────────────────────────────────────────────

def call_llm(
    messages: list[dict],
    force_local: bool = False,
    force_api: bool = False,
    timeout: int | None = None,
    interno: bool = False,
) -> str:
    """Resposta completa do provedor escolhido (ver docstring do modulo)."""
    if interno:
        try:
            result = _call_ollama(messages, timeout=timeout, compactar=False)
            _origem_local()
            return result
        except (OllamaIndisponivel, OllamaErro) as exc:
            raise LLMIndisponivel(str(exc)) from exc

    envio = _envio_automatico(messages, force_local, force_api)
    # Nada vai para fora e Ollama parado: nem monta a conversa
    if envio is None and not is_ollama_available():
        return mensagem_offline()

    messages = inject_system_persona(messages)

    # Adaptador LoRA proprio (opcional). Indisponivel: segue o roteamento normal.
    if USE_FINE_TUNED_MODEL and not force_api:
        try:
            from training.model_manager import get_fine_tuned_model_manager
            tuned = get_fine_tuned_model_manager().gerar(messages)
            if tuned:
                _origem("proprio:lora")
                return tuned
        except Exception as exc:
            log.debug("modelo proprio indisponivel: %s", exc)

    if envio is not None:
        try:
            if (texto := "".join(_stream_grande(envio))):
                return texto
        except Exception as exc:
            log.warning("modelo grande falhou no meio: %s; caindo no local", exc)
    try:
        result = _call_ollama(messages, timeout=timeout)
    except (OllamaIndisponivel, OllamaErro) as exc:
        log.warning("[LLM] modelo local falhou: %s", exc)
        return mensagem_offline()
    _origem_local()
    return result


def _stream_openai(envio: Envio):
    """Tokens da API da OpenAI."""
    import json as _json
    msgs = _conferir(envio).mensagens
    with cerebro.chamada("openai:" + OPENAI_MODEL) as uso, httpx.stream(
        "POST",
        OPENAI_API_URL,
        headers={"Authorization": f"Bearer {_OPENAI_KEY}"},
        json={"model": OPENAI_MODEL, "messages": msgs, "temperature": 0.7, "stream": True,
              "stream_options": {"include_usage": True}},
        timeout=API_TIMEOUT,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or line == "data: [DONE]" or not line.startswith("data: "):
                continue
            try:
                dados = _json.loads(line[6:])
                if dados.get("usage"):
                    _uso(uso, dados["usage"], "prompt_tokens", "completion_tokens")
                delta = dados["choices"][0]["delta"].get("content", "")
            except Exception:
                continue
            if delta:
                yield delta


def _stream_claude(envio: Envio):
    """Tokens do Claude em streaming (SDK oficial)."""
    pedido = _pedido_claude(envio)
    with cerebro.chamada("claude:" + CLAUDE_MODEL) as uso, _cliente_claude().beta.messages.stream(**pedido) as stream:
        for texto in stream.text_stream:
            yield texto
        final = getattr(stream, "get_final_message", None)
        if final:
            _uso(uso, getattr(final(), "usage", None), "input_tokens", "output_tokens")


def _stream_grande(envio: Envio):
    """Tokens do primeiro provedor que responder (modo auto). Nenhum: nao emite nada.
    Falha depois do primeiro token sobe: quem chama ja mostrou parte da resposta."""
    for nome, provedor, chave, modelo in (("claude", _stream_claude, _ANTHROPIC_KEY, CLAUDE_MODEL),
                                          ("openai", _stream_openai, _OPENAI_KEY, OPENAI_MODEL)):
        if not chave:
            continue
        emitiu = False
        try:
            for tok in provedor(envio):
                if not emitiu:
                    _origem(f"{nome}:{modelo}")
                    emitiu = True
                yield tok
            if emitiu:
                return
        except Exception as exc:
            if emitiu:
                raise
            log.warning("%s falhou: %s; tentando o proximo", nome, exc)


def call_llm_stream(
    messages: list[dict],
    force_local: bool = False,
    force_api: bool = False,
    interno: bool = False,
):
    """
    Variante em streaming de call_llm: devolve os tokens um a um.

    API que falha ANTES do primeiro token cai no proximo provedor; depois do
    primeiro token o erro sobe (quem chama ja mostrou parte da resposta).
    Falha do modelo local levanta OllamaIndisponivel/OllamaErro.
    """
    envio = None if interno else _envio_automatico(messages, force_local, force_api)
    if envio is not None:
        emitiu = False
        for tok in _stream_grande(envio):
            emitiu = True
            yield tok
        if emitiu:
            return
    if not interno:
        messages = inject_system_persona(messages)

    _origem_local()
    yield from get_ai_client().stream(messages, compactar=not interno)


# ── Informacao do modelo ──────────────────────────────────────────────────────

def get_model_info() -> dict:
    """Provedores disponiveis e o modelo local ativo."""
    cliente = get_ai_client()
    health = cliente.health_check()
    return {
        "provider": "ollama",
        "local_model": cliente.model,
        "model": cliente.model,
        "url": cliente.ollama_url,
        "status": "ok" if health["ok"] else "error",
        "models": health.get("models", []),
        "claude_available": bool(_ANTHROPIC_KEY),
        "openai_available": bool(_OPENAI_KEY),
        "claude_model": CLAUDE_MODEL if _ANTHROPIC_KEY else None,
        "openai_model": OPENAI_MODEL if _OPENAI_KEY else None,
        "cerebro": cerebro.modo(),
        "complex_threshold": COMPLEX_THRESHOLD,
    }
