"""
Conexoes como ferramentas do agente.

Leitura roda direto. Envio (WhatsApp, e-mail, chamada MCP) NUNCA sai pelo
agente: connection_draft so cria um rascunho, que o usuario ve e confirma
na tela Conexoes. O portao de seguranca do agente so pede confirmacao no
modo strict, entao a confirmacao fica aqui, fora do alcance do modelo.
"""
from __future__ import annotations

import json
from typing import Any

from core.tool_registry import tool
from features.hub import hub

from . import service
from .kinds import ConnectorError


def _j(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)[:12000]


@tool(name="connection_list", read_only=True,
      description="Conexoes configuradas pelo usuario (WhatsApp, e-mail, GitHub, Notion, pasta, Context7, MCP) "
                  "e as acoes de cada uma.",
      parameters={"type": "object", "properties": {}})
def connection_list() -> str:
    return _j([{"name": c["name"], "kind": c["kind"],
                "acoes": [f"{a['name']}{' (precisa de confirmacao do usuario)' if a['write'] else ''}"
                          f"({', '.join(a['params'])})" for a in c["actions"]]}
               for c in service.list_all()])


@tool(name="connection_read", read_only=True,
      description="Executa uma acao de LEITURA de uma conexao: email.unread, github.notifications/prs/reviews/issues, "
                  "notion.search(busca), folder.list(subpasta)/search(nome)/read(arquivo), "
                  "context7.docs(biblioteca, assunto), mcp.tools.",
      parameters={"type": "object", "properties": {
          "connection": {"type": "string", "description": "nome da conexao ou o tipo (github, email...)"},
          "action": {"type": "string"},
          "args": {"type": "object", "description": "parametros da acao"}},
          "required": ["connection", "action"]})
def connection_read(connection: str, action: str, args: dict | None = None) -> str:
    r = service.find(connection)
    if r is None:
        return _j({"erro": f"nenhuma conexao '{connection}'. Configure em Conexoes."})
    try:
        return _j(hub.run_sync(service.run(r["id"], action, args or {}), timeout=25))
    except ConnectorError as exc:
        return _j({"erro": str(exc)})


@tool(name="connection_draft", read_only=True,
      description="Prepara um ENVIO (whatsapp.send_text(numero, texto), email.send(para, assunto, texto), "
                  "mcp.call(ferramenta, argumentos)). Nao envia: cria um rascunho que o usuario revisa e "
                  "confirma na tela Conexoes.",
      parameters={"type": "object", "properties": {
          "connection": {"type": "string"}, "action": {"type": "string"}, "args": {"type": "object"}},
          "required": ["connection", "action", "args"]})
def connection_draft(connection: str, action: str, args: dict) -> str:
    r = service.find(connection)
    if r is None:
        return _j({"erro": f"nenhuma conexao '{connection}'"})
    try:
        p = service.preview(r["id"], action, args or {}, origem="agente")
    except ConnectorError as exc:
        return _j({"erro": str(exc)})
    hub.publish_threadsafe("ui", "toast", {"toast": f"Rascunho aguardando sua confirmação em Conexões: {p['label']}",
                                           "level": "warning"})
    return _j({"status": "rascunho criado; NAO foi enviado. O usuario precisa confirmar na tela Conexoes.",
               "preview": p["preview"]})
