"""Git só leitura: estado, commits e diff de um projeto."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from extras._parceira_codigo import processo

TEMPO_GIT = 10
MAX_DIFF = 1_500_000
_LEITURA = {"status", "log", "diff", "show", "rev-list", "cat-file", "remote", "config"}
_SO_ASSIM = {"remote": ("remote",), "config": ("config", "--get-all")}      # estes dois também sabem escrever
# Nada do que o repositório configurar roda aqui: hook, pager, fsmonitor, diff externo, assinatura.
_SEGURO = ["--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
           "-c", "core.quotepath=false", "-c", "log.showSignature=false", "-c", "color.ui=false"]
_DIFF = ["--no-ext-diff", "--no-textconv", "--no-color", "-M", "-U3", "--src-prefix=a/", "--dst-prefix=b/", "--submodule=short"]


class ErroGit(RuntimeError):
    """O motivo, em português, para o Senhor."""


def git(pasta: Path, *args: str, limite: int = MAX_DIFF, cortar: bool = False) -> str:
    forma = _SO_ASSIM.get(args[0])
    if args[0] not in _LEITURA or forma and (args[:len(forma)] != forma or len(args) > (1 if args[0] == "remote" else 3)):
        raise ErroGit("eu só leio o git, não altero")
    exe = shutil.which("git")
    if not exe:
        raise ErroGit("o git não está instalado neste PC")
    env = processo.ambiente(GIT_OPTIONAL_LOCKS="0", GIT_PAGER="cat", GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="", LC_ALL="C",
                            GIT_CEILING_DIRECTORIES=str(pasta.parent), GIT_NO_LAZY_FETCH="1")
    r = processo.rodar([exe, *_SEGURO, *args], pasta, env, TEMPO_GIT, limite)
    if r.estourou == "saida" and cortar:
        return r.texto
    if r.estourou:
        raise ErroGit("o git demorou demais" if r.estourou == "tempo" else "a resposta do git é grande demais")
    if not r.ok:
        if "dubious ownership" in r.erro:
            raise ErroGit("a pasta é de outro usuário do sistema e o git se recusa a ler")
        raise ErroGit(f"o git respondeu com erro: {(r.erro.splitlines() or ['sem detalhe'])[0][:160]}")
    return r.texto


def tem_git(pasta: Path) -> bool:
    return (pasta / ".git").exists()


# ── Estado ───────────────────────────────────────────────────────────────────

@dataclass
class Estado:
    branch: str = ""
    commit: str = ""
    remoto: bool = False                        # tem para onde enviar
    enviar: int = 0
    baixar: int = 0
    staged: list[str] = field(default_factory=list)
    mudados: list[str] = field(default_factory=list)
    novos: list[str] = field(default_factory=list)
    conflitos: list[str] = field(default_factory=list)
    ultimo: str = ""
    ultimo_quando: float = 0.0

    @property
    def abertos(self) -> list[str]:
        return list(dict.fromkeys(self.conflitos + self.staged + self.mudados + self.novos))


def estado(pasta: Path) -> Estado:
    e, segue = Estado(), False
    itens = iter(git(pasta, "status", "--porcelain=v2", "--branch", "--untracked-files=all", "-z").split("\0"))
    for li in itens:
        if li.startswith("# branch.head "):
            e.branch = li[14:]
        elif li.startswith("# branch.oid "):
            e.commit = "" if "(initial)" in li else li[13:]
        elif li.startswith("# branch.ab "):
            segue = True
            e.enviar, e.baixar = (abs(int(x)) for x in li[12:].split())
        elif li[:2] in ("1 ", "2 "):
            caminho = li.split(" ", 8 if li[0] == "1" else 9)[-1]
            if li[2] != ".":
                e.staged.append(caminho)
            if li[3] != ".":
                e.mudados.append(caminho)
            if li[0] == "2":
                next(itens, None)               # o nome antigo vem no item seguinte
        elif li.startswith("u "):
            e.conflitos.append(li.split(" ", 10)[-1])
        elif li.startswith("? "):
            e.novos.append(li[2:])
    e.remoto = bool(git(pasta, "remote").strip())
    if e.commit:
        if e.remoto and not segue:              # branch que nunca foi enviada
            e.enviar = int(git(pasta, "rev-list", "--count", "HEAD", "--not", "--remotes").strip() or 0)
        quando, _, e.ultimo = git(pasta, "log", "-1", "--format=%ct%x09%s").strip().partition("\t")
        e.ultimo_quando = float(quando or 0)
    return e


# ── Commits ──────────────────────────────────────────────────────────────────

@dataclass
class Commit:
    id: str
    quando: float
    email: str
    autor: str
    titulo: str
    mais: int = 0
    menos: int = 0
    arquivos: list[str] = field(default_factory=list)


def commits(pasta: Path, desde: datetime, ate: datetime | None = None, maximo: int = 200) -> list[Commit]:
    """De todas as branches locais, sem merges, do mais novo para o mais antigo."""
    limites = [f"--since={int(desde.timestamp())}"] + ([f"--until={int(ate.timestamp())}"] if ate else [])
    try:
        texto = git(pasta, "log", "--branches", "HEAD", "--no-merges", f"-n{maximo}", *limites, "--numstat", "--no-renames",
                    "--no-ext-diff", "--no-textconv", "--format=%x1e%h%x1f%ct%x1f%ae%x1f%an%x1f%s", cortar=True)
    except ErroGit:
        if estado(pasta).commit:
            raise
        return []                               # repositório sem nenhum commit ainda
    saida = []
    for bloco in texto.split("\x1e")[1:]:
        cab, *linhas = bloco.split("\n")
        campos = cab.split("\x1f", 4)
        if len(campos) < 5:
            continue
        c = Commit(campos[0], float(campos[1]), campos[2], campos[3], campos[4])
        for li in linhas:
            if m := re.match(r"(\d+|-)\t(\d+|-)\t(.+)", li):
                c.mais += int(m.group(1)) if m.group(1) != "-" else 0
                c.menos += int(m.group(2)) if m.group(2) != "-" else 0
                c.arquivos.append(m.group(3))
        saida.append(c)
    return saida


def eu(pasta: Path) -> set[str]:
    """E-mail e nome com que o Senhor assina os commits deste projeto."""
    quem = set()
    for chave in ("user.email", "user.name"):
        try:
            quem |= {x.strip().lower() for x in git(pasta, "config", "--get-all", chave).splitlines() if x.strip()}
        except ErroGit:                         # não configurado
            continue
    return quem


def titulos(pasta: Path, n: int = 8) -> list[str]:
    return git(pasta, "log", f"-n{n}", "--no-merges", "--format=%s").splitlines()


# ── Diff ─────────────────────────────────────────────────────────────────────

@dataclass
class Arquivo:
    nome: str
    linhas: list[tuple[int, str, str]] = field(default_factory=list)      # (linha nova, "+" ou " ", texto)
    tiradas: int = 0
    novo: bool = False
    apagado: bool = False
    binario: bool = False
    tamanho: int = 0

    @property
    def postas(self) -> list[tuple[int, str]]:
        return [(n, t) for n, s, t in self.linhas if s == "+"]


def ler_diff(texto: str) -> list[Arquivo]:
    arqs: list[Arquivo] = []
    a, linha, faltam_novas, faltam_velhas = None, 0, 0, 0
    for li in texto.split("\n"):
        if a and (faltam_novas > 0 or faltam_velhas > 0):          # dentro do trecho: "+++ x" aqui é conteúdo
            s, t = li[:1], li[1:].rstrip("\r")
            if s in ("+", " ", ""):
                a.linhas.append((linha, s or " ", t))
                linha += 1
                faltam_novas -= 1
                faltam_velhas -= s != "+"
            elif s == "-":
                a.tiradas += 1
                faltam_velhas -= 1
            continue
        if li.startswith("diff --git "):
            nome = li.rsplit(" b/", 1)[-1].strip('"')
            a = Arquivo(nome)
            arqs.append(a)
        elif a is None:
            continue
        elif m := re.match(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", li):
            linha = int(m.group(2))
            faltam_velhas, faltam_novas = (int(x) if x is not None else 1 for x in (m.group(1), m.group(3)))
        elif li.startswith("+++ b/"):
            a.nome = li[6:].rstrip("\t")
        elif li.startswith("rename to "):
            a.nome = li[10:]
        elif li.startswith("new file"):
            a.novo = True
        elif li.startswith("deleted file"):
            a.apagado = True
        elif li.startswith("Binary files"):
            a.binario = True
    return arqs


def _do_disco(pasta: Path, nome: str) -> Arquivo | None:
    """Arquivo que o git ainda não conhece: tudo nele é novo."""
    p = pasta / nome
    if p.is_symlink() or not p.is_file():
        return None
    a = Arquivo(nome, novo=True, tamanho=p.stat().st_size)
    if a.tamanho > 400_000:
        a.binario = True
        return a
    dados = p.read_bytes()
    a.binario = b"\0" in dados[:8000]
    if not a.binario:
        a.linhas = [(i, "+", t) for i, t in enumerate(dados.decode("utf-8", "replace").splitlines(), 1)]
    return a


def mudancas(pasta: Path, qual: str) -> tuple[list[Arquivo], bool]:
    """qual = "commit" (o último), "staged" ou "aberto" (tudo que ainda não foi commitado). -> (arquivos, veio cortado?)"""
    e = estado(pasta)
    if qual == "commit":
        if not e.commit:
            return [], False
        texto = git(pasta, "show", "-m", "--first-parent", "--format=", *_DIFF, "HEAD", cortar=True)
    elif qual == "staged" or not e.commit:
        texto = git(pasta, "diff", "--cached", *_DIFF, cortar=True)
    else:
        texto = git(pasta, "diff", *_DIFF, "HEAD", cortar=True)
    arqs = ler_diff(texto)
    if qual == "aberto":
        arqs += [a for a in (_do_disco(pasta, n) for n in e.novos[:60]) if a]
    for a in arqs[:80]:                          # um git por arquivo: commit gigante não vale a espera
        if not a.apagado and not a.tamanho:
            a.tamanho = _tamanho(pasta, a.nome, qual)
    return arqs, len(texto.encode("utf-8", "replace")) >= MAX_DIFF or qual == "aberto" and len(e.novos) > 60


def _tamanho(pasta: Path, nome: str, qual: str) -> int:
    try:
        if qual == "aberto":
            return (pasta / nome).stat().st_size
        return int(git(pasta, "cat-file", "-s", f"{'HEAD' if qual == 'commit' else ''}:{nome}").strip())
    except (OSError, ValueError, ErroGit):      # submódulo não tem tamanho
        return 0
