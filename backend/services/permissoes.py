"""Quando ela faz, quando avisa e quando pergunta. Uma funcao so decide: `decidir`.

    livre      le ou consulta: faz calada
    avisa      muda algo que da para desfazer (ou e inofensivo): faz e conta
    pergunta   envia, apaga, compra, publica ou nao tem volta: so com o "sim"

O nivel sai do que a ferramenta ja declara (services/ferramentas.Ferramenta). O
contexto so aperta: texto de fora, pedido do celular, varios de uma vez. O ajuste do Senhor aperta sempre e afrouxa so o que nao e travado.
Quem garante e ferramentas.executar: sem confirmacao, ali nao passa.
"""
from __future__ import annotations

import ast
import inspect
import json
import logging
import re
import textwrap
import threading
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("jarvis.permissoes")

LIVRE, AVISA, PERGUNTA = NIVEIS = ("livre", "avisa", "pergunta")
FAZ, SIMULA = "faz", "simula"                        # decidir devolve um destes ou PERGUNTA
PREFIXO_PROVA = "prova-"

# Sem desfazer, mas conferidas: abrem, preparam ou consultam; nada se perde nem sai em nome dele.
INOFENSIVAS = frozenset({"abrir", "abrir_arquivo_escolhido", "nao_consigo", "preparar_email", "rodar_testes", "pesquisar_a_fundo"})
_PERIGO = re.compile(r"(?:envi|mand|encaminh|compr|pag(?:a|ar|ue|amento)$|public|post(?:a|ar|e)$|apag|exclu|delet|remov|esvazi|limp|"
                     r"transfer|instal|desinstal|format|deslig|reinici|push$|commit)")


# ── O nivel de cada ferramenta (no carregamento) ─────────────────────────────

def perigosa(f) -> bool:
    """Pelo nome e pela primeira palavra da descricao: "apagar ou mover" no meio
    dela costuma explicar o que a ferramenta NAO faz."""
    from services.ferramentas import _norm
    nome = _norm(f.nome).split("_")
    palavras = (nome if f.acao else nome[:1]) + re.findall(r"\w+", _norm(f.descricao))[:1]      # "listar_compras" so le
    return any(_PERIGO.match(p) for p in palavras)


def sabe_desfazer(funcao) -> bool:
    """O codigo dela entrega como voltar? (Resultado com `desfazer`, ou _pc, que o repassa)"""
    try:
        arvore = ast.parse(textwrap.dedent(inspect.getsource(funcao)))
    except (OSError, TypeError, SyntaxError, ValueError):
        return False
    for no in ast.walk(arvore):
        if isinstance(no, ast.Call):
            quem = getattr(no.func, "id", getattr(no.func, "attr", ""))
            if quem == "_pc" or (quem == "Resultado" and (len(no.args) > 3 or any(k.arg == "desfazer" for k in no.keywords))):
                return True
    return False


def nivel_certo(f) -> str:
    """O nivel declarado, nunca abaixo do minimo; sem declarar, o deduzido."""
    if f.confirma or perigosa(f):
        minimo = deduzido = PERGUNTA
    elif not f.acao:
        minimo = deduzido = LIVRE
    else:
        minimo = AVISA
        deduzido = AVISA if f.volta or f.nome in INOFENSIVAS else PERGUNTA
        if deduzido == PERGUNTA and not f.nivel:
            log.warning("[PERMISSAO] %s muda algo e nao diz como desfazer: vai perguntar (inofensiva? declare nivel=\"avisa\")", f.nome)
    if not f.nivel:
        return deduzido
    if f.nivel not in NIVEIS or NIVEIS.index(f.nivel) < NIVEIS.index(minimo):
        log.warning("[PERMISSAO] %s declarou nivel %r; vale %s", f.nome, f.nivel, minimo)
        return minimo
    return f.nivel


def travada(f) -> bool:
    """Envio, compra, apagar...: nem o Senhor tira a pergunta."""
    return f.confirma or perigosa(f)


# ── O ajuste do Senhor ───────────────────────────────────────────────────────

_trava = threading.RLock()


def _arquivo():
    import extras
    return extras.pasta_dados() / "permissoes.json"


def ajustes() -> dict[str, str]:
    """{ferramenta: "pergunta" | "faz"}"""
    try:
        d = json.loads(_arquivo().read_text(encoding="utf-8"))
        return {str(k): v for k, v in d.items() if v in (PERGUNTA, FAZ)}
    except FileNotFoundError:
        return {}
    except Exception as e:
        log.warning("[PERMISSAO] ajustes ilegiveis, vale o padrao: %s", e)
        return {}


def ajustar(nomes: list[str], valor: str | None) -> bool:
    """Grava e confere. None = volta ao padrao."""
    with _trava:
        d = ajustes()
        for n in nomes:
            d.pop(n, None)
            if valor:
                d[n] = valor
        try:
            alvo = _arquivo()
            tmp = alvo.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(alvo)
        except OSError as e:
            log.warning("[PERMISSAO] nao gravou: %s", e)
        return ajustes() == d


# ── De onde vem o pedido ─────────────────────────────────────────────────────

_celulares: set[str] = set()


def veio_do_pc(conexao) -> bool:
    """Request ou WebSocket aberto neste PC? O `tailscale serve` entrega o
    celular como 127.0.0.1: o que o denuncia e o cabecalho do repasse."""
    quem = conexao.client.host if conexao.client else ""
    return quem in ("127.0.0.1", "::1", "testclient") and not any(
        conexao.headers.get(h) for h in ("x-forwarded-for", "tailscale-user-login"))


def marcar_origem(sessao: str, no_pc: bool) -> None:
    """Quem recebe a mensagem (main.py, routes/chat.py) diz se ela veio deste PC."""
    (_celulares.discard if no_pc else _celulares.add)(sessao)


@dataclass(frozen=True)
class Contexto:
    leu_de_fora: bool = False        # um site, arquivo ou e-mail lido agora pode ter "pedido" isto
    prova: bool = False
    celular: bool = False


def contexto(sessao: str = "", leu_de_fora: bool = False) -> Contexto:
    s = sessao or ""
    return Contexto(leu_de_fora, s.startswith(PREFIXO_PROVA), s in _celulares)


# ── A decisao ────────────────────────────────────────────────────────────────

def _varios(f, args: Any) -> bool:
    if f.nome != "cancelar_lembrete" or not isinstance(args, dict):
        return False
    from services import ferramentas as fx
    n = len(fx.lembretes_de(str(args.get("assunto") or "")))
    return n > 1 or (n == 1 and fx.sao_todos(args.get("assunto")))


def decidir(f, args: Any, ctx: Contexto = Contexto()) -> str:
    """FAZ, PERGUNTA ou SIMULA."""
    if ctx.prova:
        return SIMULA
    ajuste = ajustes().get(f.nome)
    if ajuste == FAZ and (ctx.celular or travada(f)):    # o liberado vale so sentado neste PC
        ajuste = None
    precisa = (travada(f) or ajuste == PERGUNTA or (f.nivel == PERGUNTA and ajuste != FAZ)
               or (ctx.leu_de_fora and f.nivel != LIVRE) or _varios(f, args))
    if not precisa:
        return FAZ
    return PERGUNTA                              # numa rotina, extras/_rotinas leva a pergunta ate ele
