"""
Modelo proprio em uso (docs/v6/ROADMAP.md, item 14).

training/runs/atual.json aponta o adaptador aprovado pelo portao
(training/evaluator.py). So e usado com JARVIS_USE_FINE_TUNED_MODEL=1.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

log = logging.getLogger("jarvis.treino")

RUNS = Path(os.getenv("JARVIS_TREINO_RUNS") or Path(__file__).resolve().parent / "runs")
ATUAL = RUNS / "atual.json"


class FineTunedModelManager:
    def __init__(self, marcador: Path = ATUAL) -> None:
        self.marcador = Path(marcador)
        self._carregado: tuple | None = None
        self._de: str | None = None

    def info(self) -> dict | None:
        try:
            dados = json.loads(self.marcador.read_text(encoding="utf-8"))
        except Exception:
            return None
        return dados if Path(dados.get("adaptador", "")).exists() else None

    def available(self) -> bool:
        return self.info() is not None

    def load(self):
        info = self.info()
        if info is None:
            return None
        if self._carregado is None or self._de != info["adaptador"]:
            try:
                from training import trainer
                self._carregado = trainer.carregar(info["base"], info["adaptador"])
                self._de = info["adaptador"]
            except Exception as e:
                log.warning("[TREINO] modelo proprio nao carregou: %s", e)
                return None
        return self._carregado

    def gerar(self, messages: list[dict]) -> str | None:
        """Responde a ultima pergunta do usuario com o modelo proprio."""
        carregado = self.load()
        pergunta = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        if carregado is None or not pergunta:
            return None
        from training import trainer
        return trainer.gerar(*carregado, pergunta, max_novos=400) or None


_manager = FineTunedModelManager()


def get_fine_tuned_model_manager() -> FineTunedModelManager:
    return _manager
