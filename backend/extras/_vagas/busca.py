"""Procura, le as paginas em paralelo, separa e guarda. Nada aqui fala com o Senhor."""
from __future__ import annotations

import logging
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

from services import internet
from services.ferramentas import _norm

from . import curriculo as cv
from . import encaixe, guarda, pagina
from . import perfil as pf

log = logging.getLogger("jarvis.vagas")

MAX_PAGINAS = 24
TEMPO_S = 40
VELHA_DIAS = 90


def do_curriculo(p: pf.Perfil) -> tuple[Path | None, set[str]]:
    """(o arquivo, as tecnologias que ele afirma)."""
    achados = cv.achar(p.curriculo)
    return (achados[0], cv.sabe(cv.ler(achados[0]))) if achados else (None, set())


def o_que_sabe(p: pf.Perfil, do_cv: set[str]) -> set[str]:
    return set(p.tecnologias) | set(encaixe.tecnologias(p.area)) | do_cv


def consultas(p: pf.Perfil) -> list[str]:
    """So area, nivel e cidade saem do PC; nunca nome, contato ou texto do curriculo."""
    area = p.area or " ".join(p.tecnologias[:2])
    lugares = (["remoto"] if "remoto" in p.modalidades or not p.cidades else []) + p.cidades[:2]
    return list(dict.fromkeys(" ".join(f"vaga {area} {n} {onde}".split()) for onde in lugares for n in (p.niveis[:2] or [""])))[:4]


@dataclass
class Colheita:
    vagas: list[pagina.Vaga] = field(default_factory=list)
    pulados: Counter = field(default_factory=Counter)
    achou_algo: bool = False


def _ler_uma(url: str, termos: list[str]) -> tuple[list[pagina.Vaga], list[str]]:
    final, html = pagina.baixar(url)
    vs = pagina.extrair(html, final)
    return vs, [] if vs else pagina.links(html, final, termos)


def colher(p: pf.Perfil) -> Colheita:
    c = Colheita()
    fim = time.time() + TEMPO_S
    termos = [w for w in dict.fromkeys(re.findall(r"[\w+#.]{3,}", _norm(f"{p.area} {' '.join(p.tecnologias[:4])}"))) if w not in ("desenvolvedor", "para")]
    ex = ThreadPoolExecutor(max_workers=6, thread_name_prefix="vagas")
    try:
        buscas = [ex.submit(internet.buscar, q, 8) for q in consultas(p)]
        wait(buscas, timeout=TEMPO_S / 2)
        fila = [r.url for f in buscas if f.done() and not f.exception() for r in f.result()]
        c.achou_algo = bool(fila)
        vistos: set[str] = set()
        for _ in range(2):                       # as paginas da busca; depois as vagas que as listas apontam
            fila = [u for u in dict.fromkeys(fila) if not (guarda.endereco(u) in vistos or vistos.add(guarda.endereco(u)))][:MAX_PAGINAS]
            futs = {ex.submit(_ler_uma, u, termos): u for u in fila}
            wait(futs, timeout=max(1.0, fim - time.time()))
            fila = []
            for f, u in futs.items():
                if not f.done():
                    c.pulados[(internet._site(u), "demorou demais")] += 1
                    continue
                try:
                    vs, mais = f.result()
                except pagina.Pulado as e:
                    c.pulados[(internet._site(u), str(e))] += 1
                    continue
                except Exception as e:
                    log.info("[VAGAS] %s: %s", internet._site(u), type(e).__name__)
                    c.pulados[(internet._site(u), "página que não entendi")] += 1
                    continue
                c.vagas += vs
                fila += mais
            if time.time() > fim:
                break
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return c


@dataclass
class Rodada:
    vagas: list[dict]
    golpes: list[tuple[str, str]]
    fora: Counter
    pulados: Counter
    achou_algo: bool
    curriculo: Path | None


def _na_area(v: pagina.Vaga, e: encaixe.Encaixe, p: pf.Perfil) -> bool:
    area = {w for w in re.findall(r"[\w+#]{3,}", _norm(p.area)) if w not in ("desenvolvedor", "desenvolvedora", "engenheiro", "analista", "junior", "pleno")}
    return bool(e.tem) or bool(area & set(re.findall(r"[\w+#]{3,}", _norm(v.titulo).replace("back-end", "backend").replace("front-end", "frontend"))))


def rodada(p: pf.Perfil) -> Rodada:
    c = colher(p)
    arq, do_cv = do_curriculo(p)
    dele = o_que_sabe(p, do_cv)
    r = Rodada([], [], Counter(), c.pulados, c.achou_algo, arq)
    velha = (date.today() - timedelta(days=VELHA_DIAS)).isoformat()
    for v in c.vagas:
        e = encaixe.calcular(asdict(v), p, dele)
        if (motivo := encaixe.golpe(f"{v.titulo}\n{v.texto}")):
            guarda.guardar(v, e, "golpe")
            if (v.titulo, motivo) not in r.golpes:
                r.golpes.append((v.titulo, motivo))
        elif v.data and v.data < velha:
            r.fora["publicada há mais de três meses"] += 1
        elif any(re.search(rf"\b{re.escape(_norm(x))}\b", _norm(f"{v.titulo} {v.empresa} {v.texto}")) for x in p.evitar):
            r.fora["tem algo que o senhor evita"] += 1
        elif not _na_area(v, e, p):
            r.fora["outra área"] += 1
        elif e.fora:
            r.fora[e.fora] += 1
        else:
            g = guarda.guardar(v, e)
            if g["id"] not in [x["id"] for x in r.vagas]:
                r.vagas.append(g)
    r.vagas.sort(key=lambda v: -(v["nota"] if v["nota"] is not None else -1))
    return r
