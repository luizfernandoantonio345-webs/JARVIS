"""
Catalogo de acoes disparaveis de fora (Stream Deck, hotkey global, atalho do
celular) por POST /api/actions/{nome}.

So o que ja e seguro na v6:
  - rotina:<nome>  -> rotinas da Produtividade (abrir site/app, timer, falar...);
  - comando        -> qualquer comando de voz da v6 (texto no corpo);
  - falar          -> a Sexta-Feira fala/mostra um texto;
  - clima          -> fala o tempo agora na cidade do widget.
Nada que apague, encerre ou desative coisas no sistema: isso continua so
pela tela, com simulacao e confirmacao.
"""
from __future__ import annotations

import asyncio
from typing import Any

from features import enabled
from features.commands import entregar, interceptar
from features.hub import hub

from . import weather


class ActionError(Exception):
    pass


def catalog() -> list[dict]:
    out = [
        {"nome": "comando", "descricao": "Roda um comando de voz da v6",
         "corpo": {"texto": "o que os agentes estão fazendo?"}},
        {"nome": "falar", "descricao": "A Sexta-Feira fala e mostra um texto", "corpo": {"texto": "Reunião em 5 minutos"}},
        {"nome": "clima", "descricao": "Fala o tempo agora na cidade do widget", "corpo": {}},
    ]
    if enabled("productivity"):
        from productivity import store
        for r in store.routine_list():
            out.append({"nome": f"rotina:{r['name']}", "descricao": f"Rotina com {len(r['steps'])} passos",
                        "corpo": {}})
    return out


async def _say(texto: str, level: str = "info") -> None:
    await hub.publish("ui", "notify", {"toast": texto, "speak": texto, "level": level})


async def run(nome: str, body: dict[str, Any]) -> dict:
    texto = str(body.get("texto") or "").strip()[:300]
    if nome == "falar":
        if not texto:
            raise ActionError("faltou 'texto'")
        await _say(texto)
        return {"ok": True, "texto": texto}
    if nome == "comando":
        if not texto:
            raise ActionError("faltou 'texto'")
        resp = await asyncio.to_thread(interceptar, texto)
        if resp is None:
            raise ActionError("não é um comando da v6 (veja a lista em /api/commands)")
        entregar(resp)
        return {"ok": True, "comando": resp.comando, "texto": resp.texto}
    if nome == "clima":
        f = await weather.forecast()
        if f["status"] == "sem_cidade":
            raise ActionError("defina a cidade no widget de clima")
        if f["status"] == "indisponivel":
            raise ActionError("Open-Meteo indisponível agora")
        t = (f"Em {f['cidade']['nome']}: {round(f['temperatura_c'])} graus, {f['condicao']}, "
             f"sensação de {round(f['sensacao_c'])}.")
        await _say(t)
        return {"ok": True, "texto": t}
    if nome.startswith("rotina:"):
        if not enabled("productivity"):
            raise ActionError("rotinas precisam de FEATURE_PRODUCTIVITY")
        from productivity import routines, store
        r = store.routine_find(nome[7:])
        if r is None:
            raise ActionError(f"rotina não encontrada: {nome[7:]}")
        res = await asyncio.to_thread(routines.run, r)
        await _say(res["speech"], "ok")
        return {"ok": True, "rotina": r["name"], "passos_ok": res["ok"], "total": res["total"]}
    raise KeyError(nome)
