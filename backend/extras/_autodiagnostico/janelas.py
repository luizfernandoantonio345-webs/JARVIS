"""As janelas abertas, vistas por dentro (cada uma manda uma batida) e pelo servidor.

A batida vai por HTTP, nao pelo WebSocket: e assim que uma janela desconectada
consegue dizer que esta desconectada.
"""
from __future__ import annotations

import logging
import re
import sys
import threading
import time
from collections import deque
from pathlib import Path

from .base import ATENCAO, ERRO, OK, Resultado

log = logging.getLogger("jarvis.tela")

FRENTE = Path(__file__).resolve().parents[3] / "frontend"
VIVA_S = 150                     # o Chrome segura o relogio de janela escondida em 1 min
ESQUECE_S = 900
DUPLA_S = 600                    # quanto uma voz dobrada fica no relatorio
JUNTAS_S = 1.0
EDITANDO_S = 120
MAX_JANELAS = 20
_VERSAO = re.compile(r"/static/([\w./-]+\.(?:js|css))\?v=(\d+)")

TRAVOU_MS = 2000
_janelas: dict[str, dict] = {}
_forcar: set[str] = set()
_trava = threading.Lock()


def deste_pc(ip: str) -> bool:
    if ip in ("127.0.0.1", "::1", "testclient"):
        return True
    try:                                                     # aberta aqui mesmo, pelo endereco do Tailscale
        import psutil
        return any(ip == a.address for lista in psutil.net_if_addrs().values() for a in lista)
    except Exception:
        return False


def velhos(versoes: list[str], agora: float) -> dict[str, int]:
    """{arquivo: versao no disco} do que a janela carregou e ja mudou."""
    saida = {}
    for v in versoes:
        m = _VERSAO.fullmatch(v)
        if not m or ".." in m[1]:
            continue
        try:
            disco = int((FRENTE / m[1]).stat().st_mtime)
        except OSError:
            continue
        if disco != int(m[2]) and agora - disco > EDITANDO_S:
            saida[m[1]] = disco
    return saida


def batida(d: dict, ip: str, agora: float | None = None) -> dict:
    """Guarda o relato da janela e responde o que ela deve fazer."""
    agora = agora or time.time()
    antigos = velhos(d["versoes"], agora)
    with _trava:
        for k in [k for k, j in _janelas.items() if agora - j["visto"] > ESQUECE_S]:
            del _janelas[k]
        if d["id"] not in _janelas and len(_janelas) >= MAX_JANELAS:
            return {"recarregar": ""}
        j = _janelas.setdefault(d["id"], {"falas": deque(maxlen=20)})
        j.update(visto=agora, pc=deste_pc(ip), endereco=d["endereco"], ws=d["ws"], mic=d["mic"],
                 bloqueada=d["bloqueada"], velhos=sorted(antigos))
        rosto = d.get("rosto") or {}
        if rosto.get("pior", 0) >= TRAVOU_MS:
            j["travou"] = (agora, rosto["pior"] / 1000)
            log.warning("[TELA] o rosto parou %.1f s (%.0f quadros por segundo, microfone %s)",
                        rosto["pior"] / 1000, rosto.get("fps", 0), "ligado" if d["mic"] else "desligado")
        for ini, fim in d["falas"]:
            trecho = (agora - ini / 1000, agora - fim / 1000)
            if j["falas"] and abs(j["falas"][-1][0] - trecho[0]) < 1:
                j["falas"].pop()                             # a mesma fala, agora mais comprida
            j["falas"].append(trecho)
        forcar = d["id"] in _forcar
        _forcar.discard(d["id"])
    alvo = "-".join(str(v) for v in sorted(antigos.values())[-3:])
    return {"recarregar": alvo or ("agora" if forcar else ""), "forcar": forcar}


def vivas(agora: float | None = None) -> list[dict]:
    agora = agora or time.time()
    with _trava:
        return [{"id": k, **j} for k, j in _janelas.items() if agora - j["visto"] <= VIVA_S]


def gerente():
    """O ConnectionManager em uso. O servico sobe como backend.main; importar `main`
    daqui criaria uma segunda Sexta-Feira dentro do processo."""
    for n in ("backend.main", "main", "__main__"):
        g = getattr(sys.modules.get(n), "manager", None)
        if g is not None:
            return g
    return None


def _ligadas() -> int:
    g = gerente()
    return len(g.janelas_locais()) if g else 0


def _s(n: int, um: str, varios: str) -> str:
    return um if n == 1 else f"{n} {varios}"


def checar() -> Resultado:
    lista = [j for j in vivas() if j["pc"]]
    fora = [j for j in lista if not j["ws"]]
    if fora:
        return Resultado(ERRO, _s(len(fora), "uma janela aberta está desconectada de mim: ela não ouve nem fala.",
                                  "janelas abertas estão desconectadas de mim: não ouvem nem falam."),
                         "Recarregue a janela com F5.", "janelas")
    atras = [j for j in lista if j["velhos"]]
    if atras:
        return Resultado(ERRO, "a janela usa uma versão antiga da tela (" + ", ".join(atras[0]["velhos"][:3]) + ").",
                         "Recarregue com Ctrl+Shift+R.", "janelas")
    # so conta quem o servidor ve como local: a aberta pelo Tailscale e "remota" para ele
    mudas = _ligadas() - sum(j["endereco"] in ("localhost", "127.0.0.1", "::1", "[::1]") for j in lista)
    if mudas > 0:
        return Resultado(ERRO, _s(mudas, "uma janela conectada não responde às checagens: está com código antigo ou travada.",
                                  "janelas conectadas não respondem às checagens: estão com código antigo ou travadas."),
                         "Feche e abra a janela de novo, ou use Ctrl+Shift+R.")
    if any(j["bloqueada"] for j in lista):
        return Resultado(ATENCAO, "o navegador segurou o som da janela até alguém clicar nela.", "Clique uma vez na janela.")
    travou = [j["travou"] for j in lista if j.get("travou") and time.time() - j["travou"][0] < 1800]
    if travou:
        quando, s = max(travou)
        return Resultado(ATENCAO, f"o rosto parou por {s:.0f} segundos às {time.strftime('%Hh%M', time.localtime(quando))}.",
                         "Se repetir, recarregue a janela.", "janelas")
    if not lista:
        return Resultado(OK, "nenhuma janela aberta neste PC; falo pela caixa de som.")
    return Resultado(OK, _s(len(lista), "uma janela aberta e conectada.", "janelas conectadas; só uma delas fala."))


def _falaram_juntas(lista: list[dict], agora: float) -> float:
    """Quando duas janelas deste PC tocaram voz ao mesmo tempo pela ultima vez (0 = nao)."""
    ultima = 0.0
    for i, a in enumerate(lista):
        for b in lista[i + 1:]:
            for ai, af in list(a["falas"]):
                for bi, bf in list(b["falas"]):
                    fim = min(af, bf)
                    if fim - max(ai, bi) >= JUNTAS_S and agora - fim <= DUPLA_S:
                        ultima = max(ultima, fim)
    return ultima


def checar_voz_dupla() -> Resultado:
    from voice_v2.output import _saida_configurada
    agora = time.time()
    with _trava:
        lista = [dict(j) for j in _janelas.values() if j["pc"]]
    abertas = [j for j in lista if agora - j["visto"] <= VIVA_S]
    saida = _saida_configurada()
    if saida != "browser" and (abertas or _ligadas()):
        return Resultado(ERRO, "a voz sai em dobro: pela janela e pela caixa de som do servidor.",
                         "Ponha JARVIS_TTS_OUTPUT=browser no .env e me reinicie.")
    enderecos = sorted({j["endereco"] for j in abertas})
    if len(abertas) > 1 and len(enderecos) > 1 and any(e not in ("localhost", "127.0.0.1", "::1", "[::1]") for e in enderecos):
        return Resultado(ERRO, f"há janelas neste PC em endereços diferentes ({', '.join(enderecos)}): as duas falam.",
                         "Feche uma delas e use só a de localhost.")
    if (quando := _falaram_juntas(lista, agora)):
        return Resultado(ERRO, f"duas janelas falaram ao mesmo tempo às {time.strftime('%H:%M', time.localtime(quando))}.",
                         "Feche uma das janelas.", "janelas")
    return Resultado(OK, "só um lugar fala por vez.")


def pedir_recarga() -> int:
    with _trava:
        agora = time.time()
        ids = [k for k, j in _janelas.items() if j["pc"] and agora - j["visto"] <= VIVA_S]
        _forcar.update(ids)
    return len(ids)
