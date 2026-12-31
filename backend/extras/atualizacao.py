"""Atualizar a si mesma: "tem atualização?" e "se atualiza".

Quem atualiza e scripts/atualizar.sh, que tambem volta sozinho se a versao nova
nao subir. Aqui so se pergunta, pede o "sim" e solta o script FORA do servico
(systemd-run): ele reinicia a Sexta-Feira no meio do caminho. O resultado fica em
<dados>/atualizacao/resultado.json e ela conta uma vez, quando volta.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import extras
from services.ferramentas import Resultado, _norm, ferramenta

log = logging.getLogger("jarvis.atualizacao")

NOME = "atualizacao"
PASSO = "Procurando atualização no GitHub"
RAIZ = Path(__file__).resolve().parents[2]
COMANDO = "./scripts/atualizar.sh"
MAX_TITULOS = 10
CONTAR_ATE = 24 * 3600          # resultado mais velho que isto nao e mais noticia
_PROVA = "prova-"

_COISA = r"(?:atualizac(?:ao|oes)|versao nova|nova versao)"
_DELA = r"(?:sua|nova|disponivel|pendente|(?:pra|para) (?:voce|vc)|d[ao] (?:friday|jarvis)|no github)"
_TEM = re.compile(
    rf"(?:(?:ve|veja|ver|verifica|verifique|confere|olha|procura) (?:ai )?se )?(?:tem|ha|existe|saiu|chegou)(?: (?:alguma|uma|sua|nova))* {_COISA}(?: {_DELA})*"
    rf"|(?:verifica|procura|busca) (?:por )?(?:(?:a|as|suas?) )*atualizac(?:ao|oes)(?: {_DELA})*"
    r"|(?:voce|vc|friday) (?:esta|ta) (?:atualizada|na ultima versao)")
_PODE = r"(?:(?:(?:voce |vc )?(?:pode|consegue)|quero que (?:voce|vc)|vai|entao) )?"
_SE = re.compile(
    rf"{_PODE}(?:se (?:auto)?atualiz(?:a|e|ar)|atualiz(?:e|ar)-se|atualiz(?:a|e|ar) (?:(?:voce|vc)(?: mesma)?|(?:a |o )?(?:friday|jarvis)|(?:o )?seu (?:codigo|sistema))"
    rf"|(?:instal|baix|aplic)(?:a|e|ar) (?:(?:a|essa) )?(?:sua {_COISA}|{_COISA} (?:sua|d[ao] (?:friday|jarvis))))")
_COMO = re.compile(r"(?:(?:voce|vc) )?(?:ja )?se atualizou|(?:deu certo|funcionou|como foi|terminou|acabou) (?:(?:a|sua) )+atualizacao"
                   r"|(?:a |sua )+atualizacao (?:deu certo|funcionou|terminou|acabou)"
                   r"|qual (?:e )?(?:a )?sua versao|(?:em )?que versao (?:voce|vc) (?:esta|e)")


def _limpo(pergunta: str) -> str:
    t = re.sub(r"^(?:(?:ei|ok|oi) )?(?:friday|jarvis)[ ,.:!]+", "", _norm(pergunta)[:200])
    t = re.sub(r"^por favor[ ,]+", "", t).strip(" .!?,")
    return re.sub(r"[ ,]+(?:friday|jarvis|por favor|agora|ai|hoje)$", "", t)


def _pasta() -> Path:
    p = extras.pasta_dados() / "atualizacao"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _script() -> Path:
    return RAIZ / "scripts" / "atualizar.sh"


def _impede() -> str:
    """Por que daqui nao da para ver ou instalar atualizacao ("" = da)."""
    if not sys.platform.startswith("linux"):
        return "Só sei me atualizar no Linux, senhor. Neste computador, use git pull e me reinicie."
    if not _script().is_file() or not (RAIZ / ".git").exists() or not shutil.which("git"):
        return "Não consigo me atualizar daqui, senhor: esta cópia não veio do git."
    return ""


def _dois(t: str) -> tuple[str, str]:
    return t, t


# ── Tem atualizacao? ─────────────────────────────────────────────────────────

def serve(pergunta: str, sessao: str) -> bool:
    return len(pergunta) < 200 and bool(_TEM.fullmatch(_limpo(pergunta)))


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if not serve(pergunta, sessao):
        return None
    if (motivo := _impede()):
        return _dois(motivo)
    try:
        r = subprocess.run(["bash", str(_script()), "--ver"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=150, cwd=RAIZ, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("[ATUALIZAR] --ver: %s", e)
        return _dois("Não consegui consultar o GitHub agora, senhor.")
    if r.returncode:
        motivo = (r.stderr.strip().splitlines() or ["não sei o motivo"])[-1].strip(" ✘")
        return f"Não consegui ver se há atualização, senhor: {motivo}.", "Não consegui ver se há atualização, senhor."
    linhas = r.stdout.splitlines()
    m = re.match(r"Há (\d+) novidades?", linhas[0] if linhas else "")
    notas = [li.strip(" !") for li in linhas if li.startswith("  ! ")]
    if not m:
        return "\n".join(["Já estou na versão mais nova, senhor.", *notas]), "Já estou na versão mais nova, senhor."
    # o titulo de um commit e texto de fora: so aparece na tela, nunca vai ao modelo
    titulos = [re.sub(r"[\x00-\x1f]", "", li[4:]) for li in linhas if li.startswith("  - ")]
    n = int(m[1])
    fala = f"Há {n} novidade{'s' if n != 1 else ''} para mim, senhor."
    card = [fala, *(f"- {t}" for t in titulos[:MAX_TITULOS])]
    if len(titulos) > MAX_TITULOS:
        card.append(f"- e mais {len(titulos) - MAX_TITULOS}")
    card += notas
    if any("--trocar" in x or "Tire do caminho" in x for x in notas):
        fala += " Mas esta cópia precisa de um ajuste seu antes; está na tela."
    elif not sessao.startswith(_PROVA):
        pergunta_final = "Quer que eu me atualize agora?"
        extras.confirmar(sessao, "atualizar_friday", {}, pergunta_final)
        card.append(pergunta_final)
        fala += f" {pergunta_final}"
    return "\n".join(card), fala


# ── Se atualiza ──────────────────────────────────────────────────────────────

def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > 200:
        return None
    t = _limpo(pergunta)
    if _COMO.fullmatch(t):
        return _dois(_ultima())
    if not _SE.fullmatch(t):
        return None
    if (motivo := _impede()):
        return _dois(motivo)
    if sessao.startswith(_PROVA):
        return _dois("(simulado) Eu perguntaria antes de me atualizar.")
    return extras.confirmar(sessao, "atualizar_friday", {},
                            "Baixo a versão nova e reinicio: fico fora por alguns minutos. Se algo der errado, volto para a de agora. Posso?")


@ferramenta("atualizar_friday", "Atualiza a propria Sexta-Feira com a versao nova do GitHub e a reinicia.", {},
            acao=True, rotulo="Começando a atualização", confirma=True, disponivel=lambda: not _impede(),
            quando=r"\bse atualiz(?:a|e|ar)\b|\batualiz(?:a|e|ar) (?:a |o )?(?:friday|jarvis)\b")
def atualizar_friday() -> Resultado:
    if (motivo := _impede()):
        return Resultado(False, motivo)
    a_mao = f"No terminal, na pasta do projeto, rode {COMANDO}"
    if not shutil.which("systemd-run"):
        return Resultado(False, f"Não consigo me reiniciar sozinha neste PC, senhor. {a_mao}")
    cmd = ["systemd-run", "--user", "--collect", "--quiet", "--unit=friday-atualizar", f"--working-directory={RAIZ}"]
    if os.getenv("JARVIS_EXTRAS_DIR"):
        cmd.append(f"--setenv=JARVIS_EXTRAS_DIR={extras.pasta_dados().resolve()}")
    try:
        r = subprocess.run([*cmd, "bash", str(_script()), "--avisar"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=20, stdin=subprocess.DEVNULL)
        falha = r.stderr.strip() if r.returncode else ""
    except (OSError, subprocess.TimeoutExpired) as e:
        r, falha = None, str(e)
    if r is not None and r.returncode == 0:
        return Resultado(True, "Comecei a atualização, senhor. Vou reiniciar no meio e conto o resultado quando voltar.")
    if "already" in falha:
        return Resultado(False, "Já há uma atualização em andamento, senhor.")
    log.warning("[ATUALIZAR] systemd-run: %s", falha[:300])
    return Resultado(False, f"Não consegui começar a atualização, senhor. {a_mao}")


# ── Contar o resultado ───────────────────────────────────────────────────────

def _versao() -> str:
    """O commit em que este processo subiu."""
    try:
        r = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], capture_output=True, text=True, timeout=10, cwd=RAIZ)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _marcar_no_ar() -> None:
    """O atualizar.sh so da a troca por certa quando le aqui a versao nova."""
    if (v := _versao()):
        novo = _pasta() / "no_ar.tmp"
        novo.write_text(v + "\n", encoding="utf-8")
        novo.replace(_pasta() / "no_ar")


def _resultado() -> dict | None:
    try:
        r = json.loads((_pasta() / "resultado.json").read_text(encoding="utf-8"))
        return r if isinstance(r, dict) and r.get("mensagem") and float(r["quando"]) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _ultima() -> str:
    try:
        v = (_pasta() / "no_ar").read_text(encoding="utf-8").strip()[:7]
    except OSError:
        v = ""
    v = v or _versao()[:7]
    partes = [f"Estou na versão {v}, senhor."] if v else []
    if (r := _resultado()):
        partes.append(f"Última atualização, {time.strftime('%d/%m às %H:%M', time.localtime(float(r['quando'])))}: {r['mensagem']}")
    else:
        partes.append("Ainda não me atualizei por aqui.")
    return " ".join(partes)


def _novidade() -> dict | None:
    """Resultado de um "se atualiza" que ainda nao foi contado."""
    r = _resultado()
    if not r or not r.get("avisar") or time.time() - float(r["quando"]) > CONTAR_ATE:
        return None
    try:
        contado = (_pasta() / "contado").read_text(encoding="utf-8").strip()
    except OSError:
        contado = ""
    return None if contado == str(r["quando"]) else r


def _contar(r: dict) -> bool:
    if not extras.avisar(f"Senhor, {r['mensagem'][0].lower()}{r['mensagem'][1:]}"):
        return False
    (_pasta() / "contado").write_text(str(r["quando"]), encoding="utf-8")
    return True


async def laco() -> None:
    await asyncio.to_thread(_marcar_no_ar)
    while True:
        await asyncio.sleep(5)
        try:
            r = _novidade()
            if r:
                await asyncio.sleep(8)           # a tela leva alguns segundos para se reconectar
                _contar(r)
        except Exception as e:
            log.warning("[ATUALIZAR] aviso: %s", e)
