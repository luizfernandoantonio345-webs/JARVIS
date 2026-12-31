"""Cacadora de vagas: procura, compara com o perfil, guarda e adapta o curriculo.

    "minha área é backend Python, júnior, remoto ou BH"   grava o perfil (arquivo editável)
    "procura vagas pra mim"  "tem vaga nova?"             busca e lê páginas públicas
    "me fala mais da segunda"  "salva a primeira"  "descarta a segunda"  "me candidatei nessa"
    "minhas candidaturas"  "vagas salvas"  "me avisa de vaga nova"
    "adapta meu currículo pra essa vaga"  "faz a mensagem de candidatura"

Nunca se candidata nem envia nada: o maximo e um rascunho e um arquivo novo.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta

import extras
from services.ferramentas import Resultado, ferramenta

from ._vagas import curriculo as cv
from ._vagas import busca, encaixe, guarda, pagina
from ._vagas import perfil as pf
from ._vagas import frases as fr

log = logging.getLogger("jarvis.vagas")

NOME = "vagas"
PASSO = "Cuidando das vagas"
# O historico pode ir a um modelo da nuvem; perfil e curriculo ficam so na tela.
HISTORICO = "Cuidei do pedido sobre vagas de emprego; o conteúdo ficou só na tela."
MAX_TELA = 8
LISTA_S = 900
TURNOS = 8
NOTA_AVISO = 60


@dataclass
class Conversa:
    ids: list[int] = field(default_factory=list)
    foco: int = 0
    ate: float = 0.0
    turnos: int = 0
    espera: str = ""                             # "descarta a {} vaga": falta dizer qual


_conversas: dict[str, Conversa] = {}


def _da(sessao: str) -> Conversa:
    if len(_conversas) > 50:
        _conversas.pop(next(iter(_conversas)))
    c = _conversas.setdefault(sessao, Conversa())
    if time.time() > c.ate or c.turnos > TURNOS:
        c.ids, c.foco, c.espera = [], 0, ""
    return c


def _lembrar(sessao: str, ids: list[int] | None = None, foco: int = 0) -> None:
    c = _da(sessao)
    if ids is not None:
        c.ids, c.foco = ids, ids[0] if len(ids) == 1 else 0
    c.foco = foco or c.foco
    c.ate, c.turnos, c.espera = time.time() + LISTA_S, 0, ""


# ── Qual vaga ────────────────────────────────────────────────────────────────

def _prova(sessao: str) -> bool:
    return (sessao or "").startswith("prova-")


def _nomeia(m: re.Match) -> bool:
    return any(m.group(g) for g in ("v1", "v2"))


def _quais(m: re.Match, sessao: str, refazer: str) -> list[dict] | str | None:
    """As vagas da frase; texto = pergunta; None = a frase nao e sobre vaga."""
    c = _da(sessao)
    if m.group("nome"):
        achadas = guarda.por_nome(m.group("nome"))
        if len(achadas) == 1:
            return achadas
        if not achadas:
            return "Não achei essa vaga entre as que já vi, senhor."
        _lembrar(sessao, [v["id"] for v in achadas[:MAX_TELA]])
        c.espera = refazer
        return "Tenho mais de uma, senhor. Qual delas?\n" + "\n".join(f"{i}. {_nome(v)}" for i, v in enumerate(achadas[:MAX_TELA], 1))
    if not c.ids and not c.foco:
        return "De qual vaga, senhor? Peça “procura vagas pra mim” ou diga o nome da empresa." if _nomeia(m) else None
    if (o := m.group("ord")):
        posicoes = [len(c.ids) if p.startswith("ultim") else int(re.sub(r"\D", "", p)) if re.search(r"\d", p) else fr.ORDS.index(p[:-1]) + 1
                    for p in re.findall(fr.ORD, o)]
        if any(not 1 <= p <= len(c.ids) for p in posicoes):
            return f"A lista tem {len(c.ids)} vaga{'s' if len(c.ids) != 1 else ''}, senhor."
        return guarda.pegar([c.ids[p - 1] for p in dict.fromkeys(posicoes)])
    if c.foco:
        return guarda.pegar([c.foco])
    c.espera = refazer
    return "Qual delas, senhor? A primeira, a segunda...?"


def _nome(v: dict) -> str:
    return v["titulo"] + (f", {v['empresa']}" if v["empresa"] else "")


# ── Ganchos ──────────────────────────────────────────────────────────────────

def traduzir(pergunta: str, sessao: str) -> str | None:
    """"a segunda", depois de "Qual delas, senhor?", vira o pedido inteiro."""
    c = _conversas.get(sessao)
    if not c or not c.espera or len(pergunta) > 40 or _prova(sessao):
        return None
    m = re.match(rf"^(?:e )?(?:a |n?a )?({fr.ORD})(?: vaga)?$", fr.limpar(pergunta))
    if not m or not _da(sessao).espera:
        return None
    n = len(c.ids) if m.group(1).startswith("ultim") else next((i for i, o in enumerate(fr.ORDS, 1) if m.group(1).startswith(o)), 0) or int(re.sub(r"\D", "", m.group(1)) or 0)
    return c.espera.format(fr.ORD_FALA[n - 1]) if 1 <= n <= 8 else None


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if _prova(sessao) or len(pergunta) > 400 or "\n" in pergunta:
        return None
    if sessao in _conversas:
        _conversas[sessao].turnos += 1
    if fr.URL.search(pergunta):
        return None
    t = fr.limpar(pergunta)
    if (p := pf.do_que_disse(pergunta)):
        return _gravar_perfil(p, sessao)
    if fr.CRIA_PERFIL.match(t):
        if pf.arquivo().exists():
            return f"Seu perfil já existe, senhor:\n{pf.mostrar(pf.ler())}\n\nEdite em {pf.arquivo()}", "Seu perfil profissional já existe, senhor. Está na tela."
        return _gravar_perfil(pf.Perfil(), sessao)
    if fr.VER_PERFIL.match(t):
        if not pf.arquivo().exists():
            return (_SEM_PERFIL,) * 2
        return f"Seu perfil profissional, senhor:\n{pf.mostrar(pf.ler())}\n\nEdite em {pf.arquivo()}", "Seu perfil profissional está na tela, senhor."
    if fr.DESLIGA.match(t):
        guarda.ajuste("avisar", "0")
        return ("Certo, não aviso mais de vaga nova, senhor.",) * 2
    if fr.LIGA.match(t):
        if pf.ler().vazio():
            return (_SEM_PERFIL,) * 2
        guarda.ajuste("avisar", "1")
        return (f"Combinado, senhor: procuro uma vez por dia, depois das {_hora()}h, e só aviso se aparecer vaga nova que combine.",) * 2
    if (m := fr.LISTAR.match(t)):
        qual = "candidatada" if m.group("c") or m.group("c2") or m.group("c3") else "descartada" if m.group("s") == "descartadas" else "salva"
        return _listar(qual, sessao)
    for estado, rx in fr.MARCA:
        if (m := rx.match(t)):
            vs = _quais(m, sessao, fr.VERBO[estado])
            return (vs, vs) if isinstance(vs, str) else _marcar(vs, estado, sessao) if vs else None
    # referencias (vem antes) troca "me fala mais da segunda" pelo titulo que estava na lista
    if (m := re.match(r"^explica “(.+?) \((?:nota \d+ de 100|sem nota)\)”$", pergunta)):
        vs = [v for v in guarda.pegar(_da(sessao).ids) if v["titulo"] == m.group(1)]
        return _detalhes(vs[0], sessao) if vs else None
    if (m := fr.DETALHE.match(t)):
        vs = _quais(m, sessao, "me fala mais da {} vaga")
        return (vs, vs) if isinstance(vs, str) else _detalhes(vs[0], sessao) if vs else None
    return None


def _pedido_lento(pergunta: str) -> tuple[str, object] | None:
    if len(pergunta) > 600:
        return None
    if (u := fr.URL.search(pergunta)):
        t = fr.limpar(fr.URL.sub("", pergunta))
        if not fr.COM_URL.search(t) or len(t) > 120:
            return None
        return "link", (u.group(0).rstrip(").,;"), "cv" if re.search(r"\b(?:curriculo|cv)\b", t) else "ver")
    t = fr.limpar(pergunta)
    for nome, rx in (("cv", fr.ADAPTA), ("mensagem", fr.MENSAGEM)):
        if (m := rx.match(t)):
            return nome, m
    b = fr.pede_busca(t)
    return ("busca", b) if b else None


def serve(pergunta: str, sessao: str) -> bool:
    if _prova(sessao) or not (p := _pedido_lento(pergunta)):
        return False
    if p[0] in ("cv", "mensagem"):               # "faz um curriculo pra ela": sem vaga na conversa, nao e comigo
        c = _da(sessao)
        return bool(c.ids or c.foco or _nomeia(p[1]) or p[0] == "mensagem")
    return True


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    p = _pedido_lento(pergunta)
    if not p:
        return None
    tipo, x = p
    if tipo == "busca":
        return _procurar(x, sessao)
    if tipo == "link":
        return _do_link(*x, sessao)
    if tipo == "mensagem" and not any(x.group(g) for g in ("ord", "v2", "essa")):
        c = _da(sessao)
        vs = guarda.pegar([c.foco]) if c.foco else "De qual vaga, senhor? Diga, por exemplo, “faz a mensagem de candidatura da segunda vaga”."
    else:
        vs = _quais(x, sessao, "adapta meu currículo pra {} vaga" if tipo == "cv" else "faz a mensagem de candidatura da {} vaga")
    if not vs or isinstance(vs, str):
        return (vs, vs) if vs else None
    return _adaptar(vs[0], sessao) if tipo == "cv" else _mensagem(vs[0], sessao)


# ── Perfil ───────────────────────────────────────────────────────────────────

_SEM_PERFIL = "Ainda não tenho o seu perfil, senhor. Diga, por exemplo: “minha área é backend Python, júnior, remoto ou BH”."


def _uma(nome: str, args: dict, sessao: str) -> tuple[str, str]:
    from services import agir
    return agir.uma(nome, args, sessao)          # registra no historico e vale "desfaz isso"


_NUNCA = r"(?!)"                                 # ferramenta so desta casa: o modelo nunca a ve


@ferramenta("gravar_perfil", "Grava o perfil profissional.", {"perfil": {"type": "object"}}, acao=True, rotulo="Gravando o perfil", quando=_NUNCA)
def gravar_perfil(perfil: dict | None = None) -> Resultado:
    p = pf.Perfil(**(perfil or {}))
    voltar = pf.gravar(p)
    if p == pf.Perfil():
        return Resultado(True, f"Criei o modelo em {pf.arquivo()}, senhor. Preencha lá, ou me diga: “minha área é ...”.",
                         "Criei o modelo do seu perfil profissional nas suas notas, senhor.", voltar)
    return Resultado(True, f"Perfil gravado, senhor:\n{pf.mostrar(pf.ler())}\n\nEdite quando quiser em {pf.arquivo()}",
                     "Gravei seu perfil profissional, senhor. Quer que eu procure vagas? É só pedir.", voltar)


def _gravar_perfil(p: pf.Perfil, sessao: str) -> tuple[str, str]:
    return _uma("gravar_perfil", {"perfil": asdict(p)}, sessao)


# ── Procurar ─────────────────────────────────────────────────────────────────

def _linha(i: int, v: dict) -> str:
    partes = [v["empresa"] or "empresa não informada", " em ".join(x for x in (v["modalidade"], v["local"]) if x) or "local não informado",
              "/".join(v["niveis"]) or "nível não informado", f"publicada em {cv.data_br(v['data'])}" if v["data"] else "sem data"]
    nota = f"nota {v['nota']} de 100" if v["nota"] is not None else "sem nota"
    return "\n".join(x for x in (f"{i}. {v['titulo']} ({nota})", f"   {' · '.join(partes)}",
                                 f"   Tem: {', '.join(v['tem'])}" if v["tem"] else "", f"   Falta: {', '.join(v['faltam'])}" if v["faltam"] else "",
                                 f"   Por quê: {v['motivo']}", f"   {v['url']}") if x)


def _rodape(r: busca.Rodada) -> str:
    partes = []
    if r.golpes:
        partes.append("Cuidado, com cara de golpe (descartei):\n" + "\n".join(f"- {t}: {m}" for t, m in r.golpes[:5]))
    if r.fora:
        partes.append("Deixei de fora: " + "; ".join(f"{n} ({m})" for m, n in r.fora.most_common(5)) + ".")
    if r.pulados:
        por: dict[str, list[str]] = {}
        for (site, motivo) in r.pulados:
            por.setdefault(motivo, []).append(site)
        partes.append("Pulei: " + "; ".join(f"{', '.join(dict.fromkeys(s))} ({m})" for m, s in list(por.items())[:4]) + ".")
    partes.append("Comparei com o seu perfil" + (f" e com {r.curriculo.name}." if r.curriculo else "; não achei seu currículo nas suas pastas."))
    return "\n\n".join(partes)


def _procurar(b: fr.Busca, sessao: str) -> tuple[str, str]:
    p = pf.ler()
    if b.area:                                   # "procura vaga de backend java": vale so para esta busca
        p = replace(p, area=b.area, niveis=pf._niveis(b.area) or p.niveis)
    if p.vazio():
        return (_SEM_PERFIL,) * 2
    r = busca.rodada(p)
    if not r.achou_algo:
        return ("Não consegui pesquisar agora, senhor. Pode ser a internet ou o buscador; tente de novo daqui a pouco.",) * 2
    if b.so_novas:
        novas = {v["id"] for v in guarda.novas()}
        achadas = [v for v in r.vagas if v["id"] in novas] or ([] if b.area else guarda.novas())
    else:
        achadas = [v for v in r.vagas if v["estado"] in ("vista", "salva")]
    achadas = achadas[:MAX_TELA]
    if not achadas:
        txt = "Nenhuma vaga nova que combine com o senhor." if b.so_novas else "Não achei vaga que combine com o seu perfil agora, senhor."
        return f"{txt}\n\n{_rodape(r)}", txt + (" Descartei uma suspeita de golpe." if r.golpes else "")
    ids = [v["id"] for v in achadas]
    _lembrar(sessao, ids)
    guarda.mostradas(ids)
    n = len(ids)
    cab = f"Achei {n} vaga{'s' if n > 1 else ''}{(' novas' if n > 1 else ' nova') if b.so_novas else ''}, senhor"
    fala = f"{cab}. A que mais combina é {_nome(achadas[0])}" + (f", nota {achadas[0]['nota']}." if achadas[0]["nota"] is not None else ".")
    return f"{cab}:\n\n" + "\n\n".join(_linha(i, v) for i, v in enumerate(achadas, 1)) + f"\n\n{_rodape(r)}", \
        fala + (" E descartei uma com cara de golpe." if r.golpes else "") + (" As outras estão na tela." if n > 1 else "")


def _do_link(url: str, fazer: str, sessao: str) -> tuple[str, str]:
    try:
        final, html = pagina.baixar(url)
    except pagina.Pulado as e:
        return (f"Não li essa página, senhor: {e}.",) * 2
    vs = pagina.extrair(html, final)
    if len(vs) != 1:
        return ("Essa página não parece ser de uma vaga só, senhor. Mande o link da vaga.",) * 2
    p = pf.ler()
    e = encaixe.calcular(asdict(vs[0]), p, busca.o_que_sabe(p, busca.do_curriculo(p)[1]))
    motivo = encaixe.golpe(f"{vs[0].titulo}\n{vs[0].texto}")
    v = guarda.guardar(vs[0], e, "golpe" if motivo else "vista")
    if motivo:
        return (f"Cuidado, senhor: essa vaga tem cara de golpe, porque {motivo}. Eu não mandaria nada para eles.",) * 2
    guarda.mostradas([v["id"]])
    _lembrar(sessao, [v["id"]])
    return _adaptar(v, sessao) if fazer == "cv" else _detalhes(v, sessao)


# ── Guardar ──────────────────────────────────────────────────────────────────

@ferramenta("marcar_vaga", "Muda o estado de uma vaga.", {"vagas": {"type": "array", "items": {"type": "integer"}}, "estado": {"type": "string"}},
            acao=True, rotulo="Anotando a vaga", obrigatorios=("vagas", "estado"), quando=_NUNCA)
def marcar_vaga(vagas: list, estado: str) -> Resultado:
    vs = guarda.pegar([int(i) for i in vagas])
    if not vs or estado not in guarda.ESTADOS:
        return Resultado(False, "Não achei essa vaga, senhor.")
    antes = guarda.marcar([v["id"] for v in vs], estado)
    nomes = "; ".join(_nome(v) for v in vs)
    txt = {"descartada": f"Descartei: {nomes}. Não mostro de novo.", "salva": f"Salvei: {nomes}.",
           "candidatada": f"Anotei sua candidatura: {nomes}."}[estado]
    return Resultado(True, txt, txt, lambda: guarda.voltar(antes))


@ferramenta("lembrar_vaga", "Marca o lembrete de cobrar retorno.", {"vagas": {"type": "array", "items": {"type": "integer"}}},
            acao=True, rotulo="Marcando o lembrete", obrigatorios=("vagas",), quando=_NUNCA, confirma=True)
def lembrar_vaga(vagas: list) -> Resultado:
    from services import ferramentas as fx
    from services import lembretes as lb
    vs = guarda.pegar([int(i) for i in vagas])
    if not vs:
        return Resultado(False, "Não achei essa vaga, senhor.")
    quando = (datetime.now() + timedelta(days=7)).replace(hour=10, minute=0, second=0, microsecond=0).timestamp()
    frase = lb.criar("ver se teve retorno da vaga " + "; ".join(_nome(v) for v in vs)[:200], quando)
    ident = lb.ultimo_id
    return Resultado(True, frase, frase, lambda: fx._estado_lembretes([ident], 0, 2))


def _marcar(vs: list[dict], estado: str, sessao: str) -> tuple[str, str]:
    ids = [v["id"] for v in vs]
    card, fala = _uma("marcar_vaga", {"vagas": ids, "estado": estado}, sessao)
    _lembrar(sessao, foco=ids[0] if len(ids) == 1 and estado != "descartada" else 0)
    if estado == "descartada" and _da(sessao).foco in ids:
        _da(sessao).foco = 0
    if estado != "candidatada":
        return card, fala
    pergunta = "Quer que eu lembre o senhor de ver o retorno em 7 dias?"
    extras.confirmar(sessao, "lembrar_vaga", {"vagas": ids}, pergunta)
    return f"{card}\n\n{pergunta}", f"{fala} {pergunta}"


def _listar(estado: str, sessao: str) -> tuple[str, str]:
    vs = guarda.do_estado(estado)
    nome = {"candidatada": "candidatura", "salva": "vaga salva", "descartada": "vaga descartada"}[estado]
    if not vs:
        return (f"Nenhuma {nome} até agora, senhor.",) * 2
    _lembrar(sessao, [v["id"] for v in vs])
    plural = " ".join(x + "s" for x in nome.split())
    cab = f"{len(vs)} {plural if len(vs) > 1 else nome}, senhor"
    linhas = [f"{i}. {_nome(v)} ({'desde ' if estado == 'candidatada' else ''}{datetime.fromtimestamp(v['mudou_em']):%d/%m/%Y})\n   {v['url']}" for i, v in enumerate(vs, 1)]
    return f"{cab}:\n" + "\n".join(linhas), f"{cab}: " + "; ".join(_nome(v) for v in vs[:3]) + (". As outras estão na tela." if len(vs) > 3 else ".")


def _detalhes(v: dict, sessao: str) -> tuple[str, str]:
    _lembrar(sessao, foco=v["id"])
    extra = [d for d in v["desejaveis"]]
    resumo = " ".join(v["texto"].split())
    card = "\n".join(x for x in (_linha(1, v)[3:], f"   Diferenciais que a vaga cita: {', '.join(extra)}" if extra else "",
                                 f"\nDa página: {resumo[:900]}{'…' if len(resumo) > 900 else ''}") if x)
    fala = f"{_nome(v)}. " + (f"Nota {v['nota']}. " if v["nota"] is not None else "") + (f"O senhor tem {', '.join(v['tem'][:4])}. " if v["tem"] else "") + \
        (f"Falta {', '.join(v['faltam'][:4])}." if v["faltam"] else "")
    return card, fala.strip()


# ── Curriculo e mensagem ─────────────────────────────────────────────────────

_SEM_CV = "Não achei seu currículo, senhor. Deixe o arquivo com “currículo” no nome em Documentos (.pdf, .docx, .md ou .txt)."


@ferramenta("adaptar_curriculo", "Cria uma versão do currículo para uma vaga.", {"vaga": {"type": "integer"}},
            acao=True, rotulo="Adaptando o currículo", obrigatorios=("vaga",), quando=_NUNCA)
def adaptar_curriculo(vaga: int) -> Resultado:
    vs, p = guarda.pegar([int(vaga)]), pf.ler()
    achados = cv.achar(p.curriculo)
    if not vs or not achados:
        return Resultado(False, _SEM_CV if vs else "Não achei essa vaga, senhor.")
    try:
        a = cv.adaptar(vs[0], achados[0])
    except (ValueError, OSError) as e:
        return Resultado(False, f"Não consegui adaptar {achados[0].name}, senhor: {e}.")
    feito = a.arquivo.read_text(encoding="utf-8")

    def voltar():
        if a.arquivo.exists() and a.arquivo.read_text(encoding="utf-8") != feito:
            raise RuntimeError("o arquivo mudou depois")
        a.arquivo.unlink(missing_ok=True)
    fez = "Pus na frente o que a vaga pede" + (f" e reescrevi {a.reescritos} trecho{'s' if a.reescritos > 1 else ''}" if a.reescritos else "; o texto é o mesmo do original")
    falta = list(dict.fromkeys(a.faltam + a.barrados))
    linhas = [f"Currículo adaptado para {_nome(vs[0])}, senhor. {fez}.", f"Arquivo novo: {a.arquivo}",
              f"Parti de {achados[0].name}, que não foi alterado." + (f" Há mais {len(achados) - 1}; escolha outro no campo Currículo do perfil." if len(achados) > 1 else ""),
              f"Em destaque: {', '.join(a.destaque)}." if a.destaque else "Seu currículo não cita nada do que a vaga pede.",
              f"Falta isso no seu currículo (não acrescentei): {', '.join(falta)}." if falta else "", "Leia antes de enviar; eu não envio nada."]
    return Resultado(True, "\n".join(x for x in linhas if x),
                     f"Currículo adaptado, senhor. {fez}." + (f" Falta no seu currículo: {', '.join(falta[:4])}." if falta else ""), voltar)


def _adaptar(v: dict, sessao: str) -> tuple[str, str]:
    r = _uma("adaptar_curriculo", {"vaga": v["id"]}, sessao)
    _lembrar(sessao, foco=v["id"])
    return r


def _mensagem(v: dict, sessao: str) -> tuple[str, str]:
    from services.command_agent import _nome_do_dono
    _lembrar(sessao, foco=v["id"])
    arq, dele = busca.do_curriculo(pf.ler())
    if not arq:
        return (_SEM_CV,) * 2
    return f"Rascunho para {_nome(v)}:\n\n{cv.mensagem(v, dele, _nome_do_dono().strip())}\n\nNão enviei nada, senhor; copie e ajuste como quiser.", \
        "O rascunho está na tela, senhor. Não enviei nada."


# ── Aviso diario ─────────────────────────────────────────────────────────────

def _hora() -> int:
    try:
        return min(20, max(6, int(os.getenv("JARVIS_VAGAS_HORA", "9"))))
    except ValueError:
        return 9


def conferir_dia(agora: datetime | None = None) -> str:
    """Uma vez por dia, so se ele ligou. -> o aviso dado, ou ''."""
    agora = agora or datetime.now()
    if guarda.ajuste("avisar") != "1" or not _hora() <= agora.hour < 21 or guarda.ajuste("dia") == f"{agora:%Y-%m-%d}":
        return ""
    p = pf.ler()
    if p.vazio():
        return ""
    if not busca.rodada(p).achou_algo:                 # sem internet: tenta de novo mais tarde
        return ""
    guarda.ajuste("dia", f"{agora:%Y-%m-%d}")
    boas = [v for v in guarda.novas() if (v["nota"] or 0) >= NOTA_AVISO]
    if not boas:
        return ""
    n = len(boas)
    txt = f"Senhor, {'apareceram ' + str(n) + ' vagas novas que combinam' if n > 1 else 'apareceu uma vaga nova que combina'} com o seu perfil. " \
          f"A melhor é {_nome(boas[0])}. Diga “mostra as vagas novas” para ver."
    extras.avisar(txt)
    return txt


async def laco() -> None:
    await asyncio.sleep(300)
    while True:
        try:
            await asyncio.to_thread(conferir_dia)
        except Exception as e:
            log.warning("[VAGAS] aviso diario: %s", type(e).__name__)
        await asyncio.sleep(1800)
