"""Adapta o curriculo SEM inventar: reordena por regra e deixa o modelo local
reescrever so o resumo e alguns itens; cada frase dele e conferida contra o original.

O que nao passa volta a ser o texto do Senhor. O original nunca e alterado.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import extras
from services import base_pessoal as bp
from services import ferramentas as fx
from services.ferramentas import _norm

from .encaixe import NIVEIS, tecnologias, tem

log = logging.getLogger("jarvis.vagas")

MAX_ITENS = 5
_NOME = re.compile(r"curriculo|curriculum|(?:^|[\W_])cv(?:$|[\W_])|resume")


def pasta() -> Path:
    return bp.pasta_notas() / "Currículos"


# ── Achar ────────────────────────────────────────────────────────────────────

def achar(preferido: str = "") -> list[Path]:
    """Os curriculos dele, o mais recente primeiro. As versoes que eu gerei nao contam."""
    minha = pasta().resolve()
    achados: dict[Path, float] = {}
    olhados = 0
    for raiz in dict.fromkeys([*bp.pastas(), *fx.pastas()]):
        for d, subs, arqs in os.walk(raiz):
            subs[:] = [s for s in subs if not s.startswith(".") and s not in fx._IGNORAR and not fx._SEGREDO.search(s)]
            olhados += len(arqs)
            for a in arqs:
                p = Path(d) / a
                n = _norm(p.stem)
                certo = _norm(preferido) in (n, _norm(a)) if preferido else _NOME.search(n)
                if certo and p.suffix.lower() in bp.EXTENSOES and not fx._SEGREDO.search(a) and not p.is_symlink():
                    r = p.resolve()
                    if minha not in r.parents:
                        achados[r] = r.stat().st_mtime
            if olhados > fx.MAX_VARRER:
                break
    return sorted(achados, key=lambda p: -achados[p])


_lido: dict[tuple, str] = {}


def ler(p: Path) -> str:
    chave = (str(p), p.stat().st_mtime)
    if chave not in _lido:
        _lido.clear()
        _lido[chave] = bp.texto_de(p).replace("\x0c", "\n").replace("\r", "").strip()
    return _lido[chave]


_NAO_TEM = re.compile(r"\b(?:nao (?:tenho|domino|sei|conheco|possuo)|sem (?:experiencia|conhecimento)|(?:quero|pretendo|vou) (?:aprender|estudar)|interesse em|"
                      r"aprendendo|estudando|proximos? (?:estudos?|passos?))\b")


def sabe(texto: str) -> set[str]:
    """Tecnologias que o curriculo afirma; "quero aprender Kafka" nao afirma."""
    return {t for frase in re.split(r"(?<=[.;!])\s|\n", texto) if not _NAO_TEM.search(_norm(frase)) for t in tecnologias(frase)}


# ── Partes ───────────────────────────────────────────────────────────────────

_TITULOS = (("resumo", r"resumo(?: profissional)?|objetivo(?: profissional)?|perfil(?: profissional)?|sobre(?: mim)?|summary"),
            ("habilidades", r"(?:habilidades|competencias|conhecimentos|tecnologias|skills|stack)(?: \w+){0,2}"),
            ("experiencia", r"experiencias?(?: profissiona(?:l|is))?|historico profissional|experience"),
            ("projetos", r"projetos?(?: \w+){0,2}|projects"),
            ("outro", r"formacao(?: academica)?|educacao|escolaridade|cursos?(?: \w+){0,3}|certificac(?:ao|oes)|idiomas?|contatos?|informacoes(?: \w+)?|education"))


def _titulo(li: str) -> str:
    """O tipo da secao que esta linha abre; '' se ela nao e titulo."""
    t = _norm(re.sub(r"[#*_:]+", " ", li)).strip()
    tipo = next((k for k, r in _TITULOS if re.fullmatch(r, t)), "")
    return tipo or ("outro" if re.match(r"^##?\s+\S", li) else "")


@dataclass
class Parte:
    tipo: str
    titulo: str
    linhas: list[str] = field(default_factory=list)


def partes(texto: str) -> list[Parte]:
    saida = [Parte("cabecalho", "")]
    for li in texto.split("\n"):
        tipo = _titulo(li)
        if tipo and not (tipo == "outro" and li.startswith("# ") and len(saida) == 1):     # "# Nome da pessoa"
            saida.append(Parte(tipo, li.strip()))
        else:
            saida[-1].linhas.append(li.rstrip())
    return saida


_ITEM = re.compile(r"^\s*(?:[-*+•▪●–]|\d+[.)])\s+")


def _itens_na_frente(linhas: list[str], pontos) -> list[str]:
    """Dentro de cada bloco de itens, os que falam do que a vaga pede sobem."""
    saida: list[str] = []
    bloco: list[list[str]] = []

    def fechar():
        saida.extend(x for item in sorted(bloco, key=lambda it: -pontos(" ".join(it))) for x in item)
        bloco.clear()
    for li in linhas:
        if _ITEM.match(li) and not re.search(r"\b(?:19|20)\d\d\b", li):       # item com ano e um emprego: a ordem dele importa
            bloco.append([li])
        elif bloco and li.strip() and not _ITEM.match(li) and re.match(r"\s{2,}|[a-zà-ú]", li):
            bloco[-1].append(li)                                              # continuacao da linha de cima
        else:
            fechar()
            saida.append(li)
    fechar()
    return saida


def _virgulas_na_frente(li: str, pontos) -> str:
    m = re.match(r"^(\W*(?:[^:,]{2,40}:\W*)?)(.+)$", li)
    if not m or m.group(2).count(",") < 2 or re.search(r"[().;]", m.group(2)):
        return li
    return m.group(1) + ", ".join(sorted((x.strip() for x in m.group(2).split(",")), key=lambda x: -pontos(x)))


def reordenar(ps: list[Parte], pede: list[str]) -> list[Parte]:
    alvo = set(pede)
    pontos = lambda x: sum(any(tem(r, {t}) for r in alvo) for t in tecnologias(x))
    novas = []
    for p in ps:
        linhas = p.linhas
        if p.tipo in ("habilidades", "experiencia", "projetos"):
            linhas = _itens_na_frente(linhas, pontos)
        if p.tipo == "habilidades":
            linhas = [_virgulas_na_frente(li, pontos) for li in linhas]
        novas.append(Parte(p.tipo, p.titulo, linhas))
    ordem = {"cabecalho": 0, "resumo": 1, "habilidades": 2, "experiencia": 3, "projetos": 3}
    return sorted(novas, key=lambda p: ordem.get(p.tipo, 4))                  # estavel: experiencia e projetos ficam como estavam


# ── Conferir ─────────────────────────────────────────────────────────────────

_LIVRES = set("a o as os um uma uns umas de da do das dos em no na nos nas e ou com por para pra que se ao aos como entre sobre tambem alem onde "
              "foco focado focada voltado voltada usando utilizando uso incluindo principalmente destaque sendo mais meu minha meus minhas este "
              "esse essa isso pelo pela pelos pelas junto eu sou tenho area atraves quais qual cujo".split())
_NIVEL = re.compile(r"\b(?:" + "|".join(NIVEIS.values()) + r"|avancad\w+|fluente\w*|intermediari\w+|basic\w+|expert|domin\w+|solid\w+|ampl[ao]|vast[ao])\b")
_FORMACAO = re.compile(r"\b(?:formad\w+|graduad\w+|bachar\w+|certific\w+|curs\w+|mestr\w+|pos-?gradu\w+|tecnolog[oa]|engenheir\w+|especiali\w+)\b")
_EXPERIENCIA = re.compile(r"\b(?:experien\w+|atu(?:o|ei|acao|ando|ar)|trabalh\w+|profissiona\w+|vivencia\w*|responsavel)\b")
_NUM = re.compile(r"\d+")


def _raizes(x: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z0-9+#]+", _norm(x))}


def _corrido(x: str) -> str:
    return " ".join(re.findall(r"\w+", _norm(x)))


def novidades(texto: str, fonte: str) -> list[str]:
    """O que o texto diz e a fonte nao: tecnologia, numero e palavra nova."""
    sabidas = sabe(fonte) | (set(tecnologias(fonte)) if not _NAO_TEM.search(_norm(fonte)) else set())
    fora = [t for t in tecnologias(texto) if not tem(t, sabidas)]
    fora += [n for n in dict.fromkeys(_NUM.findall(texto)) if n not in _NUM.findall(fonte)]
    raizes = _raizes(fonte)
    fora += [w for w in dict.fromkeys(re.findall(r"[^\W_]{2,}", texto)) if _norm(w) not in _LIVRES and _norm(w)[:5] not in raizes
             and not w.isdigit() and not any(_norm(w) in _norm(f) for f in fora)]
    return fora


def _resumo_ok(novo: str, original: str, ps: list[Parte]) -> bool:
    """Palavras certas ainda podem mentir juntas ("Excel avancado, Python basico" ->
    "Python avancado"): nivel, numero e formacao so em frase que ja existe igual."""
    if not novo or len(novo) > 900 or re.search(r"[\[\]{}<>]|https?:", novo) or novidades(novo, original):
        return False
    inteiro = _corrido(original)
    vividas = {t for p in ps if p.tipo == "experiencia" for t in sabe("\n".join(p.linhas))}
    vividas |= {t for li in original.split("\n") if _EXPERIENCIA.search(_norm(li)) and not _titulo(li) for t in sabe(li)}
    for frase in re.split(r"(?<=[.!?;])\s+", novo):
        t = _norm(frase)
        if _corrido(frase) in inteiro:
            continue
        if _NIVEL.search(t) or _NUM.search(t) or _FORMACAO.search(t) or re.search(r"\b(?:nao|sem|nunca)\b", t):
            return False
        if _EXPERIENCIA.search(t) and any(not tem(x, vividas) for x in tecnologias(frase)):
            return False
    return True


def _item_ok(novo: str, antigo: str) -> bool:
    """Um item so pode dizer o que ELE dizia, sem perder tecnologia nem numero."""
    return bool(novo) and len(novo) <= len(antigo) * 1.4 + 20 and "\n" not in novo and not novidades(novo, antigo) \
        and set(tecnologias(antigo)) == set(tecnologias(novo)) and sorted(_NUM.findall(novo)) == sorted(_NUM.findall(antigo)) \
        and set(_NIVEL.findall(_norm(novo))) == set(_NIVEL.findall(_norm(antigo))) \
        and bool(re.search(r"\b(?:nao|sem)\b", _norm(novo))) == bool(re.search(r"\b(?:nao|sem)\b", _norm(antigo)))


# ── Reescrever ───────────────────────────────────────────────────────────────

_PEDIDO = ("Você melhora a redação de um currículo em português do Brasil. Use SÓ as palavras e os fatos do texto recebido: não acrescente tecnologia, "
           "empresa, número, data, nível, curso nem adjetivo que não esteja nele. Comece cada frase pelo que combina com o DESTAQUE. "
           "Responda em JSON: {\"resumo\": \"até 3 frases\", \"itens\": {\"1\": \"item 1 reescrito\"}}.")


def _reescrever(ps: list[Parte], original: str, destaque: list[str]) -> tuple[int, list[str]]:
    """Muda as partes no lugar. -> (trechos reescritos, o que foi barrado)."""
    resumo = next((p for p in ps if p.tipo == "resumo" and any(li.strip() for li in p.linhas)), None)
    alvo = set(destaque)
    itens = [(p, i) for p in ps if p.tipo in ("experiencia", "projetos") for i, li in enumerate(p.linhas)
             if _ITEM.match(li) and alvo & set(tecnologias(li)) and not (i + 1 < len(p.linhas) and re.match(r"\s{2,}\S|[a-zà-ú]", p.linhas[i + 1]))][:MAX_ITENS]
    if not resumo and not itens:
        return 0, []
    velho = " ".join(" ".join(resumo.linhas).split()) if resumo else ""
    corpo = f"DESTAQUE: {', '.join(destaque) or '(nenhum)'}\nRESUMO: {velho or '(não há)'}\n" + "\n".join(
        f"ITEM {n}: {_ITEM.sub('', p.linhas[i])}" for n, (p, i) in enumerate(itens, 1))
    try:
        d = json.loads(extras.local([{"role": "system", "content": _PEDIDO}, {"role": "user", "content": corpo[:6000]}], json_mode=True, num_predict=700))
        novos = d.get("itens") if isinstance(d.get("itens"), dict) else {}
    except Exception as e:
        log.info("[VAGAS] curriculo so reordenado: %s", type(e).__name__)
        return 0, []
    feitos, barrados = 0, []
    novo = " ".join(str(d.get("resumo") or "").split())
    if resumo and novo and _corrido(novo) != _corrido(velho):
        if _resumo_ok(novo, original, ps):
            resumo.linhas = ["", novo, ""]
            feitos += 1
        else:
            barrados += novidades(novo, original)
    for n, (p, i) in enumerate(itens, 1):
        antigo, dito = _ITEM.sub("", p.linhas[i]).strip(), " ".join(str(novos.get(str(n)) or "").split())
        if not dito or _corrido(dito) == _corrido(antigo):
            continue
        if _item_ok(dito, antigo):
            p.linhas[i] = _ITEM.match(p.linhas[i]).group(0) + dito
            feitos += 1
        else:
            barrados += novidades(dito, antigo)
    return feitos, [b for b in dict.fromkeys(barrados) if (b.isdigit() or tecnologias(b)) and b in novidades(b, original)]


def _montar(ps: list[Parte]) -> str:
    blocos = []
    for p in ps:
        titulo = "" if not p.titulo else p.titulo if p.titulo.startswith("#") else f"## {p.titulo.strip('*_: ')}"
        blocos.append("\n\n".join(x for x in (titulo, "\n".join(p.linhas).strip("\n")) if x))
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(b for b in blocos if b.strip())) + "\n"


@dataclass
class Adaptado:
    arquivo: Path
    reescritos: int
    destaque: list[str]
    faltam: list[str]
    barrados: list[str]


def _livre(nome: str) -> Path:
    base = re.sub(r"\s+", " ", re.sub(r"[^\w \-]+", " ", nome)).strip()[:90].strip()
    n = 1
    while (p := pasta() / (f"{base}.md" if n == 1 else f"{base} ({n}).md")).exists():
        n += 1
    return p


def adaptar(vaga: dict, origem: Path) -> Adaptado:
    original = ler(origem)
    if len(original) < 80:
        raise ValueError("não consegui ler texto nesse currículo (pode ser uma imagem)")
    dele = sabe(original)
    pede = vaga["requisitos"] + vaga["desejaveis"]
    destaque = [r for r in pede if tem(r, dele)]
    ps = reordenar(partes(original), pede)
    so_ordem = _montar(ps)
    feitos, barrados = _reescrever(ps, original, destaque)
    texto = _montar(ps)
    if feitos and set(novidades(texto, original)) - set(novidades(so_ordem, original)):    # ultima porta: na duvida, so a ordem muda
        texto, feitos = so_ordem, 0
    destino = _livre(f"Currículo - {vaga['empresa'] or 'vaga'} - {vaga['titulo']}")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8")
    if destino.read_text(encoding="utf-8") != texto:
        raise OSError("o arquivo não ficou gravado")
    return Adaptado(destino, feitos, destaque, [r for r in vaga["requisitos"] if not tem(r, dele)], barrados)


def mensagem(vaga: dict, dele: set[str], nome: str) -> str:
    """Rascunho por regra: so o que a pagina e o curriculo dizem."""
    tenho = [r for r in vaga["requisitos"] + vaga["desejaveis"] if tem(r, dele)][:6]
    onde = f" na {vaga['empresa']}" if vaga["empresa"] else ""
    lista = ", ".join(tenho[:-1]) + (" e " if len(tenho) > 1 else "") + tenho[-1] if tenho else ""
    meio = f"Entre o que a vaga pede, meu currículo traz {lista}." if lista else "Meu currículo segue com os detalhes da minha trajetória."
    return (f"Olá! Vi a vaga de {vaga['titulo']}{onde} e gostaria de me candidatar.\n\n{meio}\n\n"
            f"Envio meu currículo e fico à disposição para conversar.{chr(10) * 2 + nome if nome else ''}")


def data_br(iso: str) -> str:
    return f"{datetime.fromisoformat(iso):%d/%m/%Y}" if iso else ""
