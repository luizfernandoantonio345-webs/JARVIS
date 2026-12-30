"""
Servico de LLM: escolhe o provedor e prepara a conversa.

Roteamento:
  force_local=True  -> sempre Ollama
  force_api=True    -> API externa primeiro (Claude -> OpenAI -> Ollama)
  padrao            -> o ComplexityScorer decide (so importa com chave de API)

  interno=True      -> chamada de maquina (JSON de intencao, roteador, agentes,
                       planejador, geracao de codigo): vai ao modelo como veio,
                       sem persona e sem compactacao. Falha levanta LLMIndisponivel.
  interno=False     -> conversa com o Senhor: entra a persona (a curta no modelo
                       local, a longa na API). Falha devolve o aviso "JARVIS offline".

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
    return (f"JARVIS offline - Ollama nao responde em {_config.ollama_url}. "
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
    (r"\b(refactor|optimize|migrate|implement|build|create a system|refator\w*|otimiz\w*|migr\w*|implement\w*)\b", 0.20),
]

_SIMPLE_SIGNALS: list[tuple[str, float]] = [
    (r"^(hi|hello|hey|oi|olá|tudo bem|como vai)[^a-z]*$", 0.40),
    (r"^.{1,40}$", 0.20),
    (r"\b(is|are|do|does|can|will|should)\b.{0,60}\?$", 0.15),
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


def _usa_api(messages: list[dict], force_local: bool, force_api: bool) -> bool:
    if force_local or not (_ANTHROPIC_KEY or _OPENAI_KEY):
        return False
    return force_api or classify_complexity(messages) == ComplexityLevel.COMPLEX


# ── Provedores ────────────────────────────────────────────────────────────────

def _call_ollama(messages: list[dict], timeout: int | None = None, compactar: bool = True) -> str:
    """Resposta do modelo local. Levanta OllamaIndisponivel/OllamaErro."""
    from core.resposta_guard import sanitizar
    return sanitizar(get_ai_client().responder(messages, timeout=timeout, compactar=compactar))


def _call_openai(messages: list[dict]) -> str:
    resp = httpx.post(
        OPENAI_API_URL,
        headers={"Authorization": f"Bearer {_OPENAI_KEY}"},
        json={"model": OPENAI_MODEL, "messages": messages, "temperature": 0.7},
        timeout=API_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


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


def _pedido_claude(messages: list[dict]) -> dict:
    system = "\n\n".join(str(m["content"]) for m in messages if m["role"] == "system")
    conversa = [{"role": m["role"], "content": str(m["content"])} for m in messages
                if m["role"] in ("user", "assistant")]
    while conversa and conversa[0]["role"] != "user":   # a API comeca pelo usuario
        conversa.pop(0)
    pedido = {"model": CLAUDE_MODEL, "max_tokens": CLAUDE_MAX_TOKENS, "messages": conversa,
              "output_config": {"effort": CLAUDE_EFFORT}, "betas": _BETAS_CLAUDE, "fallbacks": "default"}
    if system:
        pedido["system"] = system
    return pedido


def _call_claude(messages: list[dict]) -> str:
    r = _cliente_claude().beta.messages.create(**_pedido_claude(messages))
    if r.stop_reason == "refusal":
        raise RuntimeError("Claude recusou o pedido")
    return "".join(b.text for b in r.content if b.type == "text")


def _tentar_api(messages: list[dict]) -> str | None:
    """Claude, depois OpenAI. None se nenhuma respondeu (cai no local)."""
    if _ANTHROPIC_KEY:
        try:
            result = _call_claude(messages)
            _origem("claude:" + CLAUDE_MODEL)
            return result
        except Exception as exc:
            log.warning("Claude falhou: %s — tentando o proximo", exc)
    if _OPENAI_KEY:
        try:
            result = _call_openai(messages)
            _origem("openai:" + OPENAI_MODEL)
            return result
        except Exception as exc:
            log.warning("OpenAI falhou: %s — caindo no modelo local", exc)
    return None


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
            if _usa_api(messages, force_local, force_api):
                result = _tentar_api(messages)
                if result is not None:
                    return result
            result = _call_ollama(messages, timeout=timeout, compactar=False)
            _origem_local()
            return result
        except (OllamaIndisponivel, OllamaErro) as exc:
            raise LLMIndisponivel(str(exc)) from exc

    # Sem chave de API e Ollama fora: nem monta a conversa
    if not (_ANTHROPIC_KEY or _OPENAI_KEY) and not is_ollama_available():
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

    if _usa_api(messages, force_local, force_api):
        result = _tentar_api(messages)
        if result is not None:
            return result
    try:
        result = _call_ollama(messages, timeout=timeout)
    except (OllamaIndisponivel, OllamaErro) as exc:
        log.warning("[LLM] modelo local falhou: %s", exc)
        return mensagem_offline()
    _origem_local()
    return result


def _stream_openai(messages: list[dict]):
    """Tokens da API da OpenAI."""
    import json as _json
    with httpx.stream(
        "POST",
        OPENAI_API_URL,
        headers={"Authorization": f"Bearer {_OPENAI_KEY}"},
        json={"model": OPENAI_MODEL, "messages": messages, "temperature": 0.7, "stream": True},
        timeout=API_TIMEOUT,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or line == "data: [DONE]" or not line.startswith("data: "):
                continue
            try:
                delta = _json.loads(line[6:])["choices"][0]["delta"].get("content", "")
            except Exception:
                continue
            if delta:
                yield delta


def _stream_claude(messages: list[dict]):
    """Tokens do Claude em streaming (SDK oficial)."""
    with _cliente_claude().beta.messages.stream(**_pedido_claude(messages)) as stream:
        for texto in stream.text_stream:
            yield texto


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
    if not interno:
        messages = inject_system_persona(messages)

    if _usa_api(messages, force_local, force_api):
        for nome, provedor, chave in (("claude", _stream_claude, _ANTHROPIC_KEY),
                                      ("openai", _stream_openai, _OPENAI_KEY)):
            if not chave:
                continue
            emitiu = False
            try:
                for tok in provedor(messages):
                    if not emitiu:
                        _origem(f"{nome}:" + (CLAUDE_MODEL if nome == "claude" else OPENAI_MODEL))
                        emitiu = True
                    yield tok
                if emitiu:
                    return
            except Exception as exc:
                if emitiu:
                    raise
                log.warning("%s stream falhou: %s — tentando o proximo", nome, exc)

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
        "complex_threshold": COMPLEX_THRESHOLD,
    }
