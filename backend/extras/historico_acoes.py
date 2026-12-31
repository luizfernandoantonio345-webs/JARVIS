"""O que a Sexta-Feira fez: "o que você fez hoje?", o painel na tela e o Desfazer.

Quem grava é features/actionlog (ferramentas e regras fixas); quem desfaz é
services/command_agent. Aqui só se lê, se conta e se mostra, sem modelo.
"""
from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timedelta

from fastapi import APIRouter

import extras
from services.ferramentas import _norm

AREAS = ("friday", "actions", "pc", "connections")
MAX_LINHAS = 30

_TITULOS = {
    "tocar": "Tocar música", "tocar_musica": "Tocar música", "midia": "Música", "volume": "Volume", "controlar_som": "Som",
    "abrir": "Abrir", "lembrete_criar": "Lembrete", "criar_lembretes": "Lembrete", "lembrete_cancelar": "Cancelar lembrete",
    "cancelar_lembrete": "Cancelar lembrete", "lembrete_feito": "Lembrete feito", "lembrete_pulado": "Lembrete pulado",
    "lembrete_adiar": "Adiar lembrete", "criar_tarefas": "Tarefas", "guardar_fato": "Memória", "anotar_projeto": "Nota de projeto",
    "desfazer": "Desfazer", "nao_consigo": "Pedido que não sei fazer", "construir": "Criar site ou app",
    "construtor_editar": "Mudar site ou app", "construtor_desfazer": "Voltar versão do site", "construtor_abrir": "Abrir site ou app",
    "programar": "Criar programa", "programador_editar": "Mudar programa", "programador_testar": "Testar programa",
    "pentest_voz": "Segurança", "ti_rede": "Verificar a rede", "ti_portas": "Verificar portas", "ti_site": "Verificar site",
    "ti_auditoria": "Verificar o PC", "process.terminate": "Encerrar programa", "cleanup.execute": "Limpeza do PC",
    "startup.apply": "Programas que iniciam com o PC", "create": "Conexão criada", "update": "Conexão alterada",
    "delete": "Conexão removida",
}


# ── Uma linha do registro em português ───────────────────────────────────────

def _titulo(acao: str) -> str:
    if acao in _TITULOS:
        return _TITULOS[acao]
    from services.ferramentas import CATALOGO
    f = CATALOGO.get(acao)
    nome = f.rotulo if f else re.sub(r"[._]+", " ", acao).replace(":", ": ", 1)
    return nome[:1].upper() + nome[1:]


def _texto(d: dict) -> str:
    """O resultado real, numa linha só."""
    bruto = str(d.get("resultado") or d.get("erro") or d.get("name") or d.get("id") or "")
    linhas = [re.sub(r"^[-*•]\s*", "", x).strip() for x in bruto.split("\n") if x.strip()]
    if len(linhas) > 1 and linhas[0].endswith(":"):           # "2 lembretes marcados:" + os itens
        return f"{linhas[0]} {'; '.join(linhas[1:])}"[:220]
    return " ".join(linhas)[:220]


def itens(ini: float, fim: float, limite: int = 200) -> list[dict]:
    """Do mais novo ao mais antigo."""
    from features import actionlog
    from services import pilha_desfazer as pilha
    linhas = actionlog.entre(ini, fim, AREAS, limite)
    desfeitas = {r for x in linhas if x["action"] == "desfazer" for r in x["detail"].get("de") or []}
    # o desfazer sempre vem depois da ação: pode ter ficado fora do período pedido
    desfeitas |= {r for x in actionlog.entre(ini, time.time() + 1, ("friday",)) if x["action"] == "desfazer"
                  for r in x["detail"].get("de") or []}
    podem = pilha.reversiveis()
    return [{"id": x["id"], "ts": x["ts"], "titulo": _titulo(x["action"]), "texto": _texto(x["detail"]), "ok": bool(x["ok"]),
             "desfeita": x["id"] in desfeitas, "pode_desfazer": x["id"] in podem and x["id"] not in desfeitas} for x in linhas]


# ── Período falado ───────────────────────────────────────────────────────────

_DIAS = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
_NOMES = ("na segunda-feira", "na terça-feira", "na quarta-feira", "na quinta-feira", "na sexta-feira", "no sábado", "no domingo")
_PARTES = {"manha": (5, 12, "de manhã"), "tarde": (12, 18, "à tarde"), "noite": (18, 24, "à noite"), "madrugada": (0, 5, "de madrugada")}
_PARTE = r"(?:(?:de|a|na|pela|da|esta|essa|nesta) )?(?:manha|tarde|noite|madrugada)"
_PERIODO = (rf"(?:(?:hoje|ontem|anteontem)(?: {_PARTE})?|{_PARTE}(?: de (?:hoje|ontem|anteontem))?|"
            rf"n[ao] (?:ultima )?(?:{'|'.join(_DIAS)})(?:[- ]feira)?(?: passada)?(?: {_PARTE})?|"
            r"(?:n?esta|n?essa|na) semana|na ultima hora|(?:n?os )?ultimos (?:\d{1,2}|sete) dias)")


def periodo(t: str, agora: datetime | None = None) -> tuple[float, float, str]:
    """'ontem a tarde' -> (início, fim, 'ontem à tarde'). Sem período: hoje."""
    agora = agora or datetime.now()
    hoje = agora.replace(hour=0, minute=0, second=0, microsecond=0)
    if "ultima hora" in t:
        return agora.timestamp() - 3600, agora.timestamp() + 1, "na última hora"
    if "semana" in t:
        return (hoje - timedelta(days=hoje.weekday())).timestamp(), agora.timestamp() + 1, "nesta semana"
    if (m := re.search(r"ultimos (\d+|sete) dias", t)):
        n = max(1, min(60, 7 if m.group(1) == "sete" else int(m.group(1))))
        return (hoje - timedelta(days=n - 1)).timestamp(), agora.timestamp() + 1, f"nos últimos {n} dias"
    dia, nome = hoje, "hoje"
    if "anteontem" in t:
        dia, nome = hoje - timedelta(days=2), "anteontem"
    elif "ontem" in t:
        dia, nome = hoje - timedelta(days=1), "ontem"
    elif (m := re.search(rf"\b({'|'.join(_DIAS)})\b", t)):
        n = _DIAS[m.group(1)]
        dia, nome = hoje - timedelta(days=(hoje.weekday() - n) % 7 or 7), _NOMES[n]
    ini, fim = dia, dia + timedelta(days=1)
    if (m := re.search(r"\b(manha|tarde|noite|madrugada)\b", t)):
        a, b, parte = _PARTES[m.group(1)]
        ini, fim, nome = dia + timedelta(hours=a), dia + timedelta(hours=b), f"{nome} {parte}"
    return ini.timestamp(), fim.timestamp(), nome


# ── Contar ───────────────────────────────────────────────────────────────────

def _hora(ts: float, com_dia: bool = False) -> str:
    d = datetime.fromtimestamp(ts)
    return (f"{d:%d/%m} " if com_dia else "") + f"{d.hour}h{d.minute:02d}"


def _frase(x: dict) -> str:
    txt = x["texto"].rstrip(".")
    if not x["ok"]:
        return f"{x['titulo']}, não deu certo: {txt or 'sem detalhe'}"
    # o resultado já conta o que houve ("Volume em 30%"); o título ajuda quando ele é seco ("Pausado")
    corpo = txt if len(txt) > 14 else f"{x['titulo']}: {txt}" if txt else x["titulo"]
    return corpo + (" (desfeito depois)" if x["desfeita"] else "")


def _agrupar(lista: list[dict]) -> list[tuple[str, list[float]]]:
    """Repetidas viram uma linha só, em ordem de hora."""
    grupos: dict[str, list[float]] = {}
    for x in reversed(lista):
        grupos.setdefault(_frase(x), []).append(x["ts"])
    return list(grupos.items())


def contar(ini: float, fim: float, nome: str) -> tuple[str, str]:
    lista = itens(ini, fim, 500)
    if not lista:
        r = f"Não tenho nenhuma ação registrada {nome}, senhor."
        return r, r
    varios_dias = fim - ini > 86400 + 3600
    grupos = _agrupar(lista)
    linhas = []
    for frase, horas in grupos[-MAX_LINHAS:]:
        quando = _hora(horas[0], varios_dias)
        if len(horas) > 1:
            quando += f" a {_hora(horas[-1], varios_dias)} ({len(horas)} vezes)"
        linhas.append(f"- {quando}: {frase}.")
    if len(grupos) > MAX_LINHAS:
        linhas.insert(0, f"(mostrando as {MAX_LINHAS} mais recentes de {len(grupos)})")
    n, ruins = len(lista), sum(not x["ok"] for x in lista)
    cab = f"{nome[:1].upper() + nome[1:]} fiz {n} {'ação' if n == 1 else 'ações'}, senhor"
    if ruins == n:
        cab = f"{nome[:1].upper() + nome[1:]} tentei {n} {'ação' if n == 1 else 'ações'}, senhor, e {'não deu' if n == 1 else 'nenhuma deu'} certo"
    elif ruins:
        cab += f"; {ruins} não {'deu' if ruins == 1 else 'deram'} certo"
    if len(grupos) <= 3:
        fala = f"{cab}: " + "; ".join(f"às {_hora(h[-1])}, {f}" for f, h in grupos) + "."
    else:
        fala = f"{cab}. A última foi às {_hora(lista[0]['ts'])}: {_frase(lista[0])}. A lista está na tela."
    return f"{cab}:\n" + "\n".join(linhas), fala


def _a_ultima() -> tuple[str, str]:
    lista = itens(0, time.time() + 1, 1)
    if not lista:
        r = "Ainda não tenho nenhuma ação registrada, senhor."
        return r, r
    x = lista[0]
    d = datetime.fromtimestamp(x["ts"]).date()
    dia = {0: "Hoje", 1: "Ontem"}.get((datetime.now().date() - d).days, f"Em {d:%d/%m}")
    r = f"{dia} às {_hora(x['ts'])}, senhor: {_frase(x)}."
    if x["pode_desfazer"]:
        r += " Se quiser, diga: desfaz."
    return r, r


# ── Conversa ─────────────────────────────────────────────────────────────────

_VC = r"(?:voce|vc|tu)"
_CHAMA = r"(?:(?:ei|hey|ok|oi) )?(?:(?:friday|jarvis)[,:!]? )?"
_PEDE = r"(?:(?:me )?(?:diz|diga|fala|fale|conta|conte|mostra|mostre|lista|liste|resume)(?: (?:pra|para) mim)? )?"
_FIM = r"(?:,? (?:senhora|friday|jarvis|por favor))?"
_LISTA = re.compile(
    rf"{_CHAMA}(?:(?P<a>{_PERIODO}),? )?{_PEDE}(?:(?:tudo )?o que|que|quais (?:coisas|acoes)|quais foram as (?:coisas|acoes) que)"
    rf"(?: (?:foi|e) que)? {_VC}(?: ja)? (?:fez|executou)(?: (?:pra|para|por) mim)?(?: no (?:pc|computador))?"
    rf"(?: (?P<b>{_PERIODO}))?(?: ate agora)?{_FIM}")
_ULTIMA = re.compile(
    rf"{_CHAMA}{_PEDE}(?:(?:qual (?:foi|e) )?a ultima (?:coisa|acao) que {_VC} fez|qual (?:foi |e )?(?:a )?sua ultima acao|"
    rf"o que {_VC} (?:fez por ultimo|acabou de fazer)){_FIM}")
_ABRE = re.compile(
    rf"{_CHAMA}(?:abre|abra|abrir|mostra|mostre|mostrar|exibe|quero ver|deixa eu ver)(?: me)?(?: (?:o|seu|teu))* historico"
    rf"(?: (?:de|das) (?:suas )?(?:acoes|atividades)| do que {_VC} fez| da friday)?(?: na tela)?{_FIM}")


def _abrir_painel(sessao: str) -> tuple[str, str]:
    from features.hub import hub
    # hub.publish_threadsafe não serve: sem recurso da v6 ligado ele não tem laço e perde o aviso calado
    laco = extras._loop
    if not sessao.startswith("prova-") and hub.subscribers("ui") and laco and laco.is_running():
        asyncio.run_coroutine_threadsafe(hub.publish("ui", "historico_acoes.abrir", {}), laco)
        return ("Histórico na tela, senhor.",) * 2
    return contar(*periodo("hoje"))              # sem tela para abrir: conta


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > 120:
        return None
    t = _norm(pergunta).strip(" .,!?")
    if "historico" in t:
        return _abrir_painel(sessao or "") if _ABRE.fullmatch(t) else None
    if "ultim" in t or "acabou" in t:
        if _ULTIMA.fullmatch(t):
            return _a_ultima()
    if (m := _LISTA.fullmatch(t)):
        return contar(*periodo(m.group("a") or m.group("b") or "hoje"))
    return None


# ── Tela (/x/historico_acoes) ────────────────────────────────────────────────
# Sem so_deste_pc: o painel também abre no celular, que já pode dizer "desfaz".

router = APIRouter()
_FILTROS = {"hoje": "hoje", "ontem": "ontem", "semana": "ultimos 7 dias"}


@router.get("")
def listar(dia: str = "hoje", limite: int = 200) -> dict:
    ini, fim, nome = periodo(_FILTROS.get(dia, "hoje"))
    return {"dia": dia if dia in _FILTROS else "hoje", "nome": nome, "itens": itens(ini, fim, max(1, min(500, limite)))}


@router.post("/desfazer/{rid}")
def desfazer(rid: int) -> dict:
    from services import command_agent as ca
    ok, texto = ca.desfazer_registro(rid)
    return {"ok": ok, "texto": texto}
