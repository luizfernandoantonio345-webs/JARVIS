"""O que ela faz sozinha e o que pergunta, ajustado por voz.

    "quais são as permissões?"
    "sempre pergunta antes de abrir programas" / "não abre nada sem me perguntar"
    "não precisa perguntar para cancelar lembrete"
    "volta as permissões ao padrão"

A decisao mora em services/permissoes; aqui e a conversa e o encaixe das regras
fixas (services/command_agent), que agem sem passar por services/agir.
"""
from __future__ import annotations

import re
from typing import NamedTuple

from services import agir, ferramentas as fx, permissoes as pm
from services.ferramentas import _norm


class Grupo(NamedTuple):
    nome: str
    casa: re.Pattern
    ferramentas: tuple[str, ...]
    garante: bool = True         # todo caminho deste pedido passa pela pergunta


_GRUPOS = (
    Grupo("cancelar lembrete", re.compile(r"\b(?:cancel|apag|remov|exclu|tir)\w* .*\b(?:lembretes?|alarmes?|timers?|compromissos?)\b"),
          ("cancelar_lembrete", "cancelar_lembrete_escolhido")),
    Grupo("marcar lembrete", re.compile(r"\b(?:cri|marc|agend|coloc|bot|faz)\w* .*\b(?:lembretes?|alarmes?|timers?|compromissos?)\b"), ("criar_lembretes",), False),
    Grupo("tocar música", re.compile(r"\b(?:to(?:c|qu)\w+|coloc\w+|bot\w+|po[er]\w*) .*\b(?:musicas?|som|playlists?|spotify|youtube)\b|^to(?:car|que|ca)(?: nada| algo)?$"), ("tocar_musica",)),
    Grupo("mudar o som", re.compile(r"\b(?:volume|paus\w+)\b|\b(?:mex|mud|aument|abaix|diminu)\w* .*\bsom\b"), ("controlar_som",)),
    Grupo("abrir programas, sites e arquivos", re.compile(
        r"\babr(?:ir|e|a|indo)\b(?: (?:um |uma |os |as |o |a |qualquer |meus |minhas )?"
        r"(?:programas?|aplicativos?|apps?|sites?|paginas?|pastas?|arquivos?|documentos?|coisas?|nada|algo|navegador|spotify|youtube|chrome|firefox|vs ?code)\b.*)?$"),
        ("abrir", "abrir_arquivo_escolhido")),
    Grupo("anotar nos projetos", re.compile(r"\b(?:anot|escrev)\w* .*\bprojetos?\b"), ("anotar_projeto",)),
    Grupo("adicionar tarefas", re.compile(r"\b(?:cri|adicion|coloc|conclu)\w* .*\b(?:tarefas?|afazeres)\b"), ("criar_tarefas", "concluir_tarefa_escolhida"), False),
    Grupo("guardar na memória", re.compile(r"\b(?:guard|anot|salv)\w*\b.*\b(?:fatos?|memoria|notas?|coisas?)\b"), ("guardar_fato",), False),
    Grupo("rodar testes", re.compile(r"\brod\w+ .*\btestes?\b"), ("rodar_testes",), False),
)
_VARIOS = re.compile(r"\b(?:todos|todas|tudo|varios|varias)\b")
_TRAVADO = re.compile(r"\b(?:envi|mand|encaminh|compr|pag(?:a|ar|ue|amentos?)\b|public|post(?:a|ar|e)\b|apag|exclu|delet|remov|transfer|preench|instal|deslig)\w*")
_TUDO = re.compile(r"(?:(?:de )?(?:fazer |mexer em |executar )?)?(?:nada|tudo|qualquer coisa|coisa nenhuma|mais nada)")

_PEDE_SIM = r"(?:perguntar?|pergunte|confirmar?|confirme|(?:pedir|peca|pede)(?: (?:a )?(?:minha )?| o meu | meu )(?:permissao|confirmacao|autorizacao|sim))"
_QUERO = r"(?:(?:eu )?(?:quero|prefiro|preciso) que (?:voce |vc )?)?(?:voce |vc )?"
_APERTA = (
    re.compile(rf"{_QUERO}(?:sempre |so |por favor )*(?:me )?{_PEDE_SIM}(?: (?:me|sempre|comigo|pra mim|para mim))* antes de (?P<x>.+)"),
    re.compile(rf"{_QUERO}(?:nao|nunca) (?P<x>(?!precisa|pode ?$).+?) sem (?:antes )?(?:me )?{_PEDE_SIM}(?: antes)?"),
)
_AFROUXA = (
    re.compile(rf"(?:voce |vc )?nao precisa(?: mais)?(?: ficar)? (?:me )?(?:{_PEDE_SIM}|perguntando)(?: mais| sempre)*(?: antes de| para| pra| quando for| ao)? (?P<x>.+)"),
    re.compile(rf"(?:para|pare) de (?:me )?{_PEDE_SIM}(?: sempre)?(?: antes de| para| pra| quando for) (?P<x>.+)"),
    re.compile(rf"(?:voce |vc )?pode (?P<x>(?:abrir|tocar|cancelar|mexer|mudar|anotar|adicionar|criar|marcar|apagar|enviar|mandar|comprar|pagar|publicar)\b.*?) "
               rf"sem (?:me )?{_PEDE_SIM}(?: mais| antes)?"),
)
_QUAIS = re.compile(r"(?:(?:me )?(?:mostra|mostre|lista|liste|diz|diga|fala)(?: pra mim)? |ver |quais (?:sao )?|qual (?:e )?)?(?:as |a |suas |minhas |as suas |as minhas )?"
                    r"permiss(?:oes|ao)(?: (?:da friday|atuais|atual|voce tem|que voce tem|suas))?|"
                    r"o que (?:voce|vc) (?:pode fazer|faz) sem (?:me )?perguntar|(?:o que|quando) (?:voce|vc) (?:sempre )?(?:me )?pergunta antes(?: de fazer)?")
_PADRAO = re.compile(r"(?:volta|volte|restaura|restaure|reseta|zera|zere)(?: com)? (?:as |suas |minhas )?permissoes(?: (?:ao|para o|pro|de) (?:padrao|normal|fabrica|inicio))?")


def _limpo(x: str) -> str:
    return re.sub(r"\s+", " ", agir._sem_nome(_norm(x)).replace(",", " ")).strip(" .!?")


def _grupos(x: str) -> list[Grupo]:
    """"abrir programas ou tocar musica" -> os dois."""
    partes = re.split(r" (?:e|ou|nem)(?: de)? (?=[a-z]+(?:r|a|e)\b)", x)
    return list(dict.fromkeys(g for p in partes for g in _GRUPOS if g.casa.search(p)))


def _nomes(gs) -> str:
    return " e ".join(g.nome for g in gs)


_NAO_TIRO = ("Essa pergunta eu não tiro, senhor: enviar, comprar, publicar, apagar e cancelar vários de uma vez não têm volta segura, "
             "então só faço com o seu sim.")
_SEI = "Sei ajustar: " + "; ".join(g.nome for g in _GRUPOS if g.garante) + "."


def _apertar(x: str) -> str | None:
    gs = [g for g in _GRUPOS if g.garante] if _TUDO.fullmatch(x) else _grupos(x)
    if gs and not (firmes := [g for g in gs if g.garante]):
        return f"Ainda não consigo garantir a pergunta em {_nomes(gs)}, senhor. {_SEI}"
    if gs:
        if not pm.ajustar([n for g in firmes for n in g.ferramentas], pm.PERGUNTA):
            return "Não consegui gravar esse ajuste, senhor. Nada mudou."
        return f"Certo, senhor. Vou perguntar sempre antes de {_nomes(firmes)}."
    if _TRAVADO.search(x):
        return "Isso eu já pergunto sempre, senhor."
    return None


def _afrouxar(x: str, sessao: str) -> str | None:
    gs = [g for g in _GRUPOS if g.garante] if (tudo := bool(_TUDO.fullmatch(x))) else _grupos(x)
    if not tudo and _VARIOS.search(x) and any(g.nome == "cancelar lembrete" for g in gs) or (not gs and _TRAVADO.search(x)):
        return _NAO_TIRO
    if not gs:
        return None
    if pm.contexto(sessao).celular:
        return "Isso eu só libero pelo computador, senhor. Pelo celular dá para pedir mais perguntas, não menos."
    if not pm.ajustar([n for g in gs for n in g.ferramentas], pm.FAZ):
        return "Não consegui gravar esse ajuste, senhor. Nada mudou."
    fica = ("Para enviar, comprar, publicar ou apagar eu continuo perguntando." if tudo else
            "Só pergunto se for mais de um de uma vez ou se o pedido vier de um texto que eu li." if any(g.nome == "cancelar lembrete" for g in gs) else
            "Só pergunto se o pedido vier de um arquivo, site ou e-mail que eu li.")
    travou = " Enviar, comprar e apagar continuam com pergunta." if not tudo and _TRAVADO.search(re.sub(r"\bapag\w* .*?lembretes?", "", x)) else ""
    return f"Certo, senhor. Não pergunto mais para {_nomes(gs)}. {fica}{travou}"


def _rotulo(f: fx.Ferramenta) -> str:
    return f.descricao.split(". ")[0].split(" (")[0].rstrip(".")


def _listar() -> tuple[str, str]:
    import extras
    extras.modulos()
    d = pm.ajustes()
    niveis: dict[str, list[str]] = {n: [] for n in pm.NIVEIS}
    for f in fx.CATALOGO.values():
        if f.nome == "nao_consigo" or f.nome.endswith(("_escolhido", "_escolhida")):     # variantes internas da mesma acao
            continue
        ajuste = d.get(f.nome)
        n = pm.PERGUNTA if ajuste == pm.PERGUNTA or pm.travada(f) else pm.AVISA if ajuste == pm.FAZ and f.nivel == pm.PERGUNTA else f.nivel
        niveis[n].append(f"- {_rotulo(f)}" + (" (o senhor pediu)" if ajuste == n == pm.PERGUNTA else ""))
    card = "\n\n".join(f"{t}:\n" + "\n".join(niveis[n]) for n, t in (
        (pm.PERGUNTA, "Só com o seu sim"), (pm.AVISA, "Faço e aviso"), (pm.LIVRE, "Leio à vontade")) if niveis[n])
    card += "\n\nSempre pergunto para cancelar vários lembretes de uma vez e quando o pedido vem de um arquivo, site ou e-mail que eu li."
    n = sum(v == pm.PERGUNTA for v in d.values())
    return card, ("Ler é livre; o que dá para desfazer eu faço e aviso; enviar, comprar ou apagar só com o seu sim."
                  + (" O senhor também pediu pergunta em outras ações." if n else "") + " A lista está na tela.")


# ── Regras fixas: "abre o Spotify", "cancela todos os lembretes" ─────────────

def _chamada(i: dict, t: str) -> tuple[str, dict] | None:
    """A intencao da regra fixa como ferramenta, para a mesma decisao valer."""
    q = i.get("intent")
    if q == "abrir" and i.get("alvo"):
        return "abrir", {"alvo": i["alvo"]}
    if q == "tocar" and i.get("busca"):
        return "tocar_musica", {"busca": i["busca"], "plataforma": i.get("plataforma") or ""}
    if q == "midia":
        return "controlar_som", {"acao": i["acao"]}
    if q == "volume":
        return "controlar_som", ({"acao": "volume", "nivel": i["nivel"]} if i.get("nivel") is not None else
                                 {"acao": "aumentar" if (i.get("delta") or 0) > 0 else "diminuir"})
    if q == "lembrete_cancelar" and (i.get("todos") or i.get("sobre")):
        m = re.search(r"\b(?:lembretes?|alarmes?|timers?) (?:de|do|da|dos|das|sobre) (.+)$", t)     # "todos os lembretes do dentista"
        return "cancelar_lembrete", {"assunto": i.get("sobre") or (m.group(1) if m else "todos")}
    return None


def da_regra(i: dict, sessao: str, frase: str = "") -> tuple[str, str] | None:
    """A pergunta, se esta intencao precisa do sim. None = a regra fixa segue."""
    c = _chamada(i, _limpo(frase))
    f = fx.CATALOGO.get(c[0]) if c else None
    if not f or not f.disponivel() or pm.decidir(f, c[1], pm.contexto(sessao)) not in (pm.PERGUNTA, pm.RECUSA):
        return None
    return agir.uma(*c, sessao)


def _intencao(pergunta: str, sessao: str) -> dict | None:
    from services import command_agent as ca, lembretes
    f = ca.Frase(pergunta)
    if re.search(r"\b(?:lembretes?|alarmes?|timers?)\b", f.t):
        t = re.sub(r"\bmeus (?=lembretes|alarmes|timers)", "", f.t)      # a regra fixa so le "todos os lembretes"
        i = lembretes.entender(t, original=t)
        return i if i and i["intent"] == "lembrete_cancelar" else None
    if pm.PERGUNTA not in pm.ajustes().values() or ca._pendente(sessao):
        return None
    from features.commands import normalizar_par, registrados
    v6 = normalizar_par(pergunta)[0]
    if any(p.fullmatch(v6) for c in registrados() for p in c.padroes):       # "abrir o globo" e a tela dela, nao um programa
        return None
    from services import construtor, pentest_voz, programador, ti
    if programador.entender(f.t, original=pergunta) or construtor.entender(f.t, original=pergunta) or \
            pentest_voz.entender(f.t, original=pergunta) or ti.entender(f.t, original=pergunta):
        return None
    return ca._r_abrir_e_tocar(f) or ca._r_midia(f.t) or ca._r_volume(f.t) or ca._r_tocar(f) or ca._r_abrir(f)


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > 200 or pm.contexto(sessao).prova:
        return None
    t = _limpo(pergunta)
    if _QUAIS.fullmatch(t):
        return _listar()
    if _PADRAO.fullmatch(t):
        if pm.contexto(sessao).celular:
            return ("Voltar ao padrão eu só faço pelo computador, senhor.",) * 2
        ok = pm.ajustar(list(pm.ajustes()), None)
        return (("Pronto, senhor. As permissões voltaram ao padrão." if ok else "Não consegui gravar esse ajuste, senhor."),) * 2
    if (m := next((m for r in _AFROUXA if (m := r.fullmatch(t))), None)):
        r = _afrouxar(m.group("x").strip(), sessao)
        return (r, r) if r else None
    if (m := next((m for r in _APERTA if (m := r.fullmatch(t))), None)):
        r = _apertar(m.group("x").strip())
        return (r, r) if r else None
    if agir.composto(pergunta):
        return None                                  # varios pedidos: quem pergunta e services/agir
    i = _intencao(pergunta, sessao)
    return da_regra(i, sessao, pergunta) if i else None
