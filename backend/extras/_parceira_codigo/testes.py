"""Descobre e roda os testes de um projeto do Senhor, um por vez, e lê o que falhou."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from extras._parceira_codigo import processo, repositorio, revisao

log = logging.getLogger("jarvis.extras.parceira_codigo")

GUARDAR = 400_000               # fim da saída: é onde ficam as falhas e o total
MAX_SUITES = 4
MAX_FALHAS = 10
_TABELA = ("CREATE TABLE IF NOT EXISTS testes (pasta TEXT PRIMARY KEY, quando REAL, ok INTEGER, card TEXT, "
           "fala TEXT, resumo TEXT, commit_id TEXT)")
_PULAR = {"node_modules", "__pycache__", "venv", "env", "dist", "build", "target", "vendor", "site-packages"}


def tempo_maximo() -> int:
    try:
        return max(10, min(3600, int(os.getenv("JARVIS_TESTES_TEMPO") or 600)))
    except ValueError:
        return 600


# ── Qual comando? ────────────────────────────────────────────────────────────

@dataclass
class Suite:
    pasta: Path
    tipo: str                                   # pytest | unittest | django | js | go | rust
    cmd: list[str] = field(default_factory=list)
    falta: str = ""                             # por que não dá para rodar


def _texto(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:200_000]
    except OSError:
        return ""


def _tem_teste_python(d: Path) -> bool:
    if (d / "pytest.ini").is_file() or (d / "conftest.py").is_file() or "[tool.pytest" in _texto(d / "pyproject.toml") or \
            "[tool:pytest]" in _texto(d / "setup.cfg") or "[pytest]" in _texto(d / "tox.ini"):
        return True
    return any(any(q.glob(g)) for q in (d, d / "tests", d / "test") if q.is_dir() for g in ("test_*.py", "*_test.py", "*/test_*.py"))


def _python(d: Path, raiz: Path) -> tuple[str, bool]:
    """(python do projeto, é um ambiente dele?)"""
    for base in dict.fromkeys((d, raiz)):
        for v in (".venv", "venv", "env"):
            for exe in (base / v / "bin" / "python", base / v / "Scripts" / "python.exe"):
                if exe.is_file():
                    return str(exe), True
    return shutil.which("python3") or shutil.which("python") or sys.executable, False


def _tem_modulo(py: str, modulo: str) -> bool:
    r = processo.rodar([py, "-c", f"import importlib.util as u, sys; sys.exit(u.find_spec('{modulo}') is None)"],
                       Path.home(), processo.ambiente(), 20, 2000)
    return r.ok


def _suite_python(d: Path, raiz: Path) -> Suite | None:
    if not _tem_teste_python(d):
        if (d / "manage.py").is_file():
            return Suite(d, "django", [_python(d, raiz)[0], "manage.py", "test", "--noinput"])
        return None
    py, proprio = _python(d, raiz)
    if not proprio and not _tem_modulo(py, "pytest"):
        py = sys.executable                     # sem ambiente no projeto: o da Sexta-Feira serve se tiver o pytest
    if _tem_modulo(py, "pytest"):
        # sem -q: somado ao -q de um pytest.ini, o total sumiria
        return Suite(d, "pytest", [py, "-m", "pytest", "--tb=short", "--color=no", "-rfE", "-p", "no:cacheprovider"])
    fontes = [_texto(f) for q in (d, d / "tests", d / "test") if q.is_dir() for f in list(q.glob("test_*.py"))[:20]]
    if fontes and all("unittest" in f and "pytest" not in f for f in fontes):
        return Suite(d, "unittest", [py, "-m", "unittest", "discover", *(["-s", "tests", "-t", "."] if (d / "tests" / "__init__.py").is_file()
                                                                         else ["-s", "tests"] if (d / "tests").is_dir() else [])])
    return Suite(d, "pytest", falta="falta o pytest no .venv do projeto" if proprio else "o projeto não tem .venv e não achei o pytest neste PC")


def _suite_js(d: Path) -> Suite | None:
    try:
        pacote = json.loads(_texto(d / "package.json") or "{}")
        script = str((pacote.get("scripts") or {}).get("test") or "")
    except (ValueError, AttributeError):
        return None
    if not script or "no test specified" in script:
        return None
    if (pacote.get("dependencies") or pacote.get("devDependencies")) and not any((x / "node_modules").is_dir() for x in (d, d.parent)):
        return Suite(d, "js", falta="faltam as dependências: rode o npm install nessa pasta")
    from services import programador
    quer = next((g for trava, g in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun"))
                 if (d / trava).is_file()), "npm")
    exe = programador._npm() if quer == "npm" else shutil.which(quer)
    if not exe:
        return Suite(d, "js", falta=f"o {quer} não está instalado neste PC")
    return Suite(d, "js", [exe, "run", "test"])


def _suites_em(d: Path, raiz: Path) -> list[Suite]:
    achadas = [s for s in (_suite_python(d, raiz), _suite_js(d) if (d / "package.json").is_file() else None) if s]
    for marca, tipo, exe, args in (("go.mod", "go", "go", ["test", "./..."]), ("Cargo.toml", "rust", "cargo", ["test"])):
        if (d / marca).is_file():
            caminho = shutil.which(exe)
            achadas.append(Suite(d, tipo, [caminho, *args]) if caminho else Suite(d, tipo, falta=f"o {exe} não está instalado neste PC"))
    return achadas


def suites(raiz: Path) -> list[Suite]:
    """As da raiz; e as de backend/, frontend/... quando a raiz não tem daquele tipo."""
    achadas = _suites_em(raiz, raiz)
    tipos = {"py" if s.tipo in ("pytest", "unittest", "django") else s.tipo for s in achadas}
    try:
        subs = [d for d in sorted(raiz.iterdir()) if d.is_dir() and not d.is_symlink() and not d.name.startswith(".")
                and d.name not in _PULAR | {"tests", "test"}]
    except OSError:
        subs = []
    for d in subs[:40]:
        achadas += [s for s in _suites_em(d, raiz) if ("py" if s.tipo in ("pytest", "unittest", "django") else s.tipo) not in tipos]
    return achadas[:MAX_SUITES]


# ── Ler a saída ──────────────────────────────────────────────────────────────

@dataclass
class Falha:
    nome: str
    onde: str = ""                              # arquivo:linha
    erro: str = ""


@dataclass
class Resultado:
    ok: bool
    passaram: int = 0
    falharam: int = 0
    falhas: list[Falha] = field(default_factory=list)
    motivo: str = ""                            # não rodou até o fim


_LOCAL = re.compile(r"((?:[A-Za-z]:)?[\w./\\@-]*[\w-]\.(?:py|[cm]?[jt]sx?|go|rs|vue)):(\d+)")
_DE_FORA = re.compile(r"node_modules|site-packages|node:internal|[\\/]lib[\\/]python|<frozen|\.cargo[\\/]|rustc")


def _onde(bloco: str, pasta: Path, ultimo: bool = False) -> str:
    achados = [f"{_curto(m.group(1), pasta)}:{m.group(2)}" for li in bloco.splitlines() if not _DE_FORA.search(li)
               for m in _LOCAL.finditer(li.replace("file://", ""))]
    return (achados[-1] if ultimo else achados[0]) if achados else ""


def _curto(caminho: str, pasta: Path) -> str:
    caminho = caminho.replace("\\", "/")
    for base in {pasta.as_posix(), pasta.resolve().as_posix()}:
        if caminho.startswith(base):
            return caminho[len(base):].lstrip("/\\")
    return caminho.removeprefix("./")


def _soma(rx: str, texto: str) -> int:
    return sum(int(x) for x in re.findall(rx, texto, re.M))


def _ler_pytest(t: str, pasta: Path) -> tuple[int, int, list[Falha]]:
    total = next((li for li in reversed(t.splitlines()) if re.search(r"\b\d+ (?:passed|failed|errors?|skipped|deselected)\b.* in [\d.]+", li)), "")
    falhas = []
    blocos = re.split(r"^_{2,} (.+?) _{2,}$", t, flags=re.M)
    for nome, bloco in zip(blocos[1::2], blocos[2::2]):
        bloco = re.split(r"^={3,} ", bloco, maxsplit=1, flags=re.M)[0]
        erro = next((li[1:].strip() for li in bloco.splitlines() if re.match(r"E\s+\S", li)), "")
        falhas.append(Falha(re.sub(r"^ERROR (?:collecting|at setup of|at teardown of) ", "", nome),
                            _onde("\n".join(li for li in bloco.splitlines() if not li.startswith("E")), pasta, True) or _onde(bloco, pasta), erro))
    return _soma(r"\b(\d+) passed", total), _soma(r"\b(\d+) (?:failed|errors?)\b", total), falhas


def _ler_unittest(t: str, pasta: Path) -> tuple[int, int, list[Falha]]:
    blocos = re.split(r"^(?:FAIL|ERROR): (.+)$", t, flags=re.M)
    falhas = [Falha(n.split(" ")[0], _onde(re.sub(r'File "(.+?)", line (\d+)', r"\1:\2", b), pasta, True),
                    next((li.strip() for li in reversed(b.split("\n\n")[0].splitlines()) if re.match(r"\w*(?:Error|Exception)\b", li.strip())), ""))
              for n, b in zip(blocos[1::2], blocos[2::2])]
    ruins = _soma(r"\b(?:failures|errors)=(\d+)", t)
    return max(0, _soma(r"^Ran (\d+) tests?", t) - ruins - _soma(r"\bskipped=(\d+)", t)), ruins, falhas


# nome da falha no node --test, Jest, Vitest e Mocha
_NOME_JS = re.compile(r"^\s*(?:not ok \d+ - (?!.*# (?:TODO|SKIP))|✖ (?!failing tests)|● (?!Console)|FAIL\s+(?=\S+ >)|\d+\) )(.+?)(?:\s+\([\d.]+ ?ms\)|:)?$", re.M)
_ERRO_JS = re.compile(r"^\s*(?:error: ['|\"]?|\w*(?:Error|Exception)\b(?: \[\w+\])?: )(?![|>]-?$)(.+?)['\"]?$|^\s*(expect\(.+|Expected.+)$", re.M)


def _ler_js(t: str, pasta: Path) -> tuple[int, int, list[Falha]]:
    passaram = _soma(r"^(?:#|ℹ) pass (\d+)", t) or _soma(r"^\s*Tests:?\s.*?(\d+) passed", t) or _soma(r"^\s*(\d+) passing\b", t)
    ruins = _soma(r"^(?:#|ℹ) fail (\d+)", t) or _soma(r"^\s*Tests:?\s.*?(\d+) failed", t) or _soma(r"^\s*(\d+) failing\b", t)
    marcas, vistos = list(_NOME_JS.finditer(t)), {}
    for i, m in enumerate(marcas):
        bloco = t[m.end():marcas[i + 1].start() if i + 1 < len(marcas) else m.end() + 4000][:4000]
        erro = _ERRO_JS.search(bloco)
        f = Falha(m.group(1).strip(), _onde(bloco, pasta), (erro.group(1) or erro.group(2) or "").strip() if erro else "")
        velha = vistos.get(f.nome)               # o node repete a falha no fim, com o detalhe
        if velha is None or (not velha.onde and f.onde) or (not velha.erro and f.erro):
            vistos[f.nome] = f
    return passaram, ruins, [f for f in vistos.values() if not re.fullmatch(r"\S+\.[cm]?[jt]sx?", f.nome) or len(vistos) == 1]


def _ler_go(t: str, pasta: Path) -> tuple[int, int, list[Falha]]:
    blocos = re.split(r"^\s*--- FAIL: (\S+).*$", t, flags=re.M)
    falhas = [Falha(n, _onde(b, pasta), re.sub(r"^\s*\S+:\d+: ", "", b.strip().split("\n")[0])) for n, b in zip(blocos[1::2], blocos[2::2])]
    return len(re.findall(r"^ok\s", t, re.M)), len(falhas), falhas


def _ler_rust(t: str, pasta: Path) -> tuple[int, int, list[Falha]]:
    falhas = []
    for n in dict.fromkeys(re.findall(r"^test (\S+) \.\.\. FAILED", t, re.M)):
        m = re.search(rf"^---- {re.escape(n)} stdout ----\n(.*?)(?=^---- |^failures:|\Z)", t, re.M | re.S)
        bloco = m.group(1) if m else ""
        linhas = [li for li in bloco.splitlines() if li.strip()]
        falhas.append(Falha(n, _onde(bloco, pasta), linhas[1].strip() if len(linhas) > 1 else ""))
    return _soma(r"^test result: .*?(\d+) passed", t), _soma(r"^test result: .*?(\d+) failed", t), falhas


_LEITOR = {"pytest": _ler_pytest, "unittest": _ler_unittest, "django": _ler_unittest, "js": _ler_js, "go": _ler_go, "rust": _ler_rust}


def ler(tipo: str, r: processo.Saida, pasta: Path, tempo: int) -> Resultado:
    t = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.texto)
    passaram, falharam, falhas = _LEITOR[tipo](t, pasta)
    motivo = ""
    if r.codigo is None:
        motivo = f"não consegui abrir o programa de testes ({r.erro[:120]})"
    elif r.estourou == "tempo":
        motivo = f"passou de {_duracao(tempo)} e eu parei"
    elif r.estourou:
        motivo = "escreveu saída demais e eu parei"
    elif tipo == "pytest" and r.codigo == 5:
        motivo = "o pytest não encontrou nenhum teste"
    elif r.codigo and not falharam and not falhas:
        fim = [li.strip() for li in t.splitlines() if li.strip()][-6:]
        motivo = "não rodou até o fim. Últimas linhas:\n" + "\n".join(f"    {li[:200]}" for li in fim)
    return Resultado(r.ok, passaram, falharam or len(falhas), falhas, motivo)


def _duracao(s: float) -> str:
    return f"{s:.0f} segundos" if s < 60 else "1 minuto" if s < 90 else f"{s / 60:.0f} minutos"


# ── Rodar, um por vez ────────────────────────────────────────────────────────

class Rodada:
    def __init__(self, nome: str, pasta: Path):
        self.nome, self.pasta, self.inicio = nome, pasta, time.time()
        self.pronto = threading.Event()
        self.card = self.fala = ""
        self.parar = False
        self.avisar = False                     # a conversa já seguiu: o fim vira aviso
        self.trava = threading.Lock()
        self.proc: subprocess.Popen | None = None


_atual: Rodada | None = None
_vez = threading.Lock()


def rodando() -> Rodada | None:
    return _atual if _atual and not _atual.pronto.is_set() else None


def comecar(nome: str, pasta: Path) -> Rodada | None:
    """None = já há uma rodada em andamento."""
    global _atual
    with _vez:
        if rodando():
            return None
        _atual = r = Rodada(nome, pasta)
    threading.Thread(target=_trabalho, args=(r,), name="testes-projeto", daemon=True).start()
    return r


def parar() -> Rodada | None:
    r = rodando()
    if r:
        r.parar = True
        if r.proc:
            processo.matar(r.proc)
    return r


def _trabalho(r: Rodada) -> None:
    try:
        r.card, r.fala = _rodar_tudo(r)
    except Exception as e:
        log.warning("[TESTES] %s: %s", r.nome, e)
        r.card = r.fala = f"Não consegui rodar os testes do {r.nome}, senhor: {type(e).__name__}."
    with r.trava:
        r.pronto.set()
        avisar = r.avisar
    if avisar:
        import extras
        extras.avisar(r.fala)


def esperar(r: Rodada, segundos: float) -> bool:
    """True = terminou a tempo; False = segue em segundo plano e avisa no fim."""
    if r.pronto.wait(segundos):
        return True
    with r.trava:
        if r.pronto.is_set():
            return True
        r.avisar = True
    return False


def _rodar_tudo(r: Rodada) -> tuple[str, str]:
    lista = suites(r.pasta)
    if not lista:
        return (f"Não achei testes no {r.nome}, senhor (procurei pytest, unittest, Django, npm test, Go e Rust).",
                f"Não achei testes no {r.nome}, senhor.")
    fim, partes, total_ok, total_ruim, todas, problemas = time.time() + tempo_maximo(), [], 0, 0, [], []
    for s in lista:
        lugar = s.pasta.relative_to(r.pasta).as_posix()
        titulo = s.tipo if lugar == "." else f"{lugar} ({s.tipo})"
        if s.falta:
            problemas.append(f"{titulo}: {s.falta}")
            continue
        if r.parar:
            break
        env = processo.ambiente(CI="1", NO_COLOR="1", FORCE_COLOR="0", COLUMNS="200", PYTHONUNBUFFERED="1",
                                PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        if s.tipo == "js":                      # node do nvm não está no PATH do serviço
            env["PATH"] = str(Path(s.cmd[0]).parent) + os.pathsep + env.get("PATH", "")

        def abriu(p):
            r.proc = p
            if r.parar:                         # pediu para parar bem na hora de abrir
                processo.matar(p)
        resta = max(5, fim - time.time())
        bruto = processo.rodar(s.cmd, s.pasta, env, resta, GUARDAR, fim=True, juntar_erro=True, ao_abrir=abriu)
        r.proc = None
        if r.parar:
            break
        res = ler(s.tipo, bruto, s.pasta, tempo_maximo())
        total_ok, total_ruim = total_ok + res.passaram, total_ruim + res.falharam
        todas += res.falhas
        if res.motivo:
            problemas.append(f"{titulo}: {res.motivo}")
        partes.append(f"- {titulo}: {_conta(res.passaram, res.falharam, s.tipo)}")
        partes += [f"    ✗ {f.nome[:120]}" + (f" ({_prefixo(lugar, f.onde)})" if f.onde else "") + (f"\n      {revisao.sem_chave(f.erro)[:220]}" if f.erro else "")
                   for f in res.falhas[:MAX_FALHAS]]
        if len(res.falhas) > MAX_FALHAS:
            partes.append(f"    e mais {len(res.falhas) - MAX_FALHAS}.")
    if r.parar:
        return (f"Parei os testes do {r.nome}, senhor.",) * 2
    ok = not problemas and not total_ruim
    n = total_ok + total_ruim
    if ok:
        frase = f"Os {n} testes do {r.nome} passaram, senhor." if n > 1 else f"Os testes do {r.nome} passaram, senhor."
    elif total_ruim:
        frase = f"{total_ruim} de {n} testes do {r.nome} falharam, senhor." if total_ruim > 1 else f"1 de {n} testes do {r.nome} falhou, senhor."
    else:
        frase = f"Os testes do {r.nome} não rodaram até o fim, senhor."
    fala = frase
    if total_ruim and todas:
        fala += f" {'O primeiro' if total_ruim > 1 else 'Foi o'}: {todas[0].nome.split('::')[-1].replace('_', ' ')[:80]}."
    elif problemas:
        fala += f" {problemas[0].splitlines()[0].rstrip(':')[:160]}."
    card = "\n".join([frase, *partes, *(f"- {p}" for p in problemas), f"Levou {_duracao(time.time() - r.inicio)}."])
    _guardar(r, ok, card, fala, "todos passaram" if ok and n < 2 else f"{total_ok} passaram" if ok else
             f"{total_ruim} de {n} falharam" if total_ruim else "não rodaram até o fim")
    return card, fala


def _conta(ok: int, ruins: int, tipo: str) -> str:
    if not ok and not ruins:
        return "sem total na saída"
    o_que = "pacotes passaram" if tipo == "go" else "passaram" if ok != 1 else "passou"
    return f"{ok} {o_que}" + (f", {ruins} {'falharam' if ruins > 1 else 'falhou'}" if ruins else "")


def _prefixo(lugar: str, onde: str) -> str:
    return onde if lugar == "." or Path(onde).is_absolute() else f"{lugar}/{onde}"


# ── Última vez ───────────────────────────────────────────────────────────────

def _guardar(r: Rodada, ok: bool, card: str, fala: str, resumo: str) -> None:
    import extras
    commit = ""
    if repositorio.tem_git(r.pasta):
        try:
            commit = repositorio.estado(r.pasta).commit
        except repositorio.ErroGit:
            pass
    with extras.banco("parceira_codigo", _TABELA) as c:
        c.execute("INSERT OR REPLACE INTO testes VALUES (?,?,?,?,?,?,?)", (str(r.pasta), time.time(), ok, card, fala, resumo, commit))


def ultima(pasta: Path | None = None) -> dict | None:
    """A última rodada do projeto (ou de qualquer um)."""
    import extras
    with extras.banco("parceira_codigo", _TABELA) as c:
        li = c.execute("SELECT pasta, quando, ok, card, fala, resumo, commit_id FROM testes " +
                       ("WHERE pasta=?" if pasta else "ORDER BY quando DESC LIMIT 1"), (str(pasta),) if pasta else ()).fetchone()
    return dict(zip(("pasta", "quando", "ok", "card", "fala", "resumo", "commit"), li)) if li else None
