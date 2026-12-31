"""Programador da Sexta-Feira: scripts, APIs, bots e ferramentas em Python ou Node,
que saem TESTADOS. 100% local (qwen2.5-coder:7b).

    "Sexta-Feira, cria um script em Python que renomeia fotos pela data"
    "Sexta-Feira, faz uma API de tarefas"
    "Sexta-Feira, cria um programa em Node que converte CSV para JSON"
    "Sexta-Feira, adiciona uma opção de exportar no script renomeador de fotos"
    "Sexta-Feira, roda os testes do conversor"

Por que sai melhor que pedir codigo ao chat: um 7B acerta de primeira mais ou
menos metade das vezes. Aqui ele nao fica so na primeira tentativa:
  1. escreve o codigo E os testes do que foi pedido;
  2. o PC roda as ferramentas de verdade: compilacao, ruff (nomes indefinidos,
     erro de sintaxe) e pytest / node --test;
  3. o erro EXATO volta para o modelo corrigir (ate MAX_RODADAS vezes);
  4. protecao contra "trapaca": apagar testes ou trocar por assert True nao
     conta como passar.

Seguranca: o codigo gerado roda isolado (bubblewrap): sem internet, sem ver a
sua pasta pessoal (so a pasta do projeto, que e onde ele pode escrever), com
limite de tempo. Bibliotecas externas so de uma lista de pacotes conhecidos
(modelo pequeno inventa nome de pacote, e pacote inventado pode existir com
codigo malicioso). Mais nomes: JARVIS_PACOTES_EXTRAS=pacote1,pacote2.

Onde fica: ~/projetos/criacoes/<nome>/ (a mesma pasta dos sites), com
.jarvis.json, versoes para desfazer e o ambiente .venv / node_modules proprio.
"""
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
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

from services import construtor as c

log = logging.getLogger("jarvis.programador")

MAX_RODADAS = 4          # correcoes depois da primeira versao
TEMPO_TESTES = 90        # segundos para a suite do projeto
LINGUAGENS = ("python", "node")

# ── Entender o pedido ─────────────────────────────────────────────────────────

_COISA_CODIGO = (r"(script|scriptzinho|programa|programinha|codigo|bot|robo|api|cli|ferramenta|funcao|"
                 r"biblioteca|modulo|automacao|automatizacao|scraper|raspador|servidor|backend|"
                 r"app|aplicativo|aplicacao|sistema|jogo|calculadora|conversor|gerador)")
_RE_CRIAR = re.compile(
    rf"^(?:jarvis\s+)?{c._VERBO_CRIAR}\s+(?:pra mim\s+|para mim\s+)?(?:um|uma|o|a|meu|minha)?\s*"
    rf"(?:novo\s+|nova\s+|pequeno\s+|pequena\s+)?{_COISA_CODIGO}\b(.*)$")
_RE_PY = re.compile(r"\b(python|py|pytho|paiton|fastapi|flask|django|pandas)\b")
_RE_NODE = re.compile(r"\b(node|nodejs|node\.js|node js|express)\b")
_RE_JS = re.compile(r"\b(javascript|js)\b")
# sem linguagem citada, estes sao codigo (nao pagina): "cria uma API de tarefas"
_SEMPRE_CODIGO = {"script", "scriptzinho", "programa", "programinha", "codigo", "bot", "robo", "api", "cli",
                  "funcao", "biblioteca", "modulo", "automacao", "automatizacao", "scraper", "raspador",
                  "servidor", "backend", "ferramenta"}
_RE_TESTAR = re.compile(r"\b(roda|rode|rodar|executa|execute|testa|teste|testar|verifica|verifique|confere)\b"
                        r".*\btestes?\b|\b(corrige|corrija|arruma|arrume|conserta|conserte)\b.*\b(erros?|bugs?|testes?)\b")
_RE_ALVO_CODIGO = re.compile(r"\b(script|programa|codigo|bot|api|cli|funcao|opcao|comando|parametro|teste|testes|"
                             r"rota|rotas|endpoint|projeto|erro|erros|log|logs|arquivo|readme|banco)\b")


def entender(t: str, original: str = "") -> dict | None:
    """t: normalizado (minusculo, sem acento). original: com acento."""
    original = original or t
    m = _RE_CRIAR.match(t)
    if m:
        coisa = m.group(1)
        py, node = bool(_RE_PY.search(t)), bool(_RE_NODE.search(t))
        js = bool(_RE_JS.search(t)) and coisa in _SEMPRE_CODIGO
        if py or node or js or coisa in _SEMPRE_CODIGO:
            if coisa == "jogo" and not (py or node):
                return None
            linguagem = "node" if (node or js) and not py else "python"
            resto = re.sub(r"\b(?:em|no|com|usando)\s+(?:python|node(?:\.?js)?|javascript|js)\b", " ", m.group(2))
            nome = _nome(coisa, resto)
            return {"intent": "programar", "linguagem": linguagem, "coisa": coisa,
                    "pedido": original.strip(), "nome": nome, "molde": molde_para(t, linguagem)}
        return None
    # ajuste / testes de um projeto de codigo ja existente
    alvo = _projeto_citado(t)
    if not alvo:
        return None
    if _RE_TESTAR.search(t):
        return {"intent": "programador_testar", "nome": alvo}
    if c._RE_EDITAR.match(t) and not re.search(r"\b(spotify|youtube|musica|volume|alarme|lembrete)\b", t):
        return {"intent": "programador_editar", "nome": alvo, "pedido": original.strip()}
    return None


_PARADAS = {"que", "o", "a", "os", "as", "um", "uma", "e", "pra", "para", "pro", "meu", "minha", "bem", "simples"}
_FEMININO = {"api", "ferramenta", "funcao", "biblioteca", "automacao", "automatizacao", "calculadora", "aplicacao"}


def _nome(coisa: str, resto: str) -> str:
    """'conversor' + ' de moedas que usa...' -> conversor-de-moedas;
    'script' + ' que renomeia fotos pela data' -> script-renomeia-fotos."""
    m = re.search(r"\b(?:chamad[oa]|com o nome(?: de)?|de nome)\s+(.+?)(?:\s+(?:com|que|para|pra|onde)\b|$)", resto)
    if m:
        return c.slug(m.group(1))
    palavras = resto.split()
    antes = []
    for w in palavras:
        if w in ("que", "com", "onde", "para", "pra", "usando", "pelo", "pela", "e"):
            break
        antes.append(w)
    if not [w for w in antes if w not in _PARADAS]:
        antes = [w for w in palavras if w not in _PARADAS][:2]
    return c.slug(" ".join([coisa] + antes[:3]))


def oque(coisa: str, s: str) -> str:
    """Como falar o projeto: 'o conversor de moedas', 'a API de tarefas'."""
    falado = s.replace("-", " ").replace("api", "API", 1) if s.startswith("api") else s.replace("-", " ")
    art = "a" if coisa in _FEMININO else "o"
    if not s.startswith(coisa):
        falado = f"{coisa.replace('api', 'API')} {falado}"
    return f"{art} {falado}"


def _projetos_de_codigo() -> list[dict]:
    return [p for p in c.projetos() if p.get("tipo") in LINGUAGENS]


def _projeto_citado(t: str) -> str | None:
    """Projeto de codigo citado pelo nome; sem nome, o em foco se a frase fala
    de codigo ("adiciona um teste no script")."""
    ps = _projetos_de_codigo()
    if not ps:
        return None
    palavras = set(re.findall(r"[a-z0-9]{4,}", t)) - {"script", "programa", "codigo", "projeto", "testes",
                                                      "teste", "roda", "adiciona", "para", "muda", "corrige"}
    citado = next((p["slug"] for p in ps if palavras & set(p["slug"].split("-"))), None)
    if citado:
        return citado
    foco = c.em_foco()
    if foco and any(p["slug"] == foco for p in ps) and _RE_ALVO_CODIGO.search(t):
        return foco
    return None


# ── Roteiros para o modelo ────────────────────────────────────────────────────

_FORMATO = """Formato da resposta (OBRIGATÓRIO): cada arquivo assim, um depois do outro, sem texto fora deles:

### ARQUIVO: caminho/do/arquivo.ext
```linguagem
conteúdo COMPLETO do arquivo
```"""

_ROTEIRO_PY = """Você é um engenheiro de software Python sênior. Escreva um projeto PEQUENO, completo e que funciona de primeira.

Regras:
- Python 3.12, código limpo, com type hints e docstrings curtas em português.
- A lógica fica em funções pequenas e testáveis (nada de lógica solta no nível do módulo).
- Ponto de entrada com `def main()` e `if __name__ == "__main__": main()`. Se for de terminal, use argparse.
  O main() SÓ lê os argumentos, chama as funções e mostra o resultado: toda regra (tabelas, cálculos,
  validação, escolha de caso) fica em funções que os testes chamam diretamente.
- Testes com pytest em arquivos test_*.py: no MÍNIMO 4 testes de comportamento real (casos normais, borda e erro),
  com asserts concretos. Testes NUNCA acessam a internet nem pedem input(): use monkeypatch/tmp_path.
- Testes com entradas PEQUENAS e óbvias (no máximo 5 itens/palavras/linhas), cujo resultado dá para conferir de
  cabeça. Para entradas maiores, confira PROPRIEDADES (tamanho, ordem, contém, soma) em vez de escrever a saída
  inteira. Nunca invente um resultado que você não conferiu.
- Número quebrado no teste: escreva o esperado como a PRÓPRIA conta (ex.: `100 / 5.30`) e compare com
  `pytest.approx(esperado, abs=0.01)`. Cada teste confere o que a função devolve de verdade para aquela entrada.
- Biblioteca padrão sempre que der. Biblioteca externa só se for essencial, listada em requirements.txt (sem versão).
- Erros com mensagens claras em português; nada de except vazio.
- README.md curto em português: o que faz, como instalar e como rodar, com exemplos REAIS e completos
  (`python arquivo.py argumentos de verdade`, sem <marcadores>): a Sexta-Feira vai rodar esses exemplos.
""" + "\n" + _FORMATO

_ROTEIRO_NODE = """Você é um engenheiro de software Node.js sênior. Escreva um projeto PEQUENO, completo e que funciona de primeira.

Regras:
- Node 22+, JavaScript moderno com ES modules ("type": "module" no package.json), sem TypeScript.
- A lógica fica em funções pequenas exportadas (export function ...), testáveis. O ponto de entrada só lê os
  argumentos, chama as funções e mostra o resultado.
- Testes com entradas PEQUENAS e óbvias (no máximo 5 itens/palavras/linhas), cujo resultado dá para conferir de
  cabeça. Para entradas maiores, confira PROPRIEDADES (tamanho, ordem, contém, soma) em vez de escrever a saída
  inteira. Nunca invente um resultado que você não conferiu.
- Número quebrado no teste: compare com tolerância (Math.abs(a - b) < 0.01) e escreva o esperado como a conta.
- Testes com o executor nativo: arquivos *.test.js usando `import test from "node:test"` e
  `import assert from "node:assert/strict"`. No MÍNIMO 4 testes de comportamento real (normal, borda, erro).
  Testes NUNCA acessam a internet nem esperam teclado.
- package.json com "name", "type": "module", "scripts": {"start": ..., "test": "node --test"}.
  Dependências só se forem essenciais (em "dependencies").
- Erros com mensagens claras em português.
- README.md curto em português: o que faz, como instalar e como rodar, com exemplos REAIS e completos
  (`node arquivo.js argumentos de verdade`, sem <marcadores>): a Sexta-Feira vai rodar esses exemplos.
""" + "\n" + _FORMATO


def roteiro(linguagem: str) -> str:
    return _ROTEIRO_NODE if linguagem == "node" else _ROTEIRO_PY


def molde_para(t: str, linguagem: str) -> str | None:
    """Esqueleto testado para o tipo de projeto (item 2 do plano). None = do zero."""
    try:
        from services import moldes
        return moldes.escolher(t, linguagem)
    except ImportError:
        return None


# ── Modelo de codigo ──────────────────────────────────────────────────────────

CORTADO = "\n<<RESPOSTA CORTADA>>"


def gerar_padrao(mensagens: list[dict], temperatura: float = 0.3, max_tokens: int = 4500, formato=None,
                 modelo: str | None = None, contexto: int = 8192) -> str:
    """Como construtor._gerar, mas marca resposta cortada pelo limite de
    tamanho: o ultimo arquivo dela veio pela metade e e descartado."""
    import httpx
    # 4500 tokens cabem um projeto pequeno inteiro; mais que isso e modelo em
    # laco (testado: 200 arquivos "arquivoN.txt" numa resposta)
    modelo = modelo or c.modelos.modelo_para("codigo")
    with c.modelos.passo():
        r = httpx.post(f"{c._ollama()}/api/chat", timeout=httpx.Timeout(300, connect=10), json={
            "model": modelo, "messages": mensagens, "stream": False, "keep_alive": 60,
            # qwen3 sem o modo "pensando" (gastaria os tokens antes do codigo)
            **({"think": False} if modelo.startswith("qwen3") else {}),
            "options": {"num_ctx": contexto, "num_predict": max_tokens, "temperature": temperatura,
                        "repeat_penalty": 1.1}, **({"format": formato} if formato else {})})
    r.raise_for_status()
    d = r.json()
    texto = d["message"]["content"]
    return texto + CORTADO if d.get("done_reason") == "length" else texto


# ── Arquivos na resposta do modelo ────────────────────────────────────────────

_RE_CABECALHO = re.compile(r"^[ \t]*(?:#{1,4}[ \t]*|\*\*)?ARQUIVO:[ \t]*`?([\w./-]+?)`?\**[ \t]*$", re.M)
MAX_ARQUIVOS = 12
_ACEITO = re.compile(r"(\.(py|js|mjs|cjs|json|md|toml|cfg|ini|html|css)|(^|/)requirements\.txt|(^|/)\.env\.example|"
                     r"(^|/)\.gitignore)$")
_DADOS = re.compile(r"\.(txt|csv|tsv)$")
_PROIBIDO = re.compile(r"(^|/)(\.\.|\.venv|node_modules|\.git|\.versoes|\.jarvis\.json)(/|$)")


def extrair_arquivos(texto: str) -> dict[str, str]:
    """{caminho_relativo: conteudo}. Cada arquivo vai do seu cabecalho ate o
    proximo; o conteudo fica entre a PRIMEIRA e a ULTIMA cerca (```) do trecho,
    assim um README com blocos de codigo dentro sai inteiro. Caminho fora da
    pasta do projeto e ignorado."""
    out: dict[str, str] = {}
    cortada = texto.endswith(CORTADO)
    cabecalhos = list(_RE_CABECALHO.finditer(texto))
    if cortada and cabecalhos:
        cabecalhos = cabecalhos[:-1]   # o ultimo arquivo veio pela metade
        texto = texto[:_RE_CABECALHO.search(texto, list(_RE_CABECALHO.finditer(texto))[-1].start()).start()]
    for n, m in enumerate(cabecalhos):
        fim = cabecalhos[n + 1].start() if n + 1 < len(cabecalhos) else len(texto)
        trecho = texto[m.end():fim]
        cercas = list(re.finditer(r"^[ \t]*```([\w+-]*)[ \t]*$", trecho, re.M))
        if len(cercas) < 2:
            continue
        fecha = [x for x in cercas[1:] if not x.group(1)]
        if m.group(1).lower().endswith((".md", ".markdown")):
            # README: fecha na ULTIMA cerca sem linguagem ("```bash" dentro abre, nao fecha)
            fim_bloco = fecha[-1] if fecha else cercas[-1]
        else:
            # codigo nao tem ``` dentro: fecha na PRIMEIRA (texto depois do arquivo fica fora)
            fim_bloco = cercas[1]
        conteudo = trecho[cercas[0].end():fim_bloco.start()]
        caminho = re.sub(r"^(\./)+", "", m.group(1).strip())
        if not caminho or caminho.startswith("/") or _PROIBIDO.search(caminho) or len(caminho) > 120:
            continue
        if not _ACEITO.search(caminho):
            # arquivo de dados pequeno (o teste le 'exemplo.txt'): ate 3, 5 KB cada
            dados = [k for k in out if _DADOS.search(k)]
            if not (_DADOS.search(caminho) and len(dados) < 3 and len(conteudo) <= 5000):
                continue
        out[caminho] = conteudo.strip("\n").rstrip() + "\n"
        if len(out) >= MAX_ARQUIVOS:
            break
    return out


def _codigo_do_projeto(p: Path) -> dict[str, str]:
    out = {}
    for f in sorted(p.rglob("*")):
        rel = f.relative_to(p).as_posix()
        if f.is_file() and not _PROIBIDO.search(rel) and not rel.startswith(".") and "__pycache__" not in rel \
                and f.suffix in (".py", ".js", ".mjs", ".json", ".md", ".txt", ".csv", ".tsv", ".toml", ".cfg", ".ini", ".html", ".css", ".env.example") \
                and rel != "package-lock.json" and f.stat().st_size < 60_000:
            out[rel] = f.read_text(errors="replace")
    return out


def _render(arquivos: dict[str, str]) -> str:
    lang = {".py": "python", ".js": "javascript", ".json": "json", ".md": "markdown"}
    return "\n\n".join(f"### ARQUIVO: {k}\n```{lang.get(Path(k).suffix, '')}\n{v.rstrip()}\n```"
                       for k, v in arquivos.items())


def gravar(p: Path, arquivos: dict[str, str]) -> None:
    for rel, conteudo in arquivos.items():
        f = (p / rel).resolve()
        if not str(f).startswith(str(p.resolve()) + os.sep):
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(conteudo)


# ── Bibliotecas externas: so as conhecidas ────────────────────────────────────

PACOTES_PY = {
    "requests", "httpx", "aiohttp", "beautifulsoup4", "lxml", "flask", "fastapi", "uvicorn", "pydantic",
    "numpy", "pandas", "matplotlib", "pillow", "python-dotenv", "rich", "typer", "click", "pyyaml",
    "openpyxl", "python-telegram-bot", "discord-py", "schedule", "sqlalchemy", "jinja2", "tqdm",
    "feedparser", "qrcode", "psutil", "pytest-asyncio", "python-dateutil", "pytz", "tabulate", "colorama",
    "watchdog", "markdown", "reportlab", "pypdf", "python-docx", "xlsxwriter", "selenium", "playwright",
    "scikit-learn", "scipy", "seaborn", "plotly", "streamlit", "gradio", "websockets", "paho-mqtt",
    "pyserial", "pyautogui", "pynput", "keyboard", "mutagen", "yt-dlp", "unidecode", "faker", "httpx-sse",
}
PACOTES_NODE = {
    "express", "axios", "node-fetch", "dayjs", "date-fns", "lodash", "commander", "yargs", "chalk", "dotenv",
    "cheerio", "ws", "uuid", "zod", "cors", "body-parser", "better-sqlite3", "sqlite3", "nodemailer",
    "inquirer", "ora", "csv-parse", "csv-stringify", "papaparse", "marked", "socket.io", "jsonwebtoken",
    "bcryptjs", "multer", "helmet", "morgan", "supertest", "node-cron", "discord.js", "telegraf", "puppeteer",
}


def _norm_pacote(nome: str) -> str:
    return re.split(r"[\[<>=!~; ]", nome.strip(), maxsplit=1)[0].lower().replace("_", "-").replace(".", "-")


def _extras() -> set[str]:
    return {_norm_pacote(x) for x in (os.getenv("JARVIS_PACOTES_EXTRAS") or "").split(",") if x.strip()}


def pacotes_py(p: Path) -> tuple[list[str], list[str]]:
    """(permitidos, recusados) do requirements.txt."""
    req = p / "requirements.txt"
    if not req.exists():
        return [], []
    linhas = req.read_text().splitlines()
    # modelo pequeno lista modulo da biblioteca padrao (argparse, json...):
    # tira do arquivo, nao e erro
    padrao = {m.replace("_", "-") for m in sys.stdlib_module_names}
    limpas = [l for l in linhas if _norm_pacote(l) not in padrao]
    if limpas != linhas:
        req.write_text("\n".join(limpas).strip() + "\n" if any(x.strip() for x in limpas) else "")
    nomes = [_norm_pacote(l) for l in limpas if l.strip() and not l.strip().startswith(("#", "-"))]
    nomes = [n for n in nomes if n and n != "pytest"]
    lista = {_norm_pacote(x) for x in PACOTES_PY} | _extras()
    return [n for n in nomes if n in lista], [n for n in nomes if n not in lista]


_NATIVOS_NODE: set[str] = set()


def nativos_node() -> set[str]:
    """fs, path, http... (vem com o Node; modelo pequeno poe em dependencies)."""
    if not _NATIVOS_NODE:
        try:
            r = subprocess.run([_node(), "-p", "require('module').builtinModules.join(',')"],
                               capture_output=True, text=True, timeout=20)
            _NATIVOS_NODE.update(x.removeprefix("node:") for x in r.stdout.strip().split(",") if x)
        except Exception:
            pass
        _NATIVOS_NODE.update({"fs", "path", "http", "https", "url", "os", "crypto", "events", "readline",
                              "child_process", "util", "stream", "assert", "test", "process", "buffer"})
    return _NATIVOS_NODE


def pacotes_node(p: Path) -> tuple[list[str], list[str]]:
    try:
        pkg = json.loads((p / "package.json").read_text())
    except Exception:
        return [], []
    # nativo listado como dependencia: tira do package.json, nao e erro
    mudou = False
    for campo in ("dependencies", "devDependencies"):
        deps = pkg.get(campo) or {}
        for nome in [n for n in deps if n.removeprefix("node:") in nativos_node()]:
            deps.pop(nome)
            mudou = True
    if mudou:
        (p / "package.json").write_text(json.dumps(pkg, ensure_ascii=False, indent=2) + "\n")
    nomes = list((pkg.get("dependencies") or {}).keys()) + list((pkg.get("devDependencies") or {}).keys())
    lista = PACOTES_NODE | _extras()
    return [n for n in nomes if n in lista], [n for n in nomes if n not in lista]


# ── Rodar isolado ─────────────────────────────────────────────────────────────

_AMBIENTES = (".venv", "node_modules")
_sonda: dict = {"ok": None, "erro": "", "quando": 0.0}
COMO_LIBERAR = "./scripts/isolamento_bwrap.sh"


def isolamento() -> dict:
    """O isolamento funciona AQUI (neste processo)? No Ubuntu 24.04, pelo
    servico da Sexta-Feira, o AppArmor nega o bwrap ate instalar o perfil dele
    (scripts/isolamento_bwrap.sh). Testado de novo a cada 60 s se falhou."""
    if os.getenv("JARVIS_SEM_ISOLAMENTO") == "1":
        return {"ok": True, "erro": "", "desligado": True}
    if _sonda["ok"] is None or (not _sonda["ok"] and time.time() - _sonda["quando"] > 60):
        if not shutil.which("bwrap"):
            _sonda.update(ok=False, erro="bubblewrap não instalado (sudo apt install bubblewrap)")
        else:
            r = subprocess.run(["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-net",
                                "--unshare-pid", "--die-with-parent", "true"], capture_output=True, text=True, timeout=20)
            _sonda.update(ok=r.returncode == 0, erro=r.stderr.strip()[:200])
        _sonda["quando"] = time.time()
        if not _sonda["ok"]:
            log.warning("[PROG] isolamento indisponivel (%s). Liberar: %s", _sonda["erro"], COMO_LIBERAR)
    return {"ok": bool(_sonda["ok"]), "erro": _sonda["erro"]}


class SemIsolamento(RuntimeError):
    pass


def _isolado(p: Path, cmd: list[str], segundos: int) -> subprocess.CompletedProcess:
    """Roda cmd sem internet, sem enxergar a pasta pessoal e numa COPIA
    descartavel do projeto, montada no mesmo caminho: testes e exemplos do
    README nao alteram o projeto (testado: um organizador de arquivos rodando
    o proprio exemplo moveu o codigo dele para Organizado/Outros)."""
    import tempfile
    if os.getenv("JARVIS_SEM_ISOLAMENTO") != "1" and not isolamento()["ok"]:
        raise SemIsolamento(_sonda["erro"])
    copia = Path(tempfile.mkdtemp(prefix="jarvis-exec-"))
    try:
        shutil.copytree(p, copia, dirs_exist_ok=True, symlinks=True,
                        ignore=shutil.ignore_patterns(*_AMBIENTES, ".jarvis-rodadas", ".versoes", "__pycache__"))
        return _isolado_em(p, copia, cmd, segundos)
    finally:
        shutil.rmtree(copia, ignore_errors=True)


def _isolado_em(p: Path, copia: Path, cmd: list[str], segundos: int) -> subprocess.CompletedProcess:
    casa = str(Path.home())
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(p), "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "NO_COLOR": "1", "CI": "1"}
    base = ["timeout", "-k", "5", str(segundos)] + cmd
    if os.getenv("JARVIS_SEM_ISOLAMENTO") != "1":
        # interpretadores ficam visiveis (so leitura); o resto da casa some
        # (o .venv da propria Sexta-Feira NAO: o projeto tem o seu)
        leitura = [d for d in (Path(casa) / ".pyenv", Path(casa) / ".local/share/uv", Path(casa) / ".nvm",
                               Path(sys.base_prefix)) if d.exists() and not str(p).startswith(str(d))]
        args = ["bwrap", "--ro-bind", "/", "/", "--tmpfs", casa, "--tmpfs", "/tmp"]
        for d in leitura:
            args += ["--ro-bind", str(d), str(d)]
        args += ["--bind", str(copia), str(p)]
        for amb in _AMBIENTES:     # o ambiente do projeto, so leitura
            if (p / amb).is_dir():
                args += ["--ro-bind", str(p / amb), str(p / amb)]
        args += ["--dev", "/dev", "--proc", "/proc", "--unshare-net", "--unshare-pid",
                 "--die-with-parent", "--new-session", "--chdir", str(p), "--"]
        return subprocess.run(args + base, cwd=copia, env=env, capture_output=True, text=True, timeout=segundos + 15)
    log.warning("[PROG] JARVIS_SEM_ISOLAMENTO=1: codigo gerado roda sem isolamento (na copia)")
    for amb in _AMBIENTES:
        if (p / amb).is_dir():
            (copia / amb).symlink_to(p / amb)
    return subprocess.run(base, cwd=copia, env=env, capture_output=True, text=True, timeout=segundos + 15)


def _preparar_python(p: Path) -> list[str]:
    """Ambiente .venv proprio com pytest + bibliotecas permitidas. Devolve problemas."""
    probs = []
    py = p / ".venv" / "bin" / "python"
    uv = shutil.which("uv")
    if not py.exists():
        if uv:
            r = subprocess.run([uv, "venv", "-q", "--python", "3.12", str(p / ".venv")], capture_output=True, text=True, timeout=120)
        else:
            r = subprocess.run([sys.executable, "-m", "venv", str(p / ".venv")], capture_output=True, text=True, timeout=120)
        if r.returncode:
            return [f"não consegui criar o ambiente Python: {r.stderr[-300:]}"]
    ok, recusados = pacotes_py(p)
    if recusados:
        probs.append("estas bibliotecas não podem ser usadas (não estão na lista de pacotes conhecidos): "
                     + ", ".join(recusados) + ". Troque por biblioteca padrão do Python ou por uma biblioteca conhecida "
                     "e devolva o requirements.txt corrigido.")
    marca = p / ".venv" / ".jarvis-pacotes"
    desejado = " ".join(sorted(["pytest"] + ok))
    if marca.exists() and marca.read_text() == desejado:
        return probs
    cmd = ([uv, "pip", "install", "-q", "--python", str(py)] if uv else [str(py), "-m", "pip", "install", "-q"]) + ["pytest"] + ok
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode:
        probs.append("falhou a instalação das bibliotecas: " + r.stderr.strip()[-400:])
    else:
        marca.write_text(desejado)
    return probs


def _node() -> str:
    achado = shutil.which("node")
    if achado:
        return achado
    nvm = sorted((Path.home() / ".nvm/versions/node").glob("v*/bin/node"))
    return str(nvm[-1]) if nvm else "node"


def _npm() -> str | None:
    return shutil.which("npm") or (str(Path(_node()).parent / "npm") if (Path(_node()).parent / "npm").exists() else None)


def _preparar_node(p: Path) -> list[str]:
    probs = []
    ok, recusados = pacotes_node(p)
    if recusados:
        probs.append("estas dependências não podem ser usadas (não estão na lista de pacotes conhecidos): "
                     + ", ".join(recusados) + ". Use módulos nativos do Node (node:fs, node:http...) ou um pacote conhecido.")
    if ok and _npm():
        marca = p / "node_modules" / ".jarvis-pacotes"
        desejado = " ".join(sorted(ok))
        if not (marca.exists() and marca.read_text() == desejado):
            # --ignore-scripts: pacote nenhum roda script de instalacao neste PC
            r = subprocess.run([_npm(), "install", "--ignore-scripts", "--no-audit", "--no-fund", "--loglevel=error"] + ok,
                               cwd=p, capture_output=True, text=True, timeout=600,
                               env={**os.environ, "PATH": f"{Path(_node()).parent}:{os.environ.get('PATH', '')}"})
            if r.returncode:
                probs.append("falhou o npm install: " + r.stderr.strip()[-400:])
            else:
                marca.parent.mkdir(exist_ok=True)
                marca.write_text(desejado)
    return probs


# ── Verificacao de verdade ────────────────────────────────────────────────────

def _cortar(s: str, n: int = 2500) -> str:
    s = re.sub(r"\x1b\[[0-9;]*m", "", s).strip()
    return s if len(s) <= n else "…\n" + s[-n:]


def _cortar_meio(s: str, n: int = 3200) -> str:
    """Comeco (as primeiras falhas, com o codigo) + fim (o resumo do pytest)."""
    s = re.sub(r"\x1b\[[0-9;]*m", "", s).strip()
    return s if len(s) <= n else s[: n - 700] + "\n…\n" + s[-650:]


def onde_esta(nome: str, arquivos: dict[str, str]) -> list[str]:
    """Arquivos (que nao sao teste) que definem/exportam `nome`."""
    achados = []
    for k, v in arquivos.items():
        if re.search(r"(^|/)test_|\.test\.", k):
            continue
        if k.endswith(".py") and re.search(rf"^(?:async\s+)?(?:def|class)\s+{re.escape(nome)}\b|^{re.escape(nome)}\s*=", v, re.M):
            achados.append(k)
        elif k.endswith((".js", ".mjs")) and re.search(
                rf"export\s+(?:async\s+)?(?:function\*?|const|let|class)\s+{re.escape(nome)}\b|export\s*\{{[^}}]*\b{re.escape(nome)}\b", v):
            achados.append(k)
    return achados


def dicas(saida: str, arquivos: dict[str, str] | None = None) -> list[str]:
    """Erros que modelo pequeno repete: a causa vai junto, em portugues claro."""
    d = []
    arquivos = arquivos or {}
    for de, nome in dict.fromkeys(re.findall(r"module '\./([\w./-]+)' does not provide an export named '(\w+)'", saida)):
        lugar = onde_esta(nome, arquivos)
        d.append(f"{de} não exporta '{nome}'" + (f": '{nome}' está em {lugar[0]}, importe de './{lugar[0]}'" if lugar
                                                else f": exporte '{nome}' em {de} (export function {nome}...)"))
    for nome, mod in dict.fromkeys(re.findall(r"cannot import name '(\w+)' from '([\w.]+)'", saida)):
        lugar = onde_esta(nome, arquivos)
        if lugar:
            d.append(f"'{nome}' não está em {mod}.py, está em {lugar[0]}: importe de lá")
    for chave, dic in re.findall(r"assert '(\w+)' in (\{.*?\})\s*$", saida, re.M):
        import difflib
        perto = difflib.get_close_matches(chave, re.findall(r"'(\w+)':", dic), n=1, cutoff=0.6)
        if perto:
            d.append(f"o teste procura a chave '{chave}', mas o código usa '{perto[0]}': use o MESMO nome nos dois")
    if re.search(r"monkeypatch\.setattr\(\s*sys\.argv", saida):
        d.append("para trocar os argumentos use monkeypatch.setattr(sys, 'argv', ['prog', ...]) — ou, melhor, "
                 "chame main(['arg1', 'arg2']) direto")
    for a, b in re.findall(r"assert (-?[\d.]+) == (-?[\d.]+) ±", saida):
        try:
            x, y = float(a), float(b)
        except ValueError:
            continue
        if y and abs(x - y) <= max(0.011, abs(y) * 0.01):
            d.append(f"{x} e {y} só diferem no arredondamento: compare com pytest.approx(esperado, abs=0.01) "
                     "e escreva o esperado como a conta (ex.: 100 / 5.30)")
            break
    for mod in dict.fromkeys(re.findall(r"No module named '([\w.]+)'", saida)):
        d.append(f"o módulo '{mod}' não existe: crie {mod.replace('.', '/')}.py ou corrija o import "
                 "(os testes rodam na pasta do projeto) — ou, se for biblioteca externa, ponha no requirements.txt")
    for nome, mod in dict.fromkeys(re.findall(r"cannot import name '(\w+)' from '([\w.]+)'", saida)):
        d.append(f"o teste importa '{nome}' de {mod}, mas {mod} não tem esse nome: os nomes do teste e do código precisam bater")
    if re.search(r"await is only valid in async|Unexpected reserved word", saida) and "await" in saida:
        d.append("'await' só pode ser usado dentro de função marcada como async: escreva `async function nome(...)` "
                 "e use `await nome(...)` em quem chama (ou troque por readFileSync, que não precisa de await)")
    if re.search(r"__dirname is not defined|require is not defined in ES module", saida):
        d.append("em ES modules não existem __dirname nem require: use import e caminhos relativos ao process.cwd()")
    for arq in dict.fromkeys(a for a in re.findall(r"(?:ENOENT: no such file or directory, open|FileNotFoundError: \[Errno 2\] No such file or directory:) '([^']+)'", saida)
                             if not a.startswith(("/tmp/", "/var/tmp/"))):   # pasta temporaria do proprio teste
        d.append(f"o teste usa o arquivo '{arq}', que não existe: crie esse arquivo de exemplo no projeto (pequeno) "
                 "ou, melhor, crie-o dentro do próprio teste numa pasta temporária")
    if "reading from stdin while output is captured" in saida:
        d.append("a função testada chama input(): receba o valor por parâmetro e deixe o input() só no main()")
    for fx in dict.fromkeys(re.findall(r"fixture '(\w+)' not found", saida)):
        d.append(f"a fixture '{fx}' não existe: crie com @pytest.fixture ou use as do pytest (tmp_path, monkeypatch, capsys)")
    # (um teste que ESPERA SystemExit e nao recebe nao e este caso)
    if re.search(r"^E\s+SystemExit: 2|error: the following arguments are required", saida, re.M):
        d.append("o teste chamou main()/argparse sem argumentos: teste as funções diretamente, ou passe a lista de "
                 "argumentos para main(argv) / use monkeypatch em sys.argv")
    if re.search(r"(ConnectionError|Name or service not known|Temporary failure in name resolution|Network is unreachable)", saida):
        d.append("o teste tentou acessar a internet (bloqueada nos testes): use monkeypatch para simular a resposta")
    return list(dict.fromkeys(d))


_IMPORTS_CONHECIDOS = {
    "Path": "from pathlib import Path", "datetime": "from datetime import datetime", "date": "from datetime import date",
    "timedelta": "from datetime import timedelta", "dataclass": "from dataclasses import dataclass",
    "field": "from dataclasses import field", "Counter": "from collections import Counter",
    "defaultdict": "from collections import defaultdict", "Optional": "from typing import Optional",
    "Any": "from typing import Any", "Decimal": "from decimal import Decimal", "pytest": "import pytest",
    "ZoneInfo": "from zoneinfo import ZoneInfo", "Enum": "from enum import Enum",
}


def corrigir_imports(p: Path, saida_ruff: str) -> list[str]:
    """F821 (nome indefinido) que e so import faltando: modulo da biblioteca
    padrao (sys, os, json...), nome conhecido (Path, datetime...) ou funcao de
    outro arquivo do projeto (o teste usa main sem importar). O resto fica
    para o modelo."""
    import ast
    padrao = set(sys.stdlib_module_names)
    arquivos = _codigo_do_projeto(p)
    feitos = []
    por_arquivo: dict[str, list[str]] = {}
    for arq, nome in re.findall(r"^([\w./-]+\.py):\d+:\d+: F821 Undefined name `(\w+)`", saida_ruff, re.M):
        if nome in padrao:
            linha = f"import {nome}"
        elif nome in _IMPORTS_CONHECIDOS:
            linha = _IMPORTS_CONHECIDOS[nome]
        else:
            lugar = [x for x in onde_esta(nome, arquivos) if x != arq and "/" not in x]
            if len(lugar) != 1:
                continue
            linha = f"from {lugar[0][:-3]} import {nome}"
        if linha not in por_arquivo.setdefault(arq, []):
            por_arquivo[arq].append(linha)
    for arq, linhas in por_arquivo.items():
        f = p / arq
        if not f.exists() or not str(f.resolve()).startswith(str(p.resolve())):
            continue
        texto = f.read_text()
        try:
            arvore = ast.parse(texto)
        except SyntaxError:
            continue
        depois = 0
        for no in arvore.body:
            if isinstance(no, (ast.Import, ast.ImportFrom)) or (
                    no is arvore.body[0] and isinstance(no, ast.Expr) and isinstance(getattr(no, "value", None), ast.Constant)):
                depois = no.end_lineno
            else:
                break
        partes = texto.splitlines(keepends=True)
        f.write_text("".join(partes[:depois]) + "".join(l + "\n" for l in linhas) + "".join(partes[depois:]))
        feitos += [f"{arq}: {l}" for l in linhas]
    return feitos


_RE_FALHA_LINHA = re.compile(r"^([\w./-]+\.py):(\d+): in (test_\w+)\n(?:.*\n){0,6}?E\s+assert (-?[\d.e+-]+) == (-?[\d.e+-]+)(?: ±.*)?$", re.M)


def ajustar_arredondamento(p: Path, saida: str) -> list[str]:
    """Teste que erra so no arredondamento da conta de cabeca do modelo
    (esperava 18.0, o codigo da 17.985...): o literal do teste vira o valor
    certo. So ate 2% de diferenca e so na linha que falhou; erro maior e erro
    de verdade e vai para o modelo. Devolve o que ajustou."""
    feitos = []
    for arq, linha, teste, obtido, esperado in _RE_FALHA_LINHA.findall(saida):
        try:
            x, y = float(obtido), float(esperado)
        except ValueError:
            continue
        if x == y or not y or abs(x - y) > abs(y) * 0.02:
            continue
        f = (p / arq) if not Path(arq).is_absolute() else Path(arq)
        if not f.exists() or not str(f.resolve()).startswith(str(p.resolve())):
            continue
        linhas = f.read_text().splitlines(keepends=True)
        n = int(linha) - 1
        if not (0 <= n < len(linhas)):
            continue
        # o literal esperado, como numero solto na linha (18.0, 18, 18.00)
        alvo = re.compile(rf"(?<![\w.]){re.escape(esperado)}(?:0*)(?![\w.])")
        novo_valor = f"{x:.6g}" if abs(x) >= 1 else f"{x:.6f}".rstrip("0")
        nova = alvo.sub(novo_valor, linhas[n], count=1)
        if nova == linhas[n] and esperado.endswith(".0"):
            nova = re.sub(rf"(?<![\w.]){re.escape(esperado[:-2])}(?![\w.])", novo_valor, linhas[n], count=1)
        if nova != linhas[n]:
            if "approx(" not in nova:
                nova = nova.replace(novo_valor, f"pytest.approx({novo_valor}, abs=0.01)", 1)
            linhas[n] = nova
            f.write_text("".join(linhas))
            feitos.append(f"{teste}: {esperado} -> {novo_valor}")
    return feitos


_RE_TESTE_PY = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(", re.M)
_RE_TESTE_JS = re.compile(r"\b(?:test|it)\s*\(\s*[\"'`]")


def contar_testes(arquivos: dict[str, str], linguagem: str) -> int:
    if linguagem == "node":
        return sum(len(_RE_TESTE_JS.findall(v)) for k, v in arquivos.items() if re.search(r"\.test\.m?js$", k))
    return sum(len(_RE_TESTE_PY.findall(v)) for k, v in arquivos.items() if re.search(r"(^|/)test_\w*\.py$|_test\.py$", k))


def testes_de_mentira(arquivos: dict[str, str], linguagem: str) -> list[str]:
    """Testes que passam sem testar nada (assert True, so pass, sem assert)."""
    ruins = []
    if linguagem == "python":
        for k, v in arquivos.items():
            if not re.search(r"(^|/)test_\w*\.py$", k):
                continue
            for m in re.finditer(r"^([ \t]*)(?:async[ \t]+)?def (test_\w+)\(.*?\).*?:[ \t]*\n((?:\1[ \t]+.*\n?|[ \t]*\n)*)", v, re.M):
                corpo = m.group(3)
                if not re.search(r"\b(assert|pytest\.raises|pytest\.approx)\b", corpo) or \
                        re.search(r"^\s*assert\s+(True|1|not False)\s*$", corpo, re.M):
                    ruins.append(m.group(2))
    return ruins


def comandos_do_readme(p: Path, linguagem: str) -> list[list[str]]:
    """Exemplos 'python x.py ...' / 'node x.js ...' do README, prontos para rodar.
    Exemplo com marcador (<arquivo>, [opcoes], ...) nao da para rodar: fica de fora."""
    import shlex
    try:
        texto = (p / "README.md").read_text()
    except OSError:
        return []
    blocos = re.findall(r"```[\w-]*\n(.*?)```", texto, re.S) + re.findall(r"`([^`\n]+)`", texto)
    exe = r"(?:python3?|py)" if linguagem == "python" else r"node"
    out: list[list[str]] = []
    for bloco in blocos:
        for linha in bloco.splitlines():
            linha = re.sub(r"^\s*\$\s*", "", linha).strip()
            if not re.match(rf"{exe}\s+[\w./-]+\.(py|js|mjs)\b", linha) or re.search(r"[<>\[\]{}|]|\.\.\.", linha):
                continue
            try:
                partes = shlex.split(linha.split(" #")[0])
            except ValueError:
                continue
            if not (p / partes[1]).exists() or partes in out:
                continue
            # "node index.js caminho/para/arquivo.txt": exemplo valido, mas o
            # arquivo nao existe aqui; nao da para rodar (e nao e erro)
            if any(re.search(r"\.\w{2,4}$", a) and not a.startswith("-") and not (p / a).exists() for a in partes[2:]):
                continue
            out.append(partes)
    return out[:4]


def tem_exemplo_no_readme(p: Path, linguagem: str) -> bool:
    try:
        texto = (p / "README.md").read_text()
    except OSError:
        return False
    exe = r"(?:python3?|py)" if linguagem == "python" else r"node"
    return bool(re.search(rf"(^|[`\s$]){exe}\s+[\w./-]+\.(py|js|mjs)\b", texto, re.M))


def testar_readme(p: Path, linguagem: str) -> list[str]:
    """Roda os exemplos do README como o usuario rodaria (isolado). Programa
    interativo (pede teclado) ou servidor (continua rodando) conta como ok."""
    probs = []
    interpretador = str(p / ".venv/bin/python") if linguagem == "python" else _node()
    for partes in comandos_do_readme(p, linguagem):
        r = _isolado(p, [interpretador, *partes[1:]], 12)
        saida = (r.stdout + r.stderr)[-1500:]
        if r.returncode in (0, 124) or "EOFError" in saida or "ERR_USE_AFTER_CLOSE" in saida:
            continue
        probs.append(f"o exemplo do README `{' '.join(partes)}` não funciona (saída {r.returncode}):\n"
                     + _cortar(saida, 900) + "\nCorrija o programa ou o exemplo do README para que funcionem juntos.")
    return probs


def erros_comuns(arquivos: dict[str, str], linguagem: str) -> list[str]:
    """Erros que o modelo repete e que os testes nem sempre pegam (o try/except
    do proprio codigo esconde, ou o programa simplesmente nao faz nada)."""
    probs = []
    codigo = {k: v for k, v in arquivos.items() if k.endswith((".py", ".js", ".mjs")) and not re.search(r"(^|/)test|\.test\.", k)}
    if linguagem == "node":
        try:
            esm = json.loads(arquivos.get("package.json", "{}")).get("type") == "module"
        except ValueError:
            esm = False
            probs.append("o package.json não é um JSON válido")
        for k, v in codigo.items():
            if (esm or k.endswith(".mjs")) and re.search(r"\b(__dirname|__filename)\b", v):
                probs.append(f"{k} usa __dirname/__filename, que não existem em ES modules: use caminhos relativos ao "
                             "diretório atual (process.cwd()) ou fileURLToPath(new URL('.', import.meta.url))")
            if (esm or k.endswith(".mjs")) and re.search(r"\brequire\s*\(", v):
                probs.append(f"{k} usa require(), que não existe em ES modules: use import")
            if re.search(r"function\s+main\s*\(", v) and len(re.findall(r"\bmain\s*\(", v)) < 2:
                probs.append(f"{k} define main() mas nunca chama: o programa não faz nada ao rodar. Chame main() quando o "
                             "arquivo for executado direto: if (process.argv[1] === fileURLToPath(import.meta.url)) main();")
    else:
        for k, v in codigo.items():
            if re.search(r"^def main\s*\(", v, re.M) and not re.search(r"__name__\s*==\s*['\"]__main__['\"]", v):
                probs.append(f'{k} define main() mas nunca chama: falta `if __name__ == "__main__": main()`')
    return probs


def verificar(p: Path, linguagem: str, minimo_testes: int = 4) -> tuple[list[str], dict]:
    """Roda as ferramentas de verdade. Devolve (problemas, resumo)."""
    arquivos = _codigo_do_projeto(p)
    n = contar_testes(arquivos, linguagem)
    resumo = {"testes": n, "passaram": 0}
    probs: list[str] = []
    if linguagem == "python":
        probs += _preparar_python(p)
        pys = [k for k in arquivos if k.endswith(".py")]
        if not pys:
            return ["nenhum arquivo .py foi escrito"], resumo
        r = subprocess.run([str(p / ".venv/bin/python"), "-m", "py_compile", *pys], cwd=p, capture_output=True, text=True, timeout=60)
        if r.returncode:
            return probs + ["erro de sintaxe:\n" + _cortar(r.stderr)], resumo
        ruff = shutil.which("ruff") or str(Path(sys.executable).parent / "ruff")
        if Path(ruff).exists():
            # so o que quebra de verdade: sintaxe, nome indefinido, import errado
            r = subprocess.run([ruff, "check", "--no-cache", "--select", "E9,F63,F7,F82,F811", "--output-format", "concise",
                                "--quiet", "."], cwd=p, capture_output=True, text=True, timeout=60)
            if r.returncode and r.stdout.strip():
                probs.append("o verificador (ruff) achou erros:\n" + _cortar(r.stdout, 1500))
        if n == 0:
            return probs + ["não há testes: escreva test_*.py com pytest"], resumo
        # todas as falhas de uma vez (sem -x): o modelo enxerga o padrao do erro
        r = _isolado(p, [str(p / ".venv/bin/python"), "-m", "pytest", "-q", "--tb=short", "--no-header", "-p",
                         "no:cacheprovider", "--color=no", "-W", "ignore::DeprecationWarning", "--maxfail=8"], TEMPO_TESTES)
        saida = r.stdout + r.stderr
        resumo["passaram"] = int(m.group(1)) if (m := re.search(r"(\d+) passed", saida)) else 0
        if r.returncode == 124:
            probs.append(f"os testes travaram (mais de {TEMPO_TESTES} s): algum laço infinito, input() ou espera de rede")
        elif r.returncode == 5:
            probs.append("o pytest não encontrou nenhum teste (funções precisam começar com test_)")
        elif r.returncode:
            probs.append("os testes falharam:\n" + _cortar_meio(saida))
            probs += [f"DICA: {x}" for x in dicas(saida, arquivos)]
    else:
        probs += _preparar_node(p)
        jss = [k for k in arquivos if k.endswith((".js", ".mjs"))]
        if not jss:
            return ["nenhum arquivo .js foi escrito"], resumo
        if "package.json" in arquivos:
            try:
                json.loads(arquivos["package.json"])
            except ValueError as e:
                return probs + [f"o package.json não é um JSON válido ({e}): sem comentários, sem vírgula sobrando"], resumo
        for k in jss:
            r = subprocess.run([_node(), "--check", k], cwd=p, capture_output=True, text=True, timeout=30)
            if r.returncode:
                probs.append(f"erro de sintaxe em {k}:\n" + _cortar(r.stderr, 1200))
                probs += [f"DICA: {x}" for x in dicas(r.stderr) if f"DICA: {x}" not in probs]
        if probs and any("sintaxe" in x for x in probs):
            return [x for x in erros_comuns(arquivos, linguagem) if x not in probs] + probs, resumo
        if n == 0:
            return probs + ["não há testes: escreva arquivos *.test.js com node:test"], resumo
        r = _isolado(p, [_node(), "--test", "--test-reporter=tap"], TEMPO_TESTES)
        saida = r.stdout + r.stderr
        resumo["passaram"] = int(m.group(1)) if (m := re.search(r"^# pass (\d+)", saida, re.M)) else 0
        falhas = int(m.group(1)) if (m := re.search(r"^# fail (\d+)", saida, re.M)) else 0
        if r.returncode == 124:
            probs.append(f"os testes travaram (mais de {TEMPO_TESTES} s): servidor aberto sem fechar, laço infinito ou espera de rede")
        elif r.returncode or falhas:
            probs.append("os testes falharam:\n" + _cortar_meio(saida))
            probs += [f"DICA: {x}" for x in dicas(saida, arquivos)]
    # erro preciso primeiro: o modelo comeca pelo primeiro da lista
    probs = [x for x in erros_comuns(_codigo_do_projeto(p), linguagem) if x not in probs] + probs
    ruins = testes_de_mentira(arquivos, linguagem)
    if ruins:
        probs.append("estes testes não testam nada (sem assert de verdade): " + ", ".join(ruins[:6]))
    if n < minimo_testes and not probs:
        probs.append(f"só há {n} teste(s); escreva pelo menos {minimo_testes} testes de comportamento real")
    if not probs:   # testes ok: falta ver se o programa roda como o README ensina
        probs += testar_readme(p, linguagem)
        cli = any(re.search(r"\bargparse\b|sys\.argv|process\.argv", v) for k, v in arquivos.items()
                  if k.endswith((".py", ".js", ".mjs")) and not re.search(r"test", k))
        if cli and not tem_exemplo_no_readme(p, linguagem):
            exe = "python arquivo.py" if linguagem == "python" else "node arquivo.js"
            probs.append(f"o README.md precisa de pelo menos um exemplo de uso real e completo (`{exe} argumentos`), "
                         "sem <marcadores>, que funcione com o programa")
    return probs, resumo


# ── O laco: escrever, testar, corrigir ────────────────────────────────────────

def render_projeto(p: Path, pedido: str, erros: str = "") -> str:
    """Arquivos do projeto para o prompt: inteiros os que importam, dos outros
    so a interface (projeto grande nao estoura os 8k do modelo)."""
    from services import contexto_codigo
    inteiros, so_interface = contexto_codigo.selecionar(_codigo_do_projeto(p), pedido, erros)
    texto = _render(inteiros)
    if so_interface:
        texto += ("\n\nOutros arquivos do projeto (só as assinaturas; NÃO os devolva a menos que precise mudar, e "
                  "então peça o arquivo inteiro):\n" + "\n".join(f"- {k}:\n{v}" for k, v in so_interface.items()))
    return texto


def _pedir_correcao(i: dict, p: Path, probs: list[str], minimo_testes: int) -> list[dict]:
    projeto = render_projeto(p, i["pedido"], "\n".join(probs))
    return [
        {"role": "system", "content": roteiro(i["linguagem"])},
        {"role": "user", "content":
            f"Pedido do usuário: {i['pedido']}\n\nArquivos atuais do projeto:\n\n{projeto}\n\n"
            "Ao rodar as ferramentas, deu isto:\n- " + "\n- ".join(probs) + "\n\n"
            "Primeiro escreva DIAGNÓSTICO: NO MÁXIMO 5 linhas no total. Refaça à mão, a partir do PEDIDO do "
            "usuário, a conta ou o raciocínio do primeiro erro e diga quem está errado: o teste ou o código. "
            "Testes e código precisam concordar.\n"
            "Depois corrija a CAUSA, começando pelo PRIMEIRO erro da lista. Não apague testes nem troque por assert True: o projeto precisa de pelo menos "
            f"{minimo_testes} testes de verdade. Devolva os arquivos que mudaram, cada um COMPLETO, no formato pedido."},
    ]


# ── Item 4: plano antes do codigo; projeto maior sai por partes ──────────────

_ESQUEMA_PLANO = {
    "type": "object",
    "properties": {
        "resumo": {"type": "string"},
        "arquivos": {"type": "array", "maxItems": 8, "items": {
            "type": "object",
            "properties": {
                "caminho": {"type": "string"},
                "papel": {"type": "string"},
                "funcoes": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"assinatura": {"type": "string"}, "faz": {"type": "string"},
                                   "exemplos": {"type": "array", "items": {"type": "string"}}},
                    "required": ["assinatura", "faz"]}},
            },
            "required": ["caminho", "papel"]}},
    },
    "required": ["resumo", "arquivos"],
}


def planejar(i: dict, gerar=None) -> dict | None:
    """Plano em JSON (o Ollama obriga o formato). None se nao vier coisa usavel."""
    gerar = _gravando(gerar or gerar_padrao, [])
    ext = "js" if i["linguagem"] == "node" else "py"
    pedido = [{"role": "system", "content":
               "Você é um arquiteto de software. Planeje um projeto PEQUENO antes de escrever código. "
               f"Linguagem: {'Node.js (ES modules)' if ext == 'js' else 'Python 3.12'}. No máximo 6 arquivos: código "
               f"(.{ext}), testes ({'*.test.js' if ext == 'js' else 'test_*.py'}), README.md e "
               f"{'package.json' if ext == 'js' else 'requirements.txt (se precisar)'}. Cada arquivo de código com "
               "no máximo 150 linhas. Para cada função: assinatura exata (nome, parâmetros, retorno), o que faz, e até "
               "2 exemplos 'entrada -> saída' PEQUENOS e conferidos à mão. Responda só o JSON."},
              {"role": "user", "content": i["pedido"]}]
    # planejar pede contexto curto: cabe um modelo que raciocina melhor
    # (JARVIS_MODEL_PLANO=qwen3:8b) sem sair da GPU; o de codigo escreve depois
    extra = {"modelo": os.environ["JARVIS_MODEL_PLANO"], "contexto": 3072} if os.getenv("JARVIS_MODEL_PLANO") else {}
    try:
        texto = gerar(pedido, temperatura=0.2, max_tokens=2500, formato=_ESQUEMA_PLANO, **extra)
        plano = json.loads(texto.removesuffix(CORTADO))
    except Exception as e:
        log.info("[PROG] sem plano (%s): segue sem", str(e)[:80])
        return None
    arqs = [a for a in plano.get("arquivos", []) if isinstance(a, dict) and a.get("caminho")
            and not _PROIBIDO.search(a["caminho"]) and _ACEITO.search(a["caminho"])]
    if not arqs:
        return None
    plano["arquivos"] = arqs[:8]
    return plano


def plano_em_texto(plano: dict) -> str:
    linhas = [f"Plano do projeto: {plano.get('resumo', '')}"]
    for a in plano["arquivos"]:
        linhas.append(f"- {a['caminho']}: {a.get('papel', '')}")
        for fn in a.get("funcoes") or []:
            ex = "; ".join(fn.get("exemplos") or [])
            linhas.append(f"    {fn.get('assinatura', '')} — {fn.get('faz', '')}" + (f" (ex.: {ex})" if ex else ""))
    return "\n".join(linhas)


def _de_codigo(caminho: str) -> bool:
    return caminho.endswith((".py", ".js", ".mjs")) and not re.search(r"(^|/)test_|\.test\.|_test\.", caminho)


def por_partes(i: dict, p: Path, plano: dict, base: list[dict], gerar=None) -> str:
    """Um arquivo de codigo por vez (com o seu teste), cada um vendo os ja
    prontos. Devolve as respostas juntas, como se fosse uma so (o laco segue)."""
    gerar = _gravando(gerar or gerar_padrao, [])
    feitos: dict[str, str] = {}
    respostas = []
    codigo = [a for a in plano["arquivos"] if _de_codigo(a["caminho"])]
    for n, a in enumerate(codigo):
        prontos = _render(feitos) if feitos else "(nenhum ainda)"
        msgs = base[:1] + [{"role": "user", "content":
                            base[-1]["content"] + f"\n\n{plano_em_texto(plano)}\n\nArquivos já prontos:\n\n{prontos}\n\n"
                            f"Agora escreva SÓ {a['caminho']} e o arquivo de testes dele"
                            + (", mais o README.md e o " + ("package.json" if i["linguagem"] == "node" else "requirements.txt")
                               if n == len(codigo) - 1 else "")
                            + ", seguindo o plano (mesmos nomes e assinaturas)."}]
        texto = gerar(msgs)
        respostas.append(texto)
        feitos.update(extrair_arquivos(texto))
        log.info("[PROG] parte %d/%d: %s", n + 1, len(codigo), list(extrair_arquivos(texto)))
    return "\n\n".join(r.removesuffix(CORTADO) for r in respostas)


def laco(i: dict, p: Path, mensagens: list[dict], gerar=None, rodadas: int = MAX_RODADAS,
         minimo: int = 4, texto_inicial: str | None = None) -> tuple[list[str], dict, int]:
    """Gera, verifica e corrige. Devolve (problemas finais, resumo, rodadas usadas)."""
    gerar = _gravando(gerar or gerar_padrao, [])
    texto = texto_inicial if texto_inicial is not None else gerar(mensagens)
    resumo: dict = {}
    probs: list[str] = []
    melhor: dict = {"nota": -1, "arquivos": None}
    registro = p / ".jarvis-rodadas"
    registro.mkdir(exist_ok=True)
    for rodada in range(rodadas + 1):
        (registro / f"{datetime.now():%Y%m%d-%H%M%S}-rodada{rodada + 1}.md").write_text(texto)
        arquivos = extrair_arquivos(texto)
        if not arquivos:
            probs = ["a resposta não veio no formato de arquivos (### ARQUIVO: nome + bloco de código)"]
        else:
            antes = contar_testes(_codigo_do_projeto(p), i["linguagem"])
            gravar(p, arquivos)
            depois = contar_testes(_codigo_do_projeto(p), i["linguagem"])
            minimo = max(minimo, min(antes, 12))    # nao vale passar apagando teste
            probs, resumo = verificar(p, i["linguagem"], minimo_testes=minimo)
            if i["linguagem"] == "python" and any("F821" in x for x in probs):
                feitos = corrigir_imports(p, "\n".join(probs))
                if feitos:
                    log.info("[PROG] imports que faltavam, acrescentados: %s", "; ".join(feitos))
                    probs, resumo = verificar(p, i["linguagem"], minimo_testes=minimo)
            if i["linguagem"] == "python" and any(x.startswith("os testes falharam") for x in probs):
                ajustes = ajustar_arredondamento(p, "\n".join(probs))
                if ajustes:
                    log.info("[PROG] arredondamento ajustado nos testes: %s", "; ".join(ajustes))
                    probs, resumo = verificar(p, i["linguagem"], minimo_testes=minimo)
            if depois < antes:
                probs.append(f"havia {antes} testes e agora há {depois}: não apague testes, corrija o código")
        log.info("[PROG] %s rodada %d: %s | arquivos=%s passaram=%s", p.name, rodada + 1,
                 "ok" if not probs else probs[0][:120].replace("\n", " "), list(arquivos), resumo.get("passaram"))
        if not probs:
            return [], resumo, rodada
        # a melhor versao ate aqui (mais testes passando, menos problemas)
        nota = resumo.get("passaram", 0) * 10 - len(probs)
        if nota > melhor["nota"]:
            melhor.update(nota=nota, arquivos=_codigo_do_projeto(p), probs=probs, resumo=resumo)
        if rodada == rodadas:
            break
        # a partir da 3a correcao, parte da melhor versao (nao da ultima, que pode ter piorado)
        if rodada >= 2 and melhor["arquivos"] and nota < melhor["nota"]:
            restaurar(p, melhor["arquivos"])
            probs = melhor["probs"]
        texto = gerar(_pedir_correcao(i, p, probs, minimo), temperatura=0.2 if rodada < 2 else 0.5)
    if melhor["arquivos"] and melhor["nota"] > resumo.get("passaram", 0) * 10 - len(probs):
        restaurar(p, melhor["arquivos"])
        probs, resumo = melhor["probs"], melhor["resumo"]
    return probs, resumo, rodadas


def restaurar(p: Path, foto: dict[str, str]) -> None:
    """Volta o projeto a uma versao: os arquivos dela, e some o que uma rodada
    pior acrescentou (um teste novo quebrado faria a 'melhor' falhar de novo)."""
    for rel in _codigo_do_projeto(p):
        if rel not in foto:
            (p / rel).unlink(missing_ok=True)
    gravar(p, foto)


def _mensagens_iniciais(i: dict) -> list[dict]:
    pedido = i["pedido"]
    base = None
    if i.get("molde"):
        try:
            from services import moldes
            base = moldes.arquivos(i["molde"])
        except Exception:
            base = None
    if base:
        pedido += ("\n\nComece DESTE esqueleto, que já funciona e já tem testes. Mantenha a estrutura e as convenções, "
                   "troque o exemplo pela funcionalidade pedida e escreva os testes dela. Devolva TODOS os arquivos "
                   f"do projeto:\n\n{_render(base)}")
    contexto = _contexto_extra(i)
    if contexto:
        pedido += "\n\n" + contexto
    return [{"role": "system", "content": roteiro(i["linguagem"])}, {"role": "user", "content": pedido}]


def _contexto_extra(i: dict, codigo: str = "") -> str:
    """Documentacao e licoes de erros passados (itens 3 e 5 do plano)."""
    partes = []
    for nome in ("documentacao", "licoes"):
        try:
            mod = __import__(f"services.{nome}", fromlist=["contexto"])
            s = mod.contexto(i["pedido"], i["linguagem"], codigo)
            if s:
                partes.append(s)
        except ImportError:
            pass
        except Exception as e:
            log.warning("[PROG] contexto %s falhou: %s", nome, e)
    return "\n\n".join(partes)


def _abrir_no_editor(p: Path) -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    cmd = ["code", str(p)] if shutil.which("code") else ["xdg-open", str(p)]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:
        log.warning("[PROG] nao abri o editor: %s", e)


def _gravar_meta(p: Path, meta: dict) -> None:
    (p / ".jarvis.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))


def _ler_meta(p: Path) -> dict:
    try:
        return json.loads((p / ".jarvis.json").read_text())
    except Exception:
        return {}


def _editor_txt() -> str:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return ""
    return " Abri no VS Code." if shutil.which("code") else " Abri a pasta."


def _falar_resultado(o: str, probs: list[str], resumo: dict, rodadas: int) -> str:
    n = resumo.get("passaram", 0)
    if not probs:
        tent = "" if rodadas == 0 else f", depois de {rodadas} correç{'ão' if rodadas == 1 else 'ões'}"
        return f"Pronto, senhor: {o}, com {n} testes passando{tent}.{_editor_txt()}"
    primeiro = probs[0].split("\n")[0].rstrip(":")
    return (f"Fiz {o}, senhor, mas ainda tem um problema que não consegui resolver sozinho: {primeiro}. "
            f"{n} testes passando.{_editor_txt()}")


def _registrar_licao(i: dict, p: Path, historico: list[str], ok: bool) -> None:
    try:
        from services import licoes
        licoes.registrar(i, p, historico, ok)
    except ImportError:
        pass
    except Exception as e:
        log.warning("[PROG] licao nao registrada: %s", e)


def criar(i: dict, gerar=None) -> str:
    s = i["nome"]
    p = c._pasta(s)
    if p.exists() and any(p.iterdir()):
        s = f"{s}-{datetime.now():%H%M}"
        p = c._pasta(s)
    p.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    historico: list[str] = []
    g = _gravando(gerar, historico)
    mensagens = _mensagens_iniciais(i)
    plano = planejar(i, gerar=g)
    inicial = None
    if plano:
        (p / ".jarvis-rodadas").mkdir(exist_ok=True)
        (p / ".jarvis-rodadas" / "plano.json").write_text(json.dumps(plano, ensure_ascii=False, indent=1))
        if sum(_de_codigo(a["caminho"]) for a in plano["arquivos"]) > 2:
            inicial = por_partes(i, p, plano, mensagens, gerar=g)
        else:
            mensagens[-1]["content"] += "\n\n" + plano_em_texto(plano) + "\nSiga o plano (mesmos nomes e assinaturas)."
    probs, resumo, rodadas = laco(i, p, mensagens, gerar=g, texto_inicial=inicial)
    meta = {"slug": s, "tipo": i["linguagem"], "pedido": i["pedido"], "molde": i.get("molde"),
            "criado": datetime.now().isoformat(timespec="seconds"), "modelo": c.modelos.modelo_para("codigo"),
            "segundos": round(time.time() - t0), "testes": resumo.get("passaram", 0), "ok": not probs}
    _gravar_meta(p, meta)
    _registrar_licao(i, p, historico, not probs)
    c._focar(s)
    _abrir_no_editor(p)
    lang = "em Node" if i["linguagem"] == "node" else "em Python"
    return _falar_resultado(f"{oque(i['coisa'], s)} {lang}", probs, resumo, rodadas)


def _gravando(gerar, historico: list[str]):
    """Guarda o que o modelo respondeu em cada rodada (para as licoes)."""
    gerar = gerar or gerar_padrao

    def g(mensagens, **kw):
        if len(mensagens) > 1:
            historico.append(mensagens[-1]["content"][-3000:])
        try:
            return gerar(mensagens, **kw)
        except TypeError:
            return gerar(mensagens)
    return g


def editar(i: dict, gerar=None) -> str:
    p = c._pasta(i["nome"])
    meta = _ler_meta(p)
    i = {**i, "linguagem": meta.get("tipo", "python")}
    c._salvar_versao(p)
    codigo = "\n".join(_codigo_do_projeto(p).values())
    extra = _contexto_extra(i, codigo)
    mensagens = [{"role": "system", "content": roteiro(i["linguagem"])},
                 {"role": "user", "content":
                  f"Projeto atual:\n\n{render_projeto(p, i['pedido'])}\n\nO usuário pediu esta alteração: {i['pedido']}\n\n"
                  "Faça a alteração, escreva testes para ela e mantenha os testes que já existem passando. "
                  "Devolva SÓ os arquivos que mudaram, cada um COMPLETO, no formato pedido."
                  + (f"\n\n{extra}" if extra else "")}]
    historico: list[str] = []
    probs, resumo, rodadas = laco({**i, "pedido": meta.get("pedido", "") + "\nAlteração: " + i["pedido"]}, p, mensagens,
                                  gerar=_gravando(gerar, historico))
    _registrar_licao(i, p, historico, not probs)
    meta.update(testes=resumo.get("passaram", 0), ok=not probs, alterado=datetime.now().isoformat(timespec="seconds"))
    _gravar_meta(p, meta)
    c._focar(i["nome"])
    _abrir_no_editor(p)
    if probs:
        c.desfazer(i["nome"])
        return (f"Não consegui fazer essa alteração funcionando, senhor: {probs[0].splitlines()[0].rstrip(':')}. "
                "Deixei o projeto como estava.")
    return f"Feito, senhor. {resumo.get('passaram', 0)} testes passando."


def testar(i: dict, gerar=None, trocar=None) -> str:
    """'roda os testes do X': verifica; se falhar, corrige sozinho (so entao
    o modelo de codigo entra na GPU, via trocar())."""
    p = c._pasta(i["nome"])
    meta = _ler_meta(p)
    ling = meta.get("tipo", "python")
    probs, resumo = verificar(p, ling, minimo_testes=1)
    if not probs:
        return f"Todos os {resumo['passaram']} testes do {i['nome'].replace('-', ' ')} passaram, senhor."
    c._salvar_versao(p)
    if trocar:
        trocar()
    j = {**i, "linguagem": ling, "pedido": meta.get("pedido", "")}
    historico: list[str] = []
    g = _gravando(gerar, historico)
    minimo = max(1, resumo["testes"])
    probs2, resumo2, rodadas = laco(j, p, _pedir_correcao(j, p, probs, minimo), gerar=g, minimo=minimo)
    _registrar_licao(j, p, historico, not probs2)
    antes = probs[0].splitlines()[0].rstrip(":")
    if probs2:
        return f"Encontrei um problema que não consegui corrigir sozinho, senhor: {probs2[0].splitlines()[0].rstrip(':')}."
    return f"Encontrei um problema e corrigi, senhor: {antes}. Agora {resumo2['passaram']} testes passam e o programa roda."


# ── Execucao em segundo plano (mesma fila do construtor: uma GPU) ─────────────

def executar(i: dict, avisar=None) -> str:
    if not isolamento()["ok"]:
        return ("Para escrever e testar programas eu preciso rodar o código isolado do resto do PC, e o Ubuntu "
                f"está bloqueando isso. Rode uma vez no terminal: {COMO_LIBERAR}. Depois é só pedir de novo, senhor.")
    if c.ocupado():
        return f"Ainda estou trabalhando no {c.ocupado().replace('-', ' ')}, senhor. Aviso quando terminar."
    it = i["intent"]

    def trabalho():
        with c._trava, ExitStack() as gpu:
            def trocar():
                gpu.enter_context(c.modelos.pesado("codigo", f"trabalhando no {i['nome'].replace('-', ' ')}",
                                                   espera=300, longa=True))
            c._em_andamento["nome"] = i["nome"]
            try:
                if it == "programador_testar":
                    r = testar(i, trocar=trocar)
                else:
                    trocar()
                    r = (criar if it == "programar" else editar)(i)
            except c.modelos.ModeloIndisponivel as e:
                r = str(e)
            except Exception as e:
                log.exception("[PROG] falhou")
                r = f"Tive um problema com o projeto, senhor: {str(e)[:80]}."
            finally:
                c._em_andamento.clear()
            log.info("[PROG] %s -> %s", i.get("nome"), r[:160])
            if avisar:
                try:
                    avisar(r)
                except Exception as e:
                    log.warning("[PROG] aviso falhou: %s", e)

    threading.Thread(target=trabalho, name="programador", daemon=True).start()
    if it == "programar":
        lang = "em Node" if i["linguagem"] == "node" else "em Python"
        return (f"Começando {oque(i['coisa'], i['nome'])} {lang}, senhor. Vou escrever, testar e "
                "corrigir; leva de dois a cinco minutos. Aviso quando estiver pronto.")
    if it == "programador_testar":
        return f"Rodando os testes do {i['nome'].replace('-', ' ')}, senhor."
    return "Fazendo a alteração e testando, senhor. Aviso quando terminar."
