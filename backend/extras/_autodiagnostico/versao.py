"""O codigo que esta rodando e o que esta no disco: sao o mesmo?

O retrato e tirado quando os extras carregam, na subida. So o backend conta: a tela
e lida do disco a cada pagina (quem confere a janela e janelas.py).
"""
from __future__ import annotations

import os
import time
import zlib
from datetime import datetime
from pathlib import Path

from .base import ATENCAO, ERRO, OK, Resultado

RAIZ = Path(__file__).resolve().parents[3]
PARADO_S = 600                   # editado agora ha pouco: o Senhor ainda esta mexendo
_FORA = {"tests", "data", "logs", "models", "__pycache__", "node_modules", "venv", ".venv"}
COPIAS_S = 1800
RECENTE_S = 48 * 3600
MAX_PASTAS = 1500


def arquivos(raiz: Path) -> dict[str, tuple[int, int]]:
    """{caminho relativo: (mtime_ns, tamanho)} dos .py do backend."""
    achados: dict[str, tuple[int, int]] = {}
    base = raiz / "backend"
    for d, subs, nomes in os.walk(base):
        subs[:] = [s for s in subs if s not in _FORA]
        for n in nomes:
            if n.endswith(".py"):
                p = Path(d) / n
                try:
                    s = p.stat()
                except OSError:
                    continue
                achados[p.relative_to(base).as_posix()] = (s.st_mtime_ns, s.st_size)
    return achados


def _soma(raiz: Path, rel: str) -> int:
    try:
        return zlib.crc32((raiz / "backend" / rel).read_bytes())
    except OSError:
        return 0


def commit(raiz: Path) -> str:
    """Hash curto do HEAD, lido direto do .git (sem abrir processo). "" = nao e um repositorio."""
    try:
        git = raiz / ".git"
        if git.is_file():                                    # git worktree
            git = (raiz / git.read_text(encoding="utf-8").split(":", 1)[1].strip()).resolve()
        cabeca = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not cabeca.startswith("ref:"):
            return cabeca[:8]
        ref = cabeca.split(":", 1)[1].strip()
        comum = git / "commondir"
        geral = (git / comum.read_text(encoding="utf-8").strip()).resolve() if comum.is_file() else git
        for p in (git / ref, geral / ref):
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()[:8]
        for li in (geral / "packed-refs").read_text(encoding="utf-8").splitlines():
            if li.endswith(" " + ref):
                return li[:8]
    except (OSError, IndexError, ValueError):
        pass
    return ""


class Retrato:
    def __init__(self, raiz: Path):
        self.raiz, self.em, self.commit = raiz, time.time(), commit(raiz)
        self.arquivos = arquivos(raiz)
        self.somas = {rel: _soma(raiz, rel) for rel in self.arquivos}

    def mudou(self) -> tuple[list[str], float]:
        """(arquivos com conteudo diferente do que foi carregado, quando mudou o ultimo).
        Trocar de ramo e voltar muda a data, mas nao o conteudo: nao conta."""
        agora = arquivos(self.raiz)
        lista = [r for r, s in agora.items() if s != self.arquivos.get(r) and _soma(self.raiz, r) != self.somas.get(r)]
        lista += [r for r in self.arquivos if r not in agora]
        return sorted(lista), max((agora[r][0] / 1e9 for r in lista if r in agora), default=0.0)


INICIO = Retrato(RAIZ)


def reiniciar() -> str:
    if os.getenv("JARVIS_SERVICO"):
        return "systemctl --user restart jarvis"
    return "stop_jarvis.bat e depois start.bat" if os.name == "nt" else "Ctrl+C no terminal dela e ./start.sh"


def estado() -> dict:
    lista, ultimo = INICIO.mudou()
    return {"pasta": str(INICIO.raiz), "desde": INICIO.em, "commit_rodando": INICIO.commit,
            "commit_no_disco": commit(INICIO.raiz), "mudaram": lista, "ultima_mudanca": ultimo or None}


def checar() -> Resultado:
    e = estado()
    n = len(e["mudaram"])
    if not n:
        c = f", versão {e['commit_rodando']}" if e["commit_rodando"] else ""
        return Resultado(OK, f"rodo a versão que está no disco ({e['pasta']}{c}).")
    nomes = ", ".join(e["mudaram"][:3]) + (f" e mais {n - 3}" if n > 3 else "")
    quieto = time.time() - (e["ultima_mudanca"] or 0) >= PARADO_S
    return Resultado(ERRO if quieto else ATENCAO,
                     f"tem versão nova no disco e eu ainda rodo a de {datetime.fromtimestamp(e['desde']):%d/%m %H:%M} ({nomes}).",
                     f"Reinicie: `{reiniciar()}`.")


# ── Duas copias do projeto ───────────────────────────────────────────────────

_copias: dict = {"em": -COPIAS_S, "lista": []}


def _onde_procurar() -> list[Path]:
    casa = Path.home()
    return [RAIZ.parent, casa, *(casa / n for n in ("projetos", "Projetos", "Documentos", "Documents", "Downloads", "dev"))]


def _e_uma_friday(p: Path) -> bool:
    try:
        return ((p / "backend" / "routes" / "jarvis_tts.py").is_file() and (p / "backend" / "main.py").is_file()
                and (p / "frontend" / "app.js").is_file())
    except OSError:
        return False


def _mais_nova(p: Path) -> float:
    return max((m for m, _ in arquivos(p).values()), default=0) / 1e9


def copias() -> list[tuple[Path, float]]:
    """Outras pastas com este projeto, a editada por ultimo na frente."""
    if time.monotonic() - _copias["em"] < COPIAS_S:
        return _copias["lista"]
    vistas: set[Path] = set()
    olhadas = 0
    for onde in dict.fromkeys(_onde_procurar()):
        try:
            with os.scandir(onde) as it:
                for x in it:
                    olhadas += 1
                    if olhadas > MAX_PASTAS:
                        break
                    if not x.name.startswith(".") and x.is_dir(follow_symlinks=False) and _e_uma_friday(Path(x.path)):
                        vistas.add(Path(x.path).resolve())
        except OSError:
            continue
    vistas.discard(RAIZ)
    _copias.update(em=time.monotonic(), lista=sorted(((p, _mais_nova(p)) for p in vistas), key=lambda x: -x[1]))
    return _copias["lista"]


def checar_copias() -> Resultado:
    lista = copias()
    if not lista:
        return Resultado(OK, "só há uma cópia do projeto nos lugares de sempre.")
    outra, quando = lista[0]
    if quando <= _mais_nova(RAIZ):
        return Resultado(OK, f"há {len(lista)} outra(s) cópia(s) do projeto, todas mais velhas que a que roda.")
    recente = time.time() - quando < RECENTE_S
    return Resultado(ERRO if recente else ATENCAO,
                     f"a cópia editada por último é {outra}, mas eu rodo a de {RAIZ}.",
                     f"Edite em {RAIZ}, ou me inicie pela outra pasta.")
