"""O que as referencias fazem de verdade: agir no item exato que foi mostrado e achar os pedidos de ontem."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from services import ferramentas as fx
from services.ferramentas import Resultado, ferramenta

# ── Ferramentas pelo item exato (o modelo nao as ve: quando nunca casa) ──────

_NUNCA = r"(?!)"
_ABRE_SEM_RISCO = {".pdf", ".txt", ".md", ".csv", ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp", ".png",
                   ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav", ".ogg", ".flac", ".mp4", ".mkv", ".webm"}


@ferramenta("cancelar_lembrete_escolhido", "Cancela um lembrete pelo número.", {"id": {"type": "integer"}}, acao=True,
            rotulo="Cancelando lembrete", obrigatorios=("id",), quando=_NUNCA)
def cancelar_lembrete_escolhido(id: int) -> Resultado:
    # pelo id: "academia" tambem cancelaria "academia do Joao"
    linhas = fx._ler_lembretes([id])
    if not linhas:
        return Resultado(False, "Esse lembrete já não está marcado, senhor.")
    fx._estado_lembretes([id], 0, 2)
    from services import lembretes as lb
    txt = f"Cancelei o lembrete de {linhas[0][0]}, {lb._falar_quando(linhas[0][1], dias=linhas[0][2])}."
    return Resultado(True, txt, txt, lambda: fx._estado_lembretes([id], 2, 0))


@ferramenta("concluir_tarefa_escolhida", "Conclui uma tarefa pelo número.", {"id": {"type": "integer"}}, acao=True,
            rotulo="Concluindo a tarefa", obrigatorios=("id",), quando=_NUNCA)
def concluir_tarefa_escolhida(id: int) -> Resultado:
    from productivity import store
    t = next((t for t in store.todo_list(include_done=False) if t["id"] == id), None)
    if not t or not store.todo_set_done(id, True):
        return Resultado(False, "Essa tarefa já não está pendente, senhor.")
    return Resultado(True, f"Tarefa concluída: {t['title']}.", "", lambda: store.todo_set_done(id, False))


@ferramenta("abrir_arquivo_escolhido", "Abre um arquivo pelo caminho.", {"caminho": {"type": "string"}}, acao=True,
            rotulo="Abrindo o arquivo", obrigatorios=("caminho",), quando=_NUNCA)
def abrir_arquivo_escolhido(caminho: str) -> Resultado:
    if not fx._desktop():
        return Resultado(False, "Não consigo abrir arquivos neste computador agora, senhor.")
    p = Path(caminho).expanduser()
    if not p.is_file() or not fx._permitido(p):
        return Resultado(False, f"Não achei mais o arquivo {p.name}, senhor.")
    # script e programa rodariam ao "abrir": mostra a pasta e o Senhor decide
    seguro = p.suffix.lower() in _ABRE_SEM_RISCO
    if not _abrir_no_sistema(p if seguro else p.parent):
        return Resultado(False, f"Não consegui abrir {p.name}, senhor.")
    return Resultado(True, f"Abrindo {p.name}, senhor." if seguro else f"Não abro esse tipo de arquivo direto; abri a pasta de {p.name}, senhor.")


def _abrir_no_sistema(p: Path) -> bool:
    if os.name == "nt":
        try:
            os.startfile(str(p))  # type: ignore[attr-defined]
            return True
        except OSError:
            return False
    from services import command_agent as ca
    return ca._spawn(["xdg-open", str(p)])


# ── Ontem ────────────────────────────────────────────────────────────────────

def de_ontem(serve: Callable[[str], bool]) -> list[tuple[float, str]]:
    """(hora, pedido) das acoes de ontem: caderno (a frase do Senhor) e, sem ele, o registro de acoes."""
    hoje = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    ini, fim = (hoje - timedelta(days=1)).timestamp(), hoje.timestamp()
    from services import caderno
    if caderno.ligado():
        c = caderno._conn()
        try:
            linhas = c.execute("SELECT ts, pergunta FROM experiencias WHERE ts >= ? AND ts < ? AND length(pergunta) <= 140 "
                               "AND resultado NOT IN ('erro', 'errado', 'nao_entendeu', 'recusa') ORDER BY ts", (ini, fim)).fetchall()
        finally:
            c.close()
        feitos = [(ts, p) for ts, p in linhas if serve(p)]
        if feitos:
            return feitos
    from features import actionlog
    frase = {"tocar_musica": ("toca {}", "busca"), "abrir": ("abre {}", "alvo")}
    return [(r["ts"], frase[r["action"]][0].format(a[frase[r["action"]][1]])) for r in reversed(actionlog.recent("friday", 500))
            if ini <= r["ts"] < fim and r["ok"] and r["action"] in frase
            and isinstance(a := r["detail"].get("argumentos"), dict) and a.get(frase[r["action"]][1])]
