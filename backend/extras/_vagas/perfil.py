"""O perfil dele mora num arquivo de texto que ele edita; nada disso fica no codigo.

    Notas da Sexta-Feira/Perfil profissional.md
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from services import base_pessoal as bp
from services.ferramentas import _norm

from .encaixe import NIVEIS, tecnologias

CAMPOS = (("area", "Área"), ("tecnologias", "Tecnologias"), ("niveis", "Nível"), ("modalidades", "Modalidade"),
          ("cidades", "Cidades"), ("evitar", "Evitar"), ("curriculo", "Currículo"))
_DICA = ("Edite à vontade: separe por vírgula. Em Evitar, palavras que tiram uma vaga da lista. "
         "Em Currículo, o nome do arquivo, se houver mais de um.")
_SIGLAS = {"bh": "Belo Horizonte", "sp": "São Paulo", "rj": "Rio de Janeiro", "bsb": "Brasília", "poa": "Porto Alegre"}


@dataclass
class Perfil:
    area: str = ""
    tecnologias: list[str] = field(default_factory=list)
    niveis: list[str] = field(default_factory=list)
    modalidades: list[str] = field(default_factory=list)
    cidades: list[str] = field(default_factory=list)
    evitar: list[str] = field(default_factory=list)
    curriculo: str = ""

    def vazio(self) -> bool:
        return not (self.area or self.tecnologias)


def arquivo() -> Path:
    return bp.pasta_notas() / "Perfil profissional.md"


def _lista(v: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,;]|\s+ou\s+", v) if x.strip()]


def _niveis(t: str) -> list[str]:
    return [n for n, r in NIVEIS.items() if re.search(rf"\b(?:{r})\b", _norm(t))]


def _modalidades(t: str) -> list[str]:
    return [m for m, r in (("remoto", r"remot[oa]|home ?office"), ("híbrido", r"hibrid[oa]"), ("presencial", r"presencial"))
            if re.search(rf"\b(?:{r})\b", _norm(t))]


def ler() -> Perfil:
    p = Perfil()
    try:
        texto = arquivo().read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return p
    for li in texto.splitlines():
        m = re.match(r"^\s*[-*]?\s*\**([^:*]{3,20})\**\s*:\**\s*(.*)$", li)
        chave = m and next((c for c, n in CAMPOS if _norm(n)[:5] == _norm(m.group(1))[:5]), None)
        if not chave:
            continue
        v = m.group(2).strip()
        if chave in ("area", "curriculo"):
            setattr(p, chave, v)
        else:
            setattr(p, chave, _niveis(v) if chave == "niveis" else _modalidades(v) if chave == "modalidades" else _lista(v))
    return p


def gravar(p: Perfil):
    """-> como desfazer. Linhas que ele escreveu por conta propria ficam."""
    a = arquivo()
    antes = a.read_text(encoding="utf-8-sig") if a.exists() else None
    linhas = (antes if antes is not None else f"# Perfil profissional\n\n{_DICA}\n\n" + "\n".join(f"- {n}:" for _, n in CAMPOS)).rstrip("\n").split("\n")
    for chave, nome in CAMPOS:
        v = getattr(p, chave)
        nova = f"- {nome}: {v if isinstance(v, str) else ', '.join(v)}".rstrip()
        i = next((i for i, li in enumerate(linhas) if re.match(rf"^\s*[-*]?\s*\**{_norm(nome)[:5]}[^:]*:", _norm(li))), None)
        if i is None:
            linhas.append(nova)
        else:
            linhas[i] = nova
    novo = "\n".join(linhas) + "\n"
    a.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.with_suffix(".tmp")
    tmp.write_text(novo, encoding="utf-8")
    os.replace(tmp, a)

    def voltar():
        if a.exists() and a.read_text(encoding="utf-8") != novo:
            raise RuntimeError("o arquivo mudou depois")
        a.unlink(missing_ok=True) if antes is None else a.write_text(antes, encoding="utf-8")
    return voltar


# ── "minha área é backend Python, júnior, remoto ou BH" ──────────────────────

_DITO = re.compile(r"^(?:a )?(?:minha area(?: de atuacao| profissional)?|meu perfil profissional) (?:e|eh) (.+)$")
_MAIS = re.compile(r"^(?:coloca|adiciona|poe|inclui|bota|acrescenta) (.+?) (?:n[oa]|ao) (?:meu )?perfil profissional$")
_AREA = re.compile(r"\b(?:back-?end|front-?end|full-?stack|dados|devops|mobile|qa|testes|infra\w*|seguranca|suporte|desenvolv\w+|program\w+|design\w*|ti|software)\b")


def limpar(frase: str) -> tuple[str, str]:
    """(sem acento, original) do mesmo tamanho, sem 'Sexta-Feira,' e pontuacao final."""
    from features.commands import normalizar_par
    t, o = normalizar_par(frase)
    m = re.match(r"^(?:(?:ei|ok|oi) )?(?:friday|jarvis)\b[ ,.:!]*", t)
    ini = m.end() if m else 0
    fim = len(t.rstrip(" .!?"))
    return t[ini:fim], o[ini:fim]


def _com_virgulas(frase: str) -> tuple[str, str]:
    """Como `limpar`, mas sem perder as virgulas, que aqui separam os campos."""
    o = unicodedata.normalize("NFC", " ".join(frase.split())).rstrip(" .!?")
    o = re.sub(r"^(?:(?:ei|ok|oi)[ ,]+)?(?:friday|jarvis)\b[ ,.:!]*", "", o, flags=re.I)
    return "".join(unicodedata.normalize("NFD", c)[0].lower() or c for c in o), o


def do_que_disse(frase: str) -> Perfil | None:
    """O perfil atual com o que ele acabou de dizer; None se a frase nao e isso."""
    t, o = _com_virgulas(frase)
    if len(t) > 300 or len(t) != len(o):
        return None
    if (m := _MAIS.match(t)):
        novas = tecnologias(o[m.start(1):m.end(1)])
        p = ler()
        p.tecnologias = list(dict.fromkeys(p.tecnologias + novas))
        return p if novas else None
    if not (m := _DITO.match(t)):
        return None
    dito, orig = m.group(1), o[m.start(1):m.end(1)]
    tecs, ns, mods = tecnologias(orig), _niveis(dito), _modalidades(dito)
    if not (tecs or ns or _AREA.search(dito)):   # "minha area e a cozinha"
        return None
    p = ler()
    area, cidades = [], []
    for pedaco in re.split(r"\s*[,;]\s*|\s+ou\s+", orig):
        n = _norm(pedaco)
        resto = re.sub(r"^(?:e|em|de|no|na|a|ate|para|vaga|trabalho|nivel) ", "", n)
        if resto in _SIGLAS:
            cidades.append(_SIGLAS[resto])
        elif _niveis(n) or _modalidades(n):
            if (c := re.search(r"\b(?:em|de) ([a-z ]{2,40})$", n)):
                bruto = pedaco[len(pedaco) - len(c.group(1)):]
                cidades.append(_SIGLAS.get(c.group(1), bruto))
        elif not area:
            area.append(pedaco.strip())
        elif not tecnologias(pedaco) and re.fullmatch(r"[a-z .'/-]{3,40}", resto):
            cidades.append(re.sub(r"(?i)^(?:em|no|na) ", "", pedaco.strip()))
    p.area = area[0] if area else p.area
    p.tecnologias = list(dict.fromkeys(p.tecnologias + tecs))
    p.niveis, p.modalidades, p.cidades = ns or p.niveis, mods or p.modalidades, cidades or p.cidades
    return p


def mostrar(p: Perfil) -> str:
    def v(c):
        x = getattr(p, c)
        return (x if isinstance(x, str) else ", ".join(x)) or "(vazio)"
    return "\n".join(f"- {n}: {v(c)}" for c, n in CAMPOS)
