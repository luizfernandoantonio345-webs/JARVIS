"""Voz das conexoes. Leitura falada; envio nunca por voz direto."""
from __future__ import annotations

import re

from features.commands import Resposta, comando
from features.hub import hub

from . import service
from .kinds import ConnectorError

_UI = {"type": "navigate", "page": "connections"}


def _ler(kind: str, action: str, args: dict | None = None) -> tuple[list | None, str | None]:
    r = service.find(kind)
    if r is None:
        return None, f"Nenhuma conexão de {kind} configurada. Abri a tela de conexões, senhor."
    try:
        return hub.run_sync(service.run(r["id"], action, args or {}), timeout=20), None
    except ConnectorError as exc:
        return None, f"Não consegui ler: {exc}."
    except Exception:
        return None, "O serviço não respondeu a tempo, senhor."


@comando("conexoes_abrir", "connectors",
         [r"(?:abr(?:e|a|ir)|mostr(?:a|ar)) (?:as |minhas )?conexoes"],
         ["abrir as conexões"])
def _abrir(m: re.Match, frase: str) -> Resposta:
    n = len(service.list_all())
    return Resposta(f"{n} conexões configuradas." if n else "Nenhuma conexão ainda; vamos configurar.", _UI)


@comando("conexoes_github", "connectors",
         [r"(?:(?:quais |ler |mostr(?:a|ar) )?(?:as |minhas )?)?notificacoes do github",
          r"tenho (?:alguma )?notificacao no github"],
         ["minhas notificações do github", "tenho notificação no github"])
def _github(m: re.Match, frase: str) -> Resposta:
    items, erro = _ler("github", "notifications")
    if erro:
        return Resposta(erro, _UI)
    if not items:
        return Resposta("Nenhuma notificação no GitHub, senhor.", _UI)
    top = "; ".join(f"{i['titulo']} em {i['repo'].split('/')[-1]}" for i in items[:3])
    return Resposta(f"{len(items)} notificações no GitHub. As mais recentes: {top}.", _UI)


@comando("conexoes_email", "connectors",
         [r"tenho (?:algum |novos? )?e-?mails? (?:novos?|nao lidos?)",
          r"(?:quais |ler |l[eê] )?(?:os |meus )?e-?mails? nao lidos"],
         ["tenho e-mails novos?", "meus e-mails não lidos"])
def _email(m: re.Match, frase: str) -> Resposta:
    items, erro = _ler("email", "unread", {"limite": 10})
    if erro:
        return Resposta(erro, _UI)
    if not items:
        return Resposta("Nenhum e-mail não lido, senhor.", _UI)
    top = "; ".join(f"{i['de'].split('<')[0].strip() or i['de']}: {i['assunto']}" for i in items[:3])
    return Resposta(f"{len(items)} não lidos. {top}.", _UI)
