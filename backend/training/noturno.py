"""
Treino noturno do modelo proprio (docs/v6/ROADMAP.md, item 14).

  1. exporta o conjunto de treino (so o confirmado, sem Claude, sem a prova);
  2. pula se nao ha exemplos suficientes ou nada novo desde o ultimo treino;
  3. separa 1 em cada 5 perguntas para validacao (o treino nunca as ve);
  4. mede o modelo base: perda na validacao + perguntas de modelo da prova fixa;
  5. treina o LoRA e mede de novo;
  6. so promove (training/runs/atual.json) se passar no portao.

Nao troca o modelo de producao (Ollama): o modelo proprio so responde com
JARVIS_USE_FINE_TUNED_MODEL=1. Nao apaga nada: cada treino fica na sua pasta.

Uso: cd backend && ../.venv/bin/python -m training.noturno [--forcar] [--base MODELO]
Laco no servidor: JARVIS_TREINO_NOTURNO=1 (as 3h).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from training import evaluator, exportar, trainer
from training.model_manager import ATUAL, RUNS

log = logging.getLogger("jarvis.treino")

ESTADO = exportar.PASTA / "estado.json"
MIN_NOVOS = 5
HORA = 3


def _min_exemplos() -> int:
    return int(os.getenv("JARVIS_TREINO_MIN", str(trainer.MIN_EXEMPLOS)))


def separar(lista: list[dict]) -> tuple[list[dict], list[dict]]:
    """(treino, validacao): 1 em cada 5, fixo pela posicao (mesma divisao a cada noite)."""
    val = [e for i, e in enumerate(lista) if i % 5 == 4]
    return [e for i, e in enumerate(lista) if i % 5 != 4], val


def _ler_estado() -> dict:
    try:
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _medir(modelo, tok, val: list[dict], casos: list[dict]) -> dict:
    return {"perda": round(trainer.perda(modelo, tok, val), 4),
            "prova": evaluator.nota_na_prova(lambda p: trainer.gerar(modelo, tok, p), casos)}


def rodar(forcar: bool = False, base: str | None = None, lista: list[dict] | None = None,
          casos: list[dict] | None = None, cfg: dict | None = None) -> dict:
    """Uma rodada completa. Devolve o relatorio (tambem salvo em data/treino/)."""
    inicio = time.time()
    if lista is None:
        lista = exportar.exemplos()
        exportar.salvar(lista)
    estado = _ler_estado()
    novos = len(lista) - int(estado.get("exemplos", 0))
    rel: dict = {"quando": datetime.now().isoformat(timespec="seconds"), "exemplos": len(lista), "novos": novos}
    if len(lista) < _min_exemplos() and not forcar:
        return _fim(rel | {"promovido": False, "motivo": f"poucos exemplos ({len(lista)} de {_min_exemplos()})"})
    if novos < MIN_NOVOS and not forcar:
        return _fim(rel | {"promovido": False, "motivo": f"so {novos} exemplo(s) novo(s) desde o ultimo treino"})
    treino, val = separar(lista)
    cfg = trainer.config({**(cfg or {}), **({"base_model": base} if base else {})})
    casos = evaluator.casos() if casos is None else casos
    modelo, tok = trainer.carregar(cfg["base_model"])
    rel["base"] = _medir(modelo, tok, val, casos)
    pasta = RUNS / datetime.now().strftime("%Y%m%d-%H%M%S")
    res = trainer.treinar(treino, pasta, {**cfg, "min_exemplos": 1}, modelo=modelo, tok=tok)
    if not res["ok"]:
        return _fim(rel | {"promovido": False, "motivo": res["motivo"]})
    rel["treino"] = {"perdas": res["perdas"], "segundos": res["segundos"], "pasta": str(pasta),
                     "base_model": cfg["base_model"], "exemplos_treino": len(treino), "exemplos_validacao": len(val)}
    rel["novo"] = _medir(res["modelo"], res["tok"], val, casos)
    ok, motivo = evaluator.aprovar(rel["base"], rel["novo"])
    rel |= {"promovido": ok, "motivo": motivo}
    if ok:
        ATUAL.parent.mkdir(parents=True, exist_ok=True)
        ATUAL.write_text(json.dumps({"base": cfg["base_model"], "adaptador": str(pasta), "quando": rel["quando"],
                                     "motivo": motivo}, ensure_ascii=False, indent=1), encoding="utf-8")
    ESTADO.parent.mkdir(parents=True, exist_ok=True)
    ESTADO.write_text(json.dumps({"exemplos": len(lista), "ultimo": rel["quando"]}), encoding="utf-8")
    rel["segundos"] = round(time.time() - inicio, 1)
    return _fim(rel)


def _fim(rel: dict) -> dict:
    exportar.PASTA.mkdir(parents=True, exist_ok=True)
    (exportar.PASTA / f"relatorio-{rel['quando'].replace(':', '')}.json").write_text(
        json.dumps(rel, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        from features import actionlog
        actionlog.record("treino", "lora_noturno", {k: rel.get(k) for k in ("exemplos", "novos", "promovido", "motivo")},
                         dry_run=False, ok=True)
    except Exception:
        pass
    log.info("[TREINO] %s: %s", "promovido" if rel.get("promovido") else "nao promovido", rel.get("motivo"))
    return rel


def ligado() -> bool:
    return os.getenv("JARVIS_TREINO_NOTURNO", "0").strip().lower() in ("1", "true", "on", "sim")


def segundos_ate(hora: int = HORA, agora: datetime | None = None) -> float:
    agora = agora or datetime.now()
    alvo = agora.replace(hour=hora, minute=0, second=0, microsecond=0)
    if alvo <= agora:
        alvo += timedelta(days=1)
    return (alvo - agora).total_seconds()


async def laco() -> None:
    """Uma vez por noite, num processo separado (a memoria do treino nao fica no servidor)."""
    import asyncio
    while True:
        await asyncio.sleep(segundos_ate())
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "training.noturno", cwd=str(Path(__file__).resolve().parents[1]),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await proc.communicate()
            if proc.returncode:
                log.warning("[TREINO] terminou com erro %s: %s", proc.returncode, err.decode(errors="ignore")[-400:])
        except Exception as e:
            log.warning("[TREINO] nao rodou: %s", e)
        await asyncio.sleep(60)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description="Treino noturno do modelo proprio")
    ap.add_argument("--forcar", action="store_true", help="treina mesmo com poucos exemplos novos")
    ap.add_argument("--base", help="modelo base do Hugging Face (padrao: Qwen2.5 0,5B)")
    a = ap.parse_args(argv)
    rel = rodar(forcar=a.forcar, base=a.base)
    print(json.dumps({k: v for k, v in rel.items() if k not in ("base", "novo")}, ensure_ascii=False, indent=1))
    for lado in ("base", "novo"):
        if lado in rel:
            print(f"{lado}: perda {rel[lado]['perda']} prova {rel[lado]['prova']['acertos']}/{rel[lado]['prova']['total']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
