"""Parceira de código: estado do git, resumo dos commits, testes e revisão dos projetos do Senhor.

    "como está o projeto açaí?" · "status do git"          branch, mudanças, commits não enviados, últimos testes
    "o que eu mudei hoje?" · "resume meus commits da semana"
    "roda os testes do açaí" · "resultado dos testes" · "para os testes"
    "revisa meu commit" · "revisa o que mudei"             regras e depois o modelo local
    "sugere uma mensagem de commit"                        só o texto

Só lê o git: nada aqui faz commit, push, reset ou checkout. Os projetos são os de
services/base_pessoal.projetos(): o nome dito escolhe um da lista, nunca vira caminho.
Os projetos que a própria Sexta-Feira criou (services/programador.py) têm os testes rodados e corrigidos por lá.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from extras._parceira_codigo import repositorio as git, revisao, testes
from services import base_pessoal
from services.ferramentas import Resultado, _norm, ferramenta

ESPERA_S = 10                   # passou disso, os testes seguem sozinhos e ela avisa
FOCO_S = 1800
MAX_PROJETOS = 12
_foco: dict[str, tuple[str, float]] = {}

# ── Entender ─────────────────────────────────────────────────────────────────

_X = r"(?:\s+(?:d[aeo]|n[ao]|pr[ao]|em|o|a)\s+(?:(?:meu|minha)\s+)?(?P<proj>(?:projeto|repositorio|repo)\b(?:\s+d[aeo]\b)?)?\s*(?P<x>[\w][\w.\-]*(?:\s+[\w.\-]+){0,3})?)?"
_FIM = r"(?:\s+(?:por favor|agora|ai|pra mim|para mim|de novo))*"
_QUANDO = r"(?P<quando>hoje|ontem|(?:n?[ae]sta |n?essa |da |na |d?esta |d?essa )?semana(?: passada)?|(?:n?este |n?esse |do |no |d?este |d?esse )?mes)"
_REGRAS = [(nome, re.compile(rf"(?:{rx}){_FIM}$")) for nome, rx in (
    ("resultado", rf"(?:(?:qual (?:foi )?|(?:me )?mostra |ver? )?o? ?resultado dos testes|(?:e )?os testes(?: (?:ja|todos))? (?:passaram|falharam|terminaram|acabaram|quebraram)){_X}"),
    ("resultado", r"(?:e )?os testes d[aeo] (?:projeto (?:d[aeo] )?)?(?P<x>[\w][\w.\-]*(?: [\w.\-]+){0,3}?) (?:ja )?(?:passaram|falharam|terminaram|acabaram|quebraram)"),
    ("parar", rf"(?:para|pare|parar|cancela|cancele|interromp[ea])(?: de rodar)? (?:os |esses )?testes{_X}"),
    ("testar", rf"(?:roda|rode|rodar|executa|execute|executar)(?: (?:os|todos|todos os|ai os|a suite de|novamente os|de novo os))? testes{_X}"),
    ("resumo", rf"(?:o que|oq) (?:que )?(?:eu )?(?:mudei|alterei|commitei|codei|programei)(?: (?:no |de )?codigo)? {_QUANDO}{_X}"),
    ("resumo", rf"(?:(?:me )?(?:resum[aeo]|lista|liste|mostra|mostre)|quais (?:foram|sao)) (?:os |dos |de |todos )*(?:meus )?commits(?: (?:de |feitos )?{_QUANDO})?{_X}"),
    ("estado", rf"(?:como (?:esta|ta|anda|estao|vai)|(?:me )?(?:mostra|diz|ve|ver)|qual(?: e)?)?\s*(?:o )?(?:(?:status|estado|situacao) (?:do |no )?)?(?P<git>git)(?: status)?{_X}"),
    ("estado", r"(?:como (?:esta|ta|anda|vai)|(?:(?:qual(?: e)?|(?:me )?(?:mostra|diz)) )?o? ?(?:status|estado|situacao) d)\s*[oa] (?:meu )?(?P<proj>projeto|repositorio|repo)(?: d[aeo])?(?: (?P<x>[\w][\w.\-]*(?: [\w.\-]+){0,3}))?"),
    ("estado", rf"(?P<git>(?:(?:tem|tenho|quais|quantos|ha) )?(?:algum |os )?commits? (?:nao enviados?|sem enviar|(?:pra|para) enviar|sem push|pendentes?)|em (?:que|qual) branch (?:eu )?(?:estou|to|ta|esta)|"
               rf"o que (?:ainda )?falta commitar|(?:eu )?esqueci de commitar(?: (?:algo|alguma coisa))?){_X}"),
    ("revisar", rf"(?:revis[aeo]r?|analis[ae]|faz (?:uma? )?(?:code )?(?:review|revisao) d[eoa]s?|da uma olhada n[oa]s?) (?P<alvo>(?:o |a |os |as |n[oa]s? |d[oa]s? |meus? |minhas? )*"
                rf"(?:ultimo commit|commit|diff|stage|staged|que (?:esta|ta) (?:no stage|staged)|(?:codigo )?que (?:eu )?(?:mudei|alterei|commitei)|mudancas|alteracoes)(?: (?:no codigo|do codigo|antes de commitar))?){_X}"),
    ("mensagem", rf"(?:(?:me )?(?:sugere|sugira|sugerir|cria|crie|gera|gere|escreve|escreva|faz|faca|da|de|pensa em) |qual (?:seria )?|que )?(?:um |uma )?(?:boa |nova |outra )?mensagem (?:de|do|pro|para o|para|pra) (?:esse |este |meu )?commit"
                 rf"(?: eu (?:uso|coloco|ponho))?{_X}"),
)]
_CITA = re.compile(r"\b(?:git|commits?|commitar|branch|testes|projeto|repositorio|repo|diff|stage[d]?|mudei|alterei|commitei|codei|programei|mudancas|alteracoes)\b")
_NAO_E_CODIGO = re.compile(r"\b(?:internet|rede|velocidade|hardware|pc|computador|microfone|mic|som|audio|camera|voz|seguranca|invasao|gpu|sistema)\b")


def _limpo(pergunta: str) -> str:
    t = re.sub(r"^(?:(?:ei|ok|oi) )?(?:friday|jarvis)\b[ ,.:!]*", "", _norm(pergunta))
    return re.sub(r"^(?:(?:por favor|voce pode|vc pode|pode|consegue)[ ,]+)+", "", t).strip(" .,!?")


def entender(pergunta: str) -> dict | None:
    """Só texto: não olha disco. -> {acao, x: nome dito, ...}"""
    if len(pergunta) > 200:
        return None
    t = _limpo(pergunta)
    if not _CITA.search(t):
        return None
    for acao, rx in _REGRAS:
        if m := rx.match(t):
            g = m.groupdict()
            x = re.sub(rf"{_FIM}$", "", (g.get("x") or "").strip())
            if re.search(r"\b(?:e|que|para|pra|depois|me)\b", x):
                return None                      # dois pedidos numa frase: as ferramentas cuidam
            return {"acao": acao, "x": x, "claro": bool(g.get("proj") or g.get("git")) or acao == "mensagem",
                    "quando": g.get("quando") or "", "alvo": g.get("alvo") or ""}
    return None


def _projetos() -> list[dict]:
    return [p for p in base_pessoal.projetos() if p["pasta"]]


def _do_foco(sessao: str) -> dict | None:
    nome, quando = _foco.get(sessao, ("", 0.0))
    return next((p for p in _projetos() if p["nome"] == nome), None) if time.time() - quando < FOCO_S else None


def _achar(x: str) -> dict | None:
    p = base_pessoal.achar_projeto(x)
    return p if p and p["pasta"] else None


def _plano(pergunta: str, sessao: str) -> dict | None:
    """O pedido com o projeto já escolhido. None = não é comigo, a conversa segue."""
    i = entender(pergunta)
    if not i:
        return None
    if i["x"]:
        i["p"] = _achar(i["x"])
        if not i["p"] and (not i["claro"] and i["acao"] != "testar" or _NAO_E_CODIGO.search(i["x"])
                           or i["acao"] == "estado" and base_pessoal.achar_projeto(i["x"])):
            return None                          # "o que eu mudei hoje na agenda"; projeto que é só uma nota
    else:
        i["p"] = _do_foco(sessao)
        if i["acao"] == "estado" and not i["p"] and "git" not in _limpo(pergunta) and not re.search(r"commit|branch", _limpo(pergunta)):
            return None                          # "como está o projeto?" sem saber qual
    if i["acao"] == "parar" and not testes.rodando():
        return None
    return i


# ── Estado ───────────────────────────────────────────────────────────────────

_LETRA = (("conflitos", "conflito"), ("staged", "no stage"), ("mudados", "mudou"), ("novos", "novo"))


def _s(n: int, um: str, varios: str) -> str:
    return f"{n} {um if n == 1 else varios}"


def _ha(ts: float) -> str:
    s = max(0, time.time() - ts)
    if s < 3600:
        return f"há {_s(max(1, int(s / 60)), 'minuto', 'minutos')}"
    return f"há {_s(int(s / 3600), 'hora', 'horas')}" if s < 86400 else f"há {_s(int(s / 86400), 'dia', 'dias')}"


def _ultimos_testes(p: dict, e: git.Estado | None) -> str:
    u = testes.ultima(Path(p["pasta"]))
    if (r := testes.rodando()) and str(r.pasta) == p["pasta"]:
        return "rodando agora"
    if not u:
        return "ainda não rodei"
    mudou = e and (e.commit != u["commit"] or any(_mexido(Path(p["pasta"]) / a) > u["quando"] for a in e.abertos[:200]))
    return f"{u['resumo']} ({_ha(u['quando'])}{', mas o código mudou depois' if mudou else ''})"


def _mexido(a: Path) -> float:
    try:
        return a.stat().st_mtime
    except OSError:
        return 0.0


def _de_um(p: dict) -> tuple[str, str]:
    nome, pasta = p["nome"], Path(p["pasta"])
    falta = base_pessoal.pendencias(p)
    extra = [f"Pendências anotadas: {len(falta)}"] if falta else []
    if not git.tem_git(pasta):
        return ("\n".join([f"{nome}: não usa git", f"Testes: {_ultimos_testes(p, None)}", *extra]),
                f"O {nome} não usa git, senhor. Testes: {_ultimos_testes(p, None)}.")
    e = git.estado(pasta)
    linhas = [f"{nome} (branch {e.branch})"]
    if e.abertos:
        linhas.append(f"Sem commit: {_s(len(e.abertos), 'arquivo', 'arquivos')}")
        for campo, rotulo in _LETRA:
            nomes = getattr(e, campo)
            linhas += [f"  {rotulo}: {n}" for n in nomes[:8]] + ([f"  {rotulo}: e mais {len(nomes) - 8}"] if len(nomes) > 8 else [])
    else:
        linhas.append("Sem commit: nada, está tudo salvo no git")
    linhas.append("Não enviados: " + (_s(e.enviar, "commit", "commits") if e.remoto else "este projeto não tem repositório remoto"))
    if e.baixar:
        linhas.append(f"Para baixar: {_s(e.baixar, 'commit', 'commits')} (pelo último fetch)")
    linhas.append(f"Último commit: {e.ultimo[:120]} ({_ha(e.ultimo_quando)})" if e.commit else "Último commit: nenhum ainda")
    linhas.append(f"Testes: {_ultimos_testes(p, e)}")
    partes = [_s(len(e.abertos), "arquivo sem commit", "arquivos sem commit") if e.abertos else "tudo commitado"]
    if e.conflitos:
        partes.append(_s(len(e.conflitos), "conflito para resolver", "conflitos para resolver"))
    if e.enviar:
        partes.append(_s(e.enviar, "commit para enviar", "commits para enviar"))
    return "\n".join(linhas + extra), f"O {nome} está na branch {e.branch}, com {' e '.join(partes) if len(partes) < 3 else ', '.join(partes)}, senhor."


def _de_todos() -> tuple[str, str]:
    com_git = [p for p in _projetos() if git.tem_git(Path(p["pasta"]))][:MAX_PROJETOS]
    if not com_git:
        return ("Não achei nenhum projeto com git nas suas pastas de projetos, senhor.",) * 2
    linhas, abertos = [], []
    for p in com_git:
        try:
            e = git.estado(Path(p["pasta"]))
        except git.ErroGit as erro:
            linhas.append(f"- {p['nome']}: {erro}")
            continue
        partes = ([_s(len(e.abertos), "arquivo sem commit", "arquivos sem commit")] if e.abertos else []) + \
                 ([_s(e.enviar, "commit para enviar", "commits para enviar")] if e.enviar else [])
        if partes:
            abertos.append(f"{p['nome']}, {' e '.join(partes)}")
        linhas.append(f"- {p['nome']} ({e.branch}): {', '.join(partes) or 'em dia'}")
    fala = (f"{_s(len(abertos), 'projeto tem', 'projetos têm')} trabalho em aberto, senhor: " + "; ".join(abertos[:3]) + ("; e outros" if len(abertos) > 3 else "") + "."
            if abertos else "Não vi nada em aberto no git, senhor." if any("em dia" in li for li in linhas) else "Não consegui ler o git dos projetos, senhor.")
    return "Git dos projetos:\n" + "\n".join(linhas), fala


def _estado(i: dict, sessao: str) -> tuple[str, str]:
    return _de_um(i["p"]) if i["p"] else _de_todos()


# ── Commits ──────────────────────────────────────────────────────────────────

def _periodo(quando: str) -> tuple[datetime, datetime | None, str]:
    hoje = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if "ontem" in quando:
        return hoje - timedelta(days=1), hoje - timedelta(seconds=1), "ontem"
    if "passada" in quando:
        segunda = hoje - timedelta(days=hoje.weekday())
        return segunda - timedelta(days=7), segunda - timedelta(seconds=1), "na semana passada"
    if "mes" in quando:
        return hoje - timedelta(days=30), None, "nos últimos 30 dias"
    if "hoje" in quando:
        return hoje, None, "hoje"
    return hoje - timedelta(days=7), None, "nos últimos 7 dias"


def _resumo(i: dict, sessao: str) -> tuple[str, str]:
    desde, ate, rotulo = _periodo(i["quando"])
    alvos = [i["p"]] if i["p"] and i["x"] else _projetos()[:MAX_PROJETOS]
    linhas, falas, total, outros, mais, menos, falhas = [], [], 0, 0, 0, 0, []
    for p in alvos:
        pasta = Path(p["pasta"])
        if not git.tem_git(pasta):
            continue
        try:
            todos, quem = git.commits(pasta, desde, ate), git.eu(pasta)
            abertos = [a for a in git.estado(pasta).abertos if _mexido(pasta / a) >= desde.timestamp()] if not ate else []
        except git.ErroGit as e:
            falhas.append(f"- {p['nome']}: {e}")
            continue
        meus = [c for c in todos if not quem or c.email.lower() in quem or c.autor.lower() in quem]
        outros += len(todos) - len(meus)
        if not meus and not abertos:
            continue
        total += len(meus)
        mais, menos = mais + sum(c.mais for c in meus), menos + sum(c.menos for c in meus)
        linhas.append(f"{p['nome']}: {_s(len(meus), 'commit', 'commits')}" + (f", +{sum(c.mais for c in meus)} -{sum(c.menos for c in meus)} linhas" if meus else ""))
        linhas += [f"- {datetime.fromtimestamp(c.quando):%d/%m %H:%M} {c.titulo[:110]}" for c in meus[:12]]
        if len(meus) > 12:
            linhas.append(f"- e mais {len(meus) - 12}")
        focos = Counter(a for c in meus for a in dict.fromkeys(c.arquivos)).most_common(3)
        if len(meus) > 1 and focos and focos[0][1] > 1:
            linhas.append("  Mais mexidos: " + ", ".join(f"{a} ({n}x)" for a, n in focos if n > 1))
        if abertos:
            linhas.append(f"  Sem commit: {', '.join(abertos[:6])}" + (f" e mais {len(abertos) - 6}" if len(abertos) > 6 else ""))
        falas.append(f"{p['nome']}, {_s(len(meus), 'commit', 'commits')}" if meus else f"{p['nome']}, {_s(len(abertos), 'arquivo ainda sem commit', 'arquivos ainda sem commit')}")
    nota = [f"({_s(outros, 'commit de outra pessoa ficou', 'commits de outras pessoas ficaram')} de fora)"] if outros else []
    onde = f" no {i['p']['nome']}" if i["p"] and i["x"] else ""
    if not linhas:
        txt = f"Não achei mudanças suas{onde} {rotulo}, senhor."
        return "\n".join([txt, *nota, *falhas]), txt
    cab = f"{rotulo[0].upper()}{rotulo[1:]}{onde}: {_s(total, 'commit', 'commits')}" + (f", +{mais} -{menos} linhas" if total else "")
    destaque = f" O último: {next(li for li in linhas if re.match(r'- .{11} ', li))[14:94]}." if total and len(falas) == 1 else ""
    return ("\n".join([cab, "", *linhas, *nota, *falhas]),
            f"{rotulo[0].upper()}{rotulo[1:]} o senhor mexeu em {_s(len(falas), 'projeto', 'projetos')}: " + "; ".join(falas[:4]) + "." + destaque)


# ── Testes ───────────────────────────────────────────────────────────────────

def _qual() -> tuple[str, str]:
    nomes = [p["nome"] for p in _projetos()[:6]]
    if not nomes:
        return ("Não achei nenhum projeto nas suas pastas de projetos, senhor.",) * 2
    return (f"De qual projeto, senhor? Diga, por exemplo: “roda os testes do {nomes[0]}”.\nMais recentes: {', '.join(nomes)}", "De qual projeto, senhor?")


def _testar(i: dict, sessao: str) -> tuple[str, str]:
    p = i["p"] or (_projetos()[0] if len(_projetos()) == 1 else None)
    if not p:
        return _qual()
    r = testes.comecar(p["nome"], Path(p["pasta"]))
    if r is None:
        return (f"Ainda estou rodando os testes do {testes.rodando().nome if testes.rodando() else 'outro projeto'}, senhor. É um de cada vez.",) * 2
    if testes.esperar(r, ESPERA_S):
        return r.card, r.fala
    txt = f"Os testes do {p['nome']} estão rodando, senhor. Aviso quando terminarem."
    return f"{txt}\nPara interromper: “para os testes”.", txt


def _resultado(i: dict, sessao: str) -> tuple[str, str]:
    r = testes.rodando()
    if r and (not i["p"] or str(r.pasta) == i["p"]["pasta"]):
        return (f"Os testes do {r.nome} ainda estão rodando, senhor, {_ha(r.inicio)}.",) * 2
    u = testes.ultima(Path(i["p"]["pasta"]) if i["p"] else None)
    if not u:
        return (f"Ainda não rodei os testes{' do ' + i['p']['nome'] if i['p'] else ''}, senhor.",) * 2
    return f"{u['card']}\nRodados {_ha(u['quando'])}.", u["fala"]


def _parar(i: dict, sessao: str) -> tuple[str, str]:
    r = testes.parar()
    if not r:
        return ("Não há testes rodando agora, senhor.",) * 2
    r.pronto.wait(5)
    if not r.pronto.is_set():
        return (f"Mandei parar os testes do {r.nome}, senhor, mas eles ainda não fecharam.",) * 2
    # se acabou antes de o pedido chegar, o card é o resultado de verdade
    return r.card, r.fala


# ── Revisão ──────────────────────────────────────────────────────────────────

def _para_revisar(i: dict, aberto: bool) -> dict | None:
    """Sem nome dito: o do assunto; senão o mais recente (com mudança aberta, se é disso que se trata)."""
    if i["p"]:
        return i["p"]
    com_git = [p for p in _projetos() if git.tem_git(Path(p["pasta"]))][:MAX_PROJETOS]
    if aberto:
        for p in com_git:
            try:
                if git.estado(Path(p["pasta"])).abertos:
                    return p
            except git.ErroGit:
                continue
    return com_git[0] if com_git else None


_ONDE = {"commit": "último commit", "staged": "o que está no stage", "aberto": "mudanças ainda sem commit"}


def _revisar(i: dict, sessao: str) -> tuple[str, str]:
    alvo = i["alvo"]
    qual = "staged" if "stage" in alvo else "commit" if re.search(r"commit\b|commitei", alvo) and "antes" not in alvo else "aberto"
    p = _para_revisar(i, qual != "commit")
    if not p:
        return ("Não achei nenhum projeto com git para revisar, senhor.",) * 2
    pasta, nome = Path(p["pasta"]), p["nome"]
    if not git.tem_git(pasta):
        return (f"O {nome} não usa git, então não tenho o que comparar, senhor.",) * 2
    arqs, cortado = git.mudancas(pasta, qual)
    nota = ""
    if not arqs and qual != "commit":
        nota = "Não há nada no stage; revisei o último commit." if qual == "staged" else "Não há mudança sem commit; revisei o último commit."
        qual = "commit"
        arqs, cortado = git.mudancas(pasta, qual)
    if not arqs:
        return (f"O {nome} ainda não tem mudanças para revisar, senhor.",) * 2
    achados = revisao.regras(arqs)
    do_modelo, aviso = revisao.modelo(arqs)
    ja = {a.onde for a in achados if a.onde}
    do_modelo = [a for a in do_modelo if a.onde not in ja]
    titulo = f"Revisão do {nome}: {_ONDE[qual]}" + (f" ({git.estado(pasta).ultimo[:80]})" if qual == "commit" else "")
    linhas = [titulo, f"{_s(len(arqs), 'arquivo', 'arquivos')}, +{sum(len(a.postas) for a in arqs)} -{sum(a.tiradas for a in arqs)} linhas"]
    for rotulo, lista in (("Resolver antes de enviar", [a for a in achados if a.grave]), ("Olhar", [a for a in achados if not a.grave]),
                          ("Sugestões do modelo local (confira, ele erra)", do_modelo)):
        if lista:
            linhas += ["", f"{rotulo}:"] + [f"- {a.onde + ': ' if a.onde else ''}{a.texto}" for a in lista]
    if not achados and not do_modelo:
        linhas += ["", "Nada a apontar."]
    avisos = [x for x in (nota, aviso, "O diff é grande e veio cortado." if cortado else "") if x]
    graves = [a for a in achados if a.grave]
    n = len(achados) + len(do_modelo)
    fala = f"Revisei {'o último commit' if qual == 'commit' else 'as mudanças'} do {nome}, senhor. "
    fala += (f"Atenção: {graves[0].texto}" + (f", em {graves[0].onde.split('/')[-1].split(':')[0]}" if graves[0].onde else "") + "." if graves
             else f"{_s(n, 'ponto', 'pontos')} para olhar, na tela." if n else "Não vi nada a apontar.")
    return "\n".join(linhas + ([""] + avisos if avisos else [])), fala


def _mensagem(i: dict, sessao: str) -> tuple[str, str]:
    p = _para_revisar(i, True)
    if not p:
        return ("Não achei nenhum projeto com git, senhor.",) * 2
    pasta, nome = Path(p["pasta"]), p["nome"]
    if not git.tem_git(pasta):
        return (f"O {nome} não usa git, senhor.",) * 2
    e = git.estado(pasta)
    if not e.abertos:
        return (f"Não há nada para commitar no {nome}, senhor.",) * 2
    arqs, _ = git.mudancas(pasta, "staged" if e.staged else "aberto")
    if not arqs:
        return (f"Não consegui ler as mudanças do {nome}, senhor.",) * 2
    msg = revisao.mensagem(arqs, git.titulos(pasta) if e.commit else [])
    graves = [a for a in revisao.regras(arqs) if a.grave]
    linhas = [f"Mensagem para o {nome}:", "", f"    {msg}", "",
              f"Vale para {'o que está no stage' if e.staged else 'todas as mudanças'} ({_s(len(arqs), 'arquivo', 'arquivos')}). Não fiz o commit."]
    linhas += [f"Antes, resolva: {a.onde + ': ' if a.onde else ''}{a.texto}" for a in graves]
    return "\n".join(linhas), f"Sugiro: {msg}. Não fiz o commit, senhor." + (f" Antes, veja: {graves[0].texto}." if graves else "")


# ── Ganchos ──────────────────────────────────────────────────────────────────

_FAZER = {"estado": _estado, "resumo": _resumo, "testar": _testar, "resultado": _resultado, "parar": _parar,
          "revisar": _revisar, "mensagem": _mensagem}
PASSO = "Olhando o projeto"
_NA_HORA = {"estado", "resumo", "resultado", "parar"}


def traduzir(pergunta: str, sessao: str) -> str | None:
    """"executa os testes" seria lido como "abrir o programa os testes"."""
    i = entender(pergunta)
    return re.sub(r"\bexecut(?:a|e|ar)\b", "roda", pergunta, count=1, flags=re.I) if i and i["acao"] == "testar" else None


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    """Git local, sem modelo. Antes dos comandos: "como está o projeto sistema-x" viraria uso de CPU."""
    i = entender(pergunta)
    return responder(pergunta, sessao) if i and i["acao"] in _NA_HORA else None


def serve(pergunta: str, sessao: str) -> bool:
    return _plano(pergunta, sessao) is not None


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    i = _plano(pergunta, sessao)
    if not i:
        return None
    if i["x"] and not i["p"]:
        nomes = ", ".join(p["nome"] for p in _projetos()[:8])
        txt = f"Não achei o projeto “{i['x']}”, senhor."
        return txt + (f"\nOs que eu vejo: {nomes}" if nomes else ""), txt
    if i["acao"] in ("testar", "parar") and (sessao or "").startswith("prova-"):
        return ("A prova só pergunta: não rodo testes nela.",) * 2
    try:
        r = _FAZER[i["acao"]](i, sessao)
    except git.ErroGit as e:
        return (f"Não consegui ler o git{' do ' + i['p']['nome'] if i['p'] else ''}, senhor: {e}.",) * 2
    if i["p"]:
        _foco[sessao] = (i["p"]["nome"], time.time())
    return r


# Para pedidos compostos ("vê o git do açaí e me lembra às 9h de commitar").

@ferramenta("ver_projeto", "Estado de um projeto de código do Senhor: branch, arquivos sem commit, commits não enviados e testes.",
            {"projeto": {"type": "string", "description": "nome do projeto; vazio = todos"}}, acao=False, rotulo="Olhando o projeto",
            quando=r"\b(?:git|commits?|commitar|branch|repositorio)\b")
def ver_projeto(projeto: str = "") -> Resultado:
    p = _achar(projeto) if projeto.strip() else None
    if projeto.strip() and not p:
        return Resultado(False, f"Não achei o projeto “{projeto[:60]}”, senhor.")
    try:
        return Resultado(True, *(_de_um(p) if p else _de_todos()))
    except git.ErroGit as e:
        return Resultado(False, f"Não consegui ler o git, senhor: {e}.")


@ferramenta("rodar_testes", "Roda os testes de um projeto de código do Senhor.", {"projeto": {"type": "string"}}, acao=True,
            rotulo="Rodando os testes", obrigatorios=("projeto",), quando=r"\btestes d[aeo]\b")
def rodar_testes(projeto: str) -> Resultado:
    p = _achar(projeto)
    if not p:
        return Resultado(False, f"Não achei o projeto “{projeto[:60]}”, senhor.")
    return Resultado(True, *_testar({"p": p}, ""))
