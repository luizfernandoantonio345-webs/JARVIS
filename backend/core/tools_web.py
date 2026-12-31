"""
Ferramentas de web e de consulta a outros modelos.

Motivação: quando a Sexta-Feira não sabe algo, ela deve ir buscar em vez de
inventar. Dois caminhos:

    web_search / fetch_url  →  informação pública atual
    ask_stronger_model      →  um modelo maior resolve o que o local não dá conta

A `actions/web_search.py` original abre o navegador do usuário e devolve o
resumo instantâneo do DuckDuckGo. Isso serve para uma pessoa olhar, mas não
para um agente: ele precisa do TEXTO de volta para continuar raciocinando.

Importar este módulo registra as ferramentas no tool_registry.
"""

from __future__ import annotations

import logging
import os

from services.internet import _strip_html  # noqa: F401  (texto de HTML: um so lugar)

from .tool_registry import tool, truncate

log = logging.getLogger("jarvis.tools.web")

HTTP_TIMEOUT = 20


@tool(
    name="web_search",
    description=(
        "Pesquisa na web e devolve os resultados em texto. Use sempre que a "
        "pergunta envolver informação atual, versão de biblioteca, preço, "
        "notícia, ou qualquer coisa que você não tenha certeza. "
        "Prefira buscar a responder de memória."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "O que pesquisar"},
            "max_results": {"type": "integer", "description": "Quantos resultados (padrão 5)"},
        },
        "required": ["query"],
    },
    action_type="web_read",
    read_only=True,
)
def web_search(query: str, max_results: int = 5) -> str:
    # Busca unica da Sexta-Feira (services/internet): ddgs (Bing/Yahoo) com reserva
    # no HTML do DuckDuckGo; devolve titulo, link e trecho de cada resultado.
    from services.internet import buscar
    res = buscar(query, n=max(1, min(10, int(max_results or 5))))
    if not res:
        return (
            f"Nenhum resultado para: {query}. "
            "Tente reformular com outros termos, ou use fetch_url se souber o endereço."
        )
    return truncate("\n\n".join(
        f"- {r.titulo}\n  {r.url}" + (f"\n  {r.trecho}" if r.trecho else "") for r in res), 10_000)


@tool(
    name="fetch_url",
    description=(
        "Abre uma URL e devolve o conteúdo em texto limpo. Use depois de "
        "web_search para ler a página inteira, ou quando já souber o endereço "
        "(documentação, repositório, artigo)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Endereço completo, com https://"},
        },
        "required": ["url"],
    },
    action_type="web_read",
    read_only=True,
)
def fetch_url(url: str) -> str:
    from services.internet import endereco_publico, ler_pagina
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if not endereco_publico(url):
        return f"ERRO: {url} aponta para a rede local; só endereços públicos da internet."
    pag = ler_pagina(url, limite=15_000, timeout=HTTP_TIMEOUT)
    if pag is None or not pag.texto:
        return f"ERRO: não consegui ler {url} (fora do ar, não é HTML ou recusou)."
    return truncate((f"{pag.titulo}\n\n" if pag.titulo else "") + pag.texto, 15_000)


@tool(
    name="ask_stronger_model",
    description=(
        "Consulta um modelo mais forte (Claude ou GPT) quando a tarefa passa do "
        "que você consegue resolver sozinho: raciocínio longo, arquitetura "
        "complexa, bug difícil. Custa dinheiro, então use só quando precisar "
        "de verdade, e mande uma pergunta completa e autocontida — o modelo "
        "consultado não vê esta conversa."
    ),
    parameters={
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "description": "Pergunta completa, com todo o contexto necessário",
            },
            "provider": {
                "type": "string",
                "enum": ["claude", "openai"],
                "description": "Qual provedor consultar (padrão: claude)",
            },
        },
        "required": ["question"],
    },
    action_type="api_call",
    read_only=True,
)
def ask_stronger_model(question: str, provider: str = "claude") -> str:
    # Import tardio: evita ciclo e permite que o módulo carregue sem o serviço.
    try:
        from services.llm_service import _call_claude, _call_openai  # type: ignore
    except Exception as exc:
        return f"ERRO: serviço de LLM indisponível: {exc}"

    messages = [{"role": "user", "content": question}]
    try:
        if provider == "openai":
            if not os.getenv("JARVIS_OPENAI_API_KEY") and not os.getenv("OPENAI_API_KEY"):
                return "ERRO: chave da OpenAI não configurada."
            return truncate(_call_openai(messages))
        if not os.getenv("JARVIS_ANTHROPIC_API_KEY") and not os.getenv("ANTHROPIC_API_KEY"):
            return "ERRO: chave da Anthropic não configurada."
        return truncate(_call_claude(messages))
    except Exception as exc:
        return f"ERRO ao consultar {provider}: {exc}"


__all__ = ["web_search", "fetch_url", "ask_stronger_model"]
