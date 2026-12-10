"""Construtor de sites e apps do JARVIS — 100% local (qwen2.5-coder:7b).

    "JARVIS, cria um site para a barbearia Navalha de Ouro"
    "JARVIS, faz um app de lista de tarefas"
    "JARVIS, muda as cores do site para preto e dourado"
    "JARVIS, volta a versão anterior do site"
    "JARVIS, quais projetos você criou?"  /  "abre o projeto barbearia"

Por que nao o laco de ferramentas do agente: testado em 28/11, o modelo de 7B
escreveu um HTML quebrado e gastou 6 rodadas tentando consertar com edicoes
pequenas (o texto exato do edit nunca batia). Aqui e o contrario:
  1. UMA geracao do arquivo inteiro, com um roteiro de design forte (Tailwind,
     conteudo real em portugues, responsivo) -- o que modelo pequeno faz bem;
  2. verificacao de verdade: HTML completo + Chrome invisivel abrindo a pagina
     e capturando erro de JavaScript;
  3. se falhou, o erro volta para o modelo corrigir o arquivo inteiro (ate 2x);
  4. abre no navegador e avisa por voz.
Ajustes ("muda a cor") reescrevem o arquivo inteiro a partir do atual, com
versao guardada para desfazer.

Onde fica: ~/projetos/criacoes/<nome>/ (JARVIS_CRIACOES). Nunca dentro do
JARVIS. Servido por um servidor proprio em 127.0.0.1:8010 (outra origem): o
codigo gerado nao roda na origem do JARVIS e nao alcanca a API dele.
"""
from __future__ import annotations

import asyncio
import functools
import http.server
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import httpx

log = logging.getLogger("jarvis.construtor")

PORTA = int(os.getenv("JARVIS_CRIACOES_PORTA", "8010"))
MODELO = os.getenv("JARVIS_MODEL_CODIGO", "qwen2.5-coder:7b")
MAX_CORRECOES = 2


def pasta_criacoes() -> Path:
    p = Path(os.getenv("JARVIS_CRIACOES", str(Path.home() / "projetos" / "criacoes"))).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _ollama() -> str:
    try:
        from config import cfg
        return cfg.ollama_url.replace("localhost", "127.0.0.1")
    except Exception:
        return "http://127.0.0.1:11434"


# ── Entender o pedido ─────────────────────────────────────────────────────────

_VERBO_CRIAR = (r"(?:cria|crie|criar|criamos|faz|faca|fazer|faça|monta|monte|montar|gera|gere|gerar|"
                r"desenvolve|desenvolva|desenvolver|constroi|construa|construir|programa|programe|"
                r"quero|preciso de|me ve|me da)")
_COISA = (r"(site|sitezinho|pagina|landing page|landing|portfolio|blog|loja virtual|"
          r"app|aplicativo|aplicacao|sistema|jogo|joguinho|calculadora|dashboard|painel|formulario|cardapio)")
_RE_CRIAR = re.compile(rf"^(?:jarvis\s+)?{_VERBO_CRIAR}\s+(?:pra mim\s+|para mim\s+)?(?:um|uma|o|a|meu|minha)?\s*"
                       rf"(?:novo\s+|nova\s+)?{_COISA}\b(.*)$")
_RE_EDITAR = re.compile(
    r"^(?:jarvis\s+)?(?:muda|mude|mudar|troca|troque|trocar|altera|altere|alterar|adiciona|adicione|adicionar|"
    r"coloca|coloque|colocar|poe|ponha|bota|bote|remove|remova|remover|tira|tire|tirar|aumenta|aumente|"
    r"diminui|diminua|deixa|deixe|melhora|melhore|corrige|corrija|arruma|arrume|inclui|inclua|traduz|traduza)\b")
_RE_ALVO_EDICAO = re.compile(
    r"\b(site|pagina|app|aplicativo|projeto|cor|cores|titulo|botao|botoes|secao|fonte|menu|rodape|cabecalho|"
    r"logo|fundo|texto|textos|imagem|imagens|layout|design|tema|preco|precos|contato|whatsapp|formulario|"
    r"tela|modo escuro|tarefa|tarefas|lista|placar|tabela)\b")
_RE_DESFAZER = re.compile(r"\b(volta|voltar|desfaz|desfaca|desfazer|restaura|restaure)\b.*\b(versao|site|app|projeto|pagina)\b")
_RE_LISTAR = re.compile(r"\b(quais|lista|listar|liste|mostra|meus)\b.*\b(projetos|sites|apps|aplicativos|criacoes)\b")
_RE_ABRIR = re.compile(r"^(?:jarvis\s+)?(?:abre|abra|abrir|mostra|mostre)\s+(?:o |a |meu |minha )?(?:projeto|site|app|aplicativo|criacao|script|programa|bot|api)\s+(?:do |da |de )?(.+)$")

# Projeto em foco: o ultimo criado/aberto. "muda a cor" vale para ele.
_atual: dict = {"slug": None, "ate": 0.0}
_FOCO_S = 3 * 3600


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def slug(texto: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", _sem_acento(texto.lower())).strip("-")
    return s[:40].strip("-") or "projeto"


def _nome_do_pedido(resto: str, coisa: str) -> str:
    """'para a barbearia Navalha de Ouro com ...' -> 'navalha-de-ouro'."""
    r = resto.strip()
    m = re.search(r"\b(?:chamad[oa]|com o nome(?: de)?|de nome|nome)\s+(.+?)(?:\s+(?:com|que|para|pra|onde|e tenha|e que)\b|$)", r)
    if m:
        return slug(m.group(1))
    m = re.search(r"\b(?:para|pra|de|da|do|sobre)\s+(?:a |o |uma |um |minha |meu )?(.+?)(?:\s+(?:com|que|onde|e tenha|e que)\b|$)", r)
    if m:
        palavras = m.group(1).split()[:4]
        return slug(" ".join(palavras))
    return slug(f"{coisa}-{datetime.now():%d%m-%H%M}")


def projetos() -> list[dict]:
    out = []
    for p in sorted(pasta_criacoes().iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        meta = p / ".jarvis.json"
        if p.is_dir() and meta.exists():
            try:
                out.append(json.loads(meta.read_text()))
            except Exception:
                pass
    return out


def _achar_projeto(nome: str) -> str | None:
    alvo = slug(nome)
    nomes = [p["slug"] for p in projetos()]
    if alvo in nomes:
        return alvo
    for s in nomes:
        if alvo in s or s in alvo:
            return s
    import difflib
    m = difflib.get_close_matches(alvo, nomes, n=1, cutoff=0.6)
    return m[0] if m else None


def _tipo(s: str) -> str:
    try:
        return json.loads((pasta_criacoes() / s / ".jarvis.json").read_text()).get("tipo", "site")
    except Exception:
        return "site"


def em_foco() -> str | None:
    if _atual["slug"] and time.time() < _atual["ate"] and (pasta_criacoes() / _atual["slug"]).exists():
        return _atual["slug"]
    return None


def _focar(s: str) -> None:
    _atual.update(slug=s, ate=time.time() + _FOCO_S)


def entender(t: str, original: str = "") -> dict | None:
    """t: normalizado (minusculo, sem acento). original: com acento/maiusculas."""
    original = original or t
    m = _RE_CRIAR.match(t)
    if m:
        coisa = m.group(1)
        if coisa == "jogo" and re.search(r"\b(do|da|de)\s+(flamengo|corinthians|palmeiras|brasil|cruzeiro|atletico)\b", t):
            return None  # "quero o jogo do Flamengo" e placar, nao programacao
        tipo = "app" if coisa in ("app", "aplicativo", "aplicacao", "sistema", "jogo", "joguinho",
                                  "calculadora", "dashboard", "painel", "formulario") else "site"
        paginas = 1
        n = re.search(r"\b(\d|duas|tres|quatro|cinco)\s+paginas\b", t)
        if n:
            paginas = {"duas": 2, "tres": 3, "quatro": 4, "cinco": 5}.get(n.group(1)) or int(n.group(1))
        elif re.search(r"\bvarias paginas\b", t):
            paginas = 3
        nome = _nome_do_pedido(m.group(2), coisa)
        if coisa in ("jogo", "joguinho", "calculadora", "cardapio", "dashboard", "painel", "formulario") \
                and not re.search(r"\b(chamad[oa]|nome)\b", m.group(2)):
            nome = slug(" ".join((coisa + " " + m.group(2)).split()[:4]))   # jogo-da-velha
        return {"intent": "construir", "tipo": tipo, "coisa": coisa, "pedido": original.strip(),
                "nome": nome, "paginas": max(1, min(paginas, 5))}
    if _RE_LISTAR.search(t):
        return {"intent": "construtor_listar"}
    m = _RE_ABRIR.match(t)
    if m and _achar_projeto(m.group(1)):
        return {"intent": "construtor_abrir", "nome": _achar_projeto(m.group(1))}
    foco = em_foco()
    if _RE_EDITAR.match(t) or _RE_DESFAZER.search(t):
        # "muda as cores da calculadora": o projeto citado pelo nome vale mais
        # que o em foco; sem nome, "do site/app" = o em foco ou o mais recente
        palavras = set(re.findall(r"[a-z0-9]{4,}", t)) - {"site", "pagina", "projeto", "cores", "muda", "mude",
                                                          "troca", "para", "aplicativo", "versao", "volta"}
        citado = next((p["slug"] for p in projetos() if palavras & set(p["slug"].split("-"))
                       and p.get("tipo", "site") in ("site", "app")), None)
        if citado:
            foco = citado
        elif not foco and re.search(r"\b(site|app|aplicativo|projeto|pagina)\b", t):
            ps = projetos()
            foco = ps[0]["slug"] if ps else None
    if foco and _tipo(foco) not in ("site", "app") and not _RE_DESFAZER.search(t):
        foco = None   # projeto de codigo: o programador cuida (desfazer vale para os dois)
    if foco and _RE_DESFAZER.search(t):
        return {"intent": "construtor_desfazer", "nome": foco}
    if re.search(r"\b(spotify|youtube|musica|musicas|playlist|volume|som|alarme|lembrete|timer)\b", t):
        return None  # "coloca a lista de rock no Spotify" nao e ajuste de site
    if foco and _RE_EDITAR.match(t) and _RE_ALVO_EDICAO.search(t):
        return {"intent": "construtor_editar", "nome": foco, "pedido": original.strip()}
    return None


# ── Modelo de codigo ──────────────────────────────────────────────────────────

_ROTEIRO = """Você é um desenvolvedor front-end sênior e designer. Gere UM arquivo HTML completo e pronto para uso.

Regras obrigatórias:
- Comece com <!DOCTYPE html> e termine com </html>. Nada fora do código.
- <html lang="pt-BR">, <meta charset="utf-8"> e <meta name="viewport" content="width=device-width, initial-scale=1">.
- Estilo com Tailwind: <script src="https://cdn.tailwindcss.com"></script> no <head>. Use classes do Tailwind; CSS próprio só se precisar.
- Fonte do Google Fonts (ex.: Inter ou Poppins) aplicada no body.
- Design moderno e profissional: paleta coerente, bom contraste, espaçamento generoso, cantos arredondados, sombras suaves, hover nos botões e links, totalmente responsivo (celular primeiro).
- Todo o texto em português do Brasil, com conteúdo REAL e plausível para o tema (nada de lorem ipsum, nada de "texto aqui").
- Sem imagens externas: use gradientes, emojis ou ícones SVG inline.
- JavaScript puro (sem bibliotecas além do Tailwind), no fim do <body>, sem erros no console.
- Links de WhatsApp no formato https://wa.me/5531999999999 (número de exemplo se não for informado). Telefone e e-mail de exemplo plausíveis.
- Inclua TODOS os itens que o usuário pedir, cada um visível na página.
- Espaçamento: nunca deixe textos e botões encostados (use mt-6/mt-8 e gap).
- Ano atual: {ano}.
- Responda SOMENTE com o código dentro de um bloco ```html."""

_ROTEIRO_SITE = """Estrutura de site: cabeçalho fixo com logo em texto e menu (com menu hambúrguer funcional no celular), seção principal (hero) com chamada forte e botão de ação, seções pedidas pelo usuário (serviços com preços, sobre, depoimentos, contato, horários, etc. conforme o tema), e rodapé. Navegação suave entre seções (scroll-behavior: smooth). O conteúdo de TODA seção fica num container centralizado com margem lateral: <div class="max-w-6xl mx-auto px-6"> (nada de texto encostado na borda da tela)."""

_ROTEIRO_APP = """É um APLICATIVO web de uma página que precisa FUNCIONAR de verdade: toda a lógica em JavaScript, estado salvo no localStorage (os dados continuam ao recarregar), validação das entradas, estados vazios com mensagem amigável, botões com ação real. Interface limpa estilo app de celular, com título no topo. O app fica CENTRALIZADO na tela: <body class="min-h-screen flex items-center justify-center p-4"> e o conteúdo num cartão <main class="w-full max-w-md mx-auto ...">."""


def _gerar(mensagens: list[dict], max_tokens: int = 7000, temperatura: float = 0.4) -> str:
    """Chama o modelo de codigo e devolve o texto (sem streaming)."""
    r = httpx.post(f"{_ollama()}/api/chat", timeout=600, json={
        "model": MODELO, "messages": mensagens, "stream": False,
        # 8k de contexto: o arquivo inteiro volta no ajuste. keep_alive curto:
        # o modelo de conversa precisa da VRAM de volta logo depois.
        "options": {"num_ctx": 8192, "num_predict": max_tokens, "temperature": temperatura},
        "keep_alive": 60,
    })
    r.raise_for_status()
    return r.json()["message"]["content"]


def _extrair_html(texto: str) -> str:
    m = re.search(r"```(?:html)?\s*\n(.*?)(?:```|$)", texto, re.S)
    codigo = (m.group(1) if m else texto).strip()
    i = codigo.lower().find("<!doctype")
    if i < 0:
        i = codigo.lower().find("<html")
    return codigo[i:] if i >= 0 else codigo


# ── Verificacao ───────────────────────────────────────────────────────────────

def _chrome() -> str | None:
    for b in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(b):
            return b
    return None


# Item pedido -> sinal de que esta na pagina. No teste de 28/11 o modelo
# esqueceu o horario e o botao de WhatsApp que estavam no pedido.
_ITENS = [
    (r"whats", r"wa\.me/|api\.whatsapp\.com", "o botão/link de WhatsApp (https://wa.me/...)"),
    (r"horario|funcionamento", r"hor[aá]rio|funcionamento|\b\d{1,2}h", "a seção de horário de funcionamento"),
    (r"preco|valor", r"R\$", "os preços (em R$)"),
    (r"depoiment", r"depoiment", "a seção de depoimentos"),
    (r"contato", r"contato", "a seção de contato"),
    (r"mapa|localiza|endereco", r"endere[cç]o|mapa|localiza", "o endereço/localização"),
    (r"galeria|fotos", r"galeria|fotos", "a galeria"),
    (r"modo escuro|tema escuro|dark", r"dark|escuro", "o modo escuro"),
]


def itens_faltando(pedido: str, html: str) -> list[str]:
    p = _sem_acento(pedido.lower())
    return [f"faltou {nome}, que o usuário pediu" for pedir, sinal, nome in _ITENS
            if re.search(pedir, p) and not re.search(sinal, html, re.I)]


# Teste de uso para apps: preenche os campos, clica nos botoes/celulas e
# marca no <body> se a tela mudou. "Reiniciar"/"Limpar" ficam de fora (desfariam
# o que os outros cliques fizeram). Submit nao navega (a pagina sumiria).
_TESTE_DE_USO = """<script>
window.addEventListener('load',()=>setTimeout(()=>{try{
document.addEventListener('submit',e=>e.preventDefault(),true);
const antes=document.body.innerText+document.body.innerHTML.length;
const hoje=new Date().toISOString().slice(0,10);
const valor={date:hoje,'datetime-local':hoje+'T10:00',time:'10:00',month:hoje.slice(0,7),week:'2026-W10',
 email:'teste@exemplo.com',url:'https://exemplo.com',tel:'31999999999',color:'#3366ff',range:null,number:'7'};
const disparar=e=>{e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));};
document.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=file]),textarea').forEach((e,i)=>{
 const t=(e.type||'text').toLowerCase();
 const num=/peso|altura|idade|valor|num|quant|preco|nota/i.test((e.name||'')+(e.id||'')+(e.placeholder||''));
 if(t==='range'){disparar(e);return;}
 e.value=(t in valor)?valor[t]:(num?'7':'teste '+i);disparar(e);});
document.querySelectorAll('select').forEach(e=>{const o=[...e.options].filter(x=>x.value&&!x.disabled);if(o.length){e.value=o[o.length-1].value;disparar(e);}});
const evitar=/reinici|limpar|reset|apagar|excluir|remover|novo jogo|zerar|cancelar/i;
[...document.querySelectorAll('button,[onclick],[role=button],td,.cell,[data-index],[data-cell],input[type=submit],input[type=button]')]
 .filter(e=>!evitar.test(e.innerText||e.value||'')).slice(0,30)
 .forEach(e=>{try{e.click()}catch(x){console.error('Uncaught '+x)}});
setTimeout(()=>document.body.setAttribute('data-jarvis-mudou',String(document.body.innerText+document.body.innerHTML.length!==antes)),300);
}catch(x){console.error('Uncaught '+x)}},500));
</script>"""


def _abrir_invisivel(chrome: str, arquivo: Path) -> tuple[str, str]:
    """(DOM final, stderr com o console) da pagina aberta no Chrome invisivel."""
    with tempfile.TemporaryDirectory() as perfil:
        r = subprocess.run(
            [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
             f"--user-data-dir={perfil}", "--enable-logging=stderr", "--v=0",
             "--virtual-time-budget=5000", "--dump-dom", arquivo.resolve().as_uri()],
            capture_output=True, text=True, timeout=45)
    return r.stdout, r.stderr


def _erros_js(stderr: str, quando: str) -> list[str]:
    out = []
    for linha in stderr.splitlines():
        if ":CONSOLE" in linha and re.search(r"Uncaught|Error", linha) and "tailwindcss.com should not be used in production" not in linha:
            msg = re.sub(r"^.*?CONSOLE[^\]]*\]\s*", "", linha)
            msg = re.sub(r', source: .*?\((\d+)\)$', r' (linha \1)', msg)
            out.append(f"erro de JavaScript {quando}: " + msg.strip('"')[:200])
    return out


def verificar(arquivo: Path, pedido: str = "", app: bool = False) -> list[str]:
    """Problemas reais do arquivo: estrutura incompleta, item pedido que
    faltou, erro de JavaScript ao abrir no Chrome invisivel e, para apps,
    erro ou tela parada ao usar (clicar/preencher). [] = ok."""
    html = arquivo.read_text(errors="replace")
    probs = itens_faltando(pedido, html) if pedido else []
    baixo = html.lower()
    if "<!doctype" not in baixo[:200] and "<html" not in baixo[:300]:
        probs.append("o arquivo não começa com <!DOCTYPE html>")
    if "</html>" not in baixo[-200:]:
        probs.append("o arquivo está cortado: não termina com </html> (escreva o arquivo inteiro, até o fim)")
    if baixo.count("<script") != baixo.count("</script>"):
        probs.append("há <script> sem fechamento </script>")
    if any("cortado" in x or "começa" in x or "<script>" in x for x in probs):
        return probs
    chrome = _chrome()
    if not chrome or os.getenv("JARVIS_NO_DESKTOP") == "1":
        return probs
    try:
        _dom, err = _abrir_invisivel(chrome, arquivo)
        probs += _erros_js(err, "ao abrir a página")
        if app and not probs:
            teste = arquivo.with_name(".teste-uso.html")
            i = html.lower().rfind("</body>")
            teste.write_text(html[:i] + _TESTE_DE_USO + html[i:] if i >= 0 else html + _TESTE_DE_USO)
            try:
                dom, err = _abrir_invisivel(chrome, teste)
            finally:
                teste.unlink(missing_ok=True)
            probs += _erros_js(err, "ao usar o app (clicar nos botões e preencher os campos)")
            if 'data-jarvis-mudou="false"' in dom:
                probs.append("ao clicar nos botões e preencher os campos, nada muda na tela: "
                             "ligue os eventos (addEventListener) e atualize a interface depois de cada ação")
    except Exception as e:
        log.warning("[CONSTRUTOR] Chrome invisivel falhou: %s", e)
    return probs[:5]


# ── Arquivos e versoes ────────────────────────────────────────────────────────

def _pasta(s: str) -> Path:
    return pasta_criacoes() / s


_VERSIONAR = (".html", ".css", ".js", ".mjs", ".py", ".json", ".md", ".txt", ".toml")
_FORA_DA_VERSAO = re.compile(r"(^|/)(\.|node_modules/|__pycache__/)")


def _salvar_versao(p: Path) -> None:
    """Copia os arquivos do projeto (subpastas tambem: 'app/rotas.py' vira
    'app%rotas.py'). Ambiente (.venv, node_modules) fica de fora."""
    v = p / ".versoes"
    v.mkdir(exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    for f in p.rglob("*"):
        rel = f.relative_to(p).as_posix()
        if f.is_file() and f.suffix in _VERSIONAR and not _FORA_DA_VERSAO.search(rel) and rel != "package-lock.json":
            shutil.copy2(f, v / f"{stamp}__{rel.replace('/', '%')}")


def _ultima_versao(p: Path) -> str | None:
    v = p / ".versoes"
    if not v.exists():
        return None
    stamps = sorted({f.name.split("__")[0] for f in v.iterdir()})
    return stamps[-1] if stamps else None


# ── Servidor das criacoes (outra origem) ──────────────────────────────────────

_servidor: http.server.ThreadingHTTPServer | None = None


class _Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):  # silencioso no log do JARVIS
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def list_directory(self, path):  # sem listar pastas (nem .versoes)
        self.send_error(404)

    def send_head(self):
        if "/." in self.path:      # .jarvis.json, .versoes
            self.send_error(404)
            return None
        return super().send_head()


def iniciar_servidor() -> bool:
    """Servidor estatico das criacoes em 127.0.0.1:PORTA (so este PC; pelo
    Tailscale, o configurar_tailscale.sh publica a porta para os seus aparelhos)."""
    global _servidor
    if _servidor:
        return True
    try:
        h = functools.partial(_Handler, directory=str(pasta_criacoes()))
        _servidor = http.server.ThreadingHTTPServer(("127.0.0.1", PORTA), h)
    except OSError as e:
        log.warning("[CONSTRUTOR] porta %s ocupada: %s", PORTA, e)
        return False
    threading.Thread(target=_servidor.serve_forever, name="criacoes", daemon=True).start()
    log.info("[CONSTRUTOR] criacoes em http://127.0.0.1:%s/", PORTA)
    return True


def endereco_local(s: str, arquivo: str = "") -> str:
    return f"http://127.0.0.1:{PORTA}/{s}/{arquivo}"


def endereco_remoto(s: str) -> str | None:
    """https://<pc>.ts.net:8443/<slug>/ quando o Tailscale esta configurado."""
    for o in (os.getenv("JARVIS_CORS_ORIGINS") or "").split(","):
        o = o.strip()
        if o.startswith("https://") and o.endswith(".ts.net"):
            return f"{o}:8443/{s}/"
    return None


def _abrir_no_navegador(s: str) -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    try:
        subprocess.Popen(["xdg-open", endereco_local(s)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except Exception as e:
        log.warning("[CONSTRUTOR] nao abri o navegador: %s", e)


# ── VRAM: um 7B por vez nos 6 GB ──────────────────────────────────────────────

def _modelo_conversa() -> str:
    """O mesmo que o stt_precise usa para carregar o LLM no boot."""
    if os.getenv("JARVIS_MODEL"):
        return os.environ["JARVIS_MODEL"]
    try:
        from config import get_config
        return get_config().model
    except Exception:
        return "qwen2.5:7b"


def _trocar_para_codigo() -> None:
    """Descarrega o modelo de conversa: com os dois, o de codigo ia parte para
    a CPU (lento) ou nem cabia."""
    try:
        httpx.post(f"{_ollama()}/api/generate", json={"model": _modelo_conversa(), "keep_alive": 0}, timeout=30)
    except Exception:
        pass
    if os.getenv("JARVIS_NO_DESKTOP") != "1":
        try:   # o Whisper tambem sai da GPU (a voz usa a copia na CPU ate o fim)
            from voice_v2.stt_precise import whisper_na_cpu
            whisper_na_cpu()
        except Exception as e:
            log.warning("[CONSTRUTOR] Whisper continuou na GPU: %s", e)


def _voltar_para_conversa() -> None:
    def carregar():
        httpx.post(f"{_ollama()}/api/generate", json={"model": MODELO, "keep_alive": 0}, timeout=30)
        for _ in range(20):   # espera o de codigo sair da VRAM de fato
            ps = httpx.get(f"{_ollama()}/api/ps", timeout=5).json().get("models", [])
            if not any(m.get("name", "").startswith(MODELO) for m in ps):
                break
            time.sleep(0.5)
        # mesmo num_ctx do chat: outro valor faria o Ollama recarregar de novo
        from ai.client import LLM_NUM_CTX
        httpx.post(f"{_ollama()}/api/generate", timeout=120, json={
            "model": _modelo_conversa(), "keep_alive": -1, "options": {"num_ctx": LLM_NUM_CTX}})
    try:
        if os.getenv("JARVIS_NO_DESKTOP") == "1":
            carregar()
            return
        from voice_v2.stt_precise import llm_antes_do_whisper
        llm_antes_do_whisper(carregar)
    except Exception as e:
        log.warning("[CONSTRUTOR] nao recarreguei o modelo de conversa: %s", e)


# ── Trabalho ──────────────────────────────────────────────────────────────────

_trava = threading.Lock()
_em_andamento: dict = {}


def ocupado() -> str | None:
    return _em_andamento.get("nome")


def _produzir(mensagens: list[dict], destino: Path, minimo: int = 0, pedido: str = "",
              app: bool = False) -> tuple[bool, list[str]]:
    """Gera, verifica e corrige ate MAX_CORRECOES vezes. Grava em destino."""
    texto = _gerar(mensagens)
    for tentativa in range(MAX_CORRECOES + 1):
        html = _extrair_html(texto)
        if minimo and len(html) < minimo:
            probs = [f"o arquivo veio muito menor que o original ({len(html)} de {minimo} caracteres): "
                     "devolva o arquivo INTEIRO, com todas as seções, não só a parte alterada"]
        else:
            html = re.sub(r"©\s*20\d\d", f"© {datetime.now().year}", html)
            destino.write_text(html)
            probs = verificar(destino, pedido, app)
        if not probs:
            return True, []
        log.info("[CONSTRUTOR] tentativa %d com problemas: %s", tentativa + 1, probs)
        if tentativa == MAX_CORRECOES:
            return destino.exists(), probs
        mensagens = mensagens + [
            {"role": "assistant", "content": texto},
            {"role": "user", "content": "O arquivo tem estes problemas:\n- " + "\n- ".join(probs)
                + "\nCorrija e devolva o arquivo HTML COMPLETO corrigido, num bloco ```html."},
        ]
        texto = _gerar(mensagens)
    return False, []


def _criar(i: dict) -> str:
    s = i["nome"]
    p = _pasta(s)
    if p.exists() and any(p.glob("*.html")):
        s = f"{s}-{datetime.now():%H%M}"
        p = _pasta(s)
    p.mkdir(parents=True, exist_ok=True)
    roteiro = _ROTEIRO.replace("{ano}", str(datetime.now().year)) + "\n\n" + (_ROTEIRO_APP if i["tipo"] == "app" else _ROTEIRO_SITE)
    paginas = i.get("paginas", 1)
    pedido = i["pedido"]
    if paginas > 1:
        pedido += (f"\n\nO site terá {paginas} páginas. Gere agora SÓ a página inicial (index.html); "
                   "o menu já deve ter links para as outras páginas (ex.: sobre.html, servicos.html, contato.html).")
    t0 = time.time()
    ok, probs = _produzir([{"role": "system", "content": roteiro}, {"role": "user", "content": pedido}],
                          p / "index.html", pedido=i["pedido"], app=i["tipo"] == "app")
    if ok and paginas > 1:
        index = (p / "index.html").read_text()
        links = [x for x in dict.fromkeys(re.findall(r'href="([a-z0-9_-]+\.html)"', index)) if x != "index.html"]
        for arq in links[: paginas - 1]:
            _produzir([{"role": "system", "content": roteiro},
                       {"role": "user", "content":
                        f"Pedido original: {i['pedido']}\n\nEsta é a página inicial já pronta:\n```html\n{index}\n```\n\n"
                        f"Gere a página {arq} do MESMO site: copie exatamente o mesmo <head>, cabeçalho, menu e "
                        f"rodapé da página inicial e crie o conteúdo próprio de '{arq[:-5]}'."}],
                      p / arq)
    meta = {"slug": s, "tipo": i["tipo"], "pedido": i["pedido"], "criado": datetime.now().isoformat(timespec="seconds"),
            "modelo": MODELO, "segundos": round(time.time() - t0)}
    (p / ".jarvis.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    _focar(s)
    if not ok:
        return f"Não consegui gerar o {i['coisa']}, senhor. O modelo de código não respondeu direito."
    iniciar_servidor()
    _abrir_no_navegador(s)
    nome = s.replace("-", " ")
    if nome.startswith(i["coisa"]):
        nome = nome[len(i["coisa"]):].strip() or nome   # "o jogo jogo da velha"
    aviso = f" Ficou com um detalhe que não consegui corrigir: {probs[0]}." if probs else ""
    remoto = endereco_remoto(s)
    fem = i["coisa"] in ("calculadora", "pagina", "landing page", "landing", "loja virtual", "aplicacao")
    artigo, aberto = ("A", "aberta") if fem else ("O", "aberto")
    return (f"Pronto, senhor. {artigo} {i['coisa']} {nome} está {aberto} no navegador.{aviso} "
            "Se quiser ajustar, é só pedir, por exemplo: muda as cores para azul."
            + (f" No celular: {remoto}" if remoto else ""))


_CORES = {
    # preto/branco = FUNDO (texto cinza-escuro nao e "site preto")
    "preto": r"bg-(?:black|(?:gray|neutral|zinc|slate|stone)-(?:800|900|950))|#0[0-9a-f]{2}\b|#(?:0|1)[0-9a-f]{5}\b",
    "dourado": r"amber|yellow|gold|#d4af37|#c9a|#b8860b|#ffd700|#e[0-9a-f]c|#f59e0b|#fbbf24|#eab308",
    "azul": r"blue|sky|indigo|cyan|navy", "verde": r"green|emerald|teal|lime",
    "vermelho": r"\bred|rose", "roxo": r"purple|violet|fuchsia", "rosa": r"pink|rose",
    "laranja": r"orange|amber", "branco": r"bg-white|#fff\b|#ffffff", "cinza": r"gray|slate|zinc|neutral",
}


def cores_nao_aplicadas(pedido: str, antes: str, depois: str) -> list[str]:
    """'muda para preto e dourado' e o arquivo nao ganhou nenhuma classe
    dessas cores: a alteracao nao foi feita (aconteceu no teste de 28/11)."""
    p = _sem_acento(pedido.lower())
    if not re.search(r"\b(cor|cores|tema|fundo|paleta)\b", p):
        return []
    falta = []
    for nome, rx in _CORES.items():
        fam = _NOME_FAMILIA.get(nome)
        if fam in _HEX_FAMILIA:   # a troca em codigo usa o hex da familia
            rx = rf"{rx}|{_HEX_FAMILIA[fam]}"
        if re.search(rf"\b{nome}s?\b", p) and len(re.findall(rx, depois, re.I)) <= len(re.findall(rx, antes, re.I)):
            falta.append(f"a cor {nome} pedida não foi aplicada: troque as classes de cor (bg-, text-, from-, to-, "
                         f"border-) dos elementos principais para tons de {nome}")
    return falta


# ── Cores sem IA ──────────────────────────────────────────────────────────────
# Trocar a paleta de um site Tailwind e mecanico: o modelo de 7B errava (pedido
# "preto e dourado" virou coral e laranja, 3 tentativas). Aqui e exato e na hora.
_FAMILIAS = ("slate gray zinc neutral stone red orange amber yellow lime green emerald teal cyan sky "
             "blue indigo violet purple fuchsia pink rose").split()
_NEUTRAS = {"slate", "gray", "zinc", "neutral", "stone"}
_NOME_FAMILIA = {"dourado": "amber", "dourada": "amber", "ouro": "amber", "amarelo": "yellow", "azul": "blue",
                 "verde": "emerald", "vermelho": "red", "roxo": "violet", "lilas": "purple", "rosa": "pink",
                 "laranja": "orange", "ciano": "cyan", "turquesa": "teal", "vinho": "rose", "marrom": "orange"}
_HEX_FAMILIA = {"amber": "#f59e0b", "yellow": "#eab308", "blue": "#3b82f6", "emerald": "#10b981", "red": "#ef4444",
                "violet": "#8b5cf6", "purple": "#a855f7", "pink": "#ec4899", "orange": "#f97316", "cyan": "#06b6d4",
                "teal": "#14b8a6", "rose": "#f43f5e"}
_PREFIXOS = r"(?:bg|text|from|via|to|border|ring|outline|fill|stroke|divide|placeholder|shadow|accent|caret|decoration)"
_RE_CLASSE = re.compile(rf"\b((?:[a-z-]+:)*{_PREFIXOS})-({'|'.join(_FAMILIAS)})-(\d{{2,3}})\b")


def recolorir(html: str, pedido: str) -> str | None:
    """'muda as cores para preto e dourado' -> fundo escuro + destaque amber.
    None se o pedido nao for so de cor ou nada mudaria."""
    p = _sem_acento(pedido.lower())
    if not re.search(r"\b(cor|cores|tema|fundo|paleta|escuro|claro)\b", p) and \
            not any(w.rstrip("s") in _NOME_FAMILIA or w in _NOME_FAMILIA or w.rstrip("s") in ("preto", "preta", "branco", "branca")
                    for w in re.findall(r"[a-z]+", p)):
        return None
    palavras = [w[:-1] if w.endswith("s") and w[:-1] in _NOME_FAMILIA else w for w in re.findall(r"[a-z]+", p)]
    alvo = next((_NOME_FAMILIA[w] for w in palavras if w in _NOME_FAMILIA), None)   # "dourados" = dourado
    escuro = bool(re.search(r"\b(preto|preta|escuro|escura|dark|noturno)\b", p))
    claro = bool(re.search(r"\b(branco|branca|claro|clara)\b", p)) and not escuro
    if not (alvo or escuro or claro):
        return None
    original = html
    usadas: dict[str, int] = {}
    for _pre, fam, _tom in _RE_CLASSE.findall(html):
        if fam not in _NEUTRAS:
            usadas[fam] = usadas.get(fam, 0) + 1
    destaque = set(sorted(usadas, key=usadas.get, reverse=True)[:2])   # cor principal (+ gradiente)
    if alvo and not destaque:
        # Pagina so em cinza (app de IMC do teste de 28/11): os botoes ganham a
        # cor pedida, e os anéis/bordas de foco tambem.
        def botao(m: re.Match) -> str:
            cls = re.sub(r"\b((?:hover:|active:)?bg)-(?:gray|slate|zinc|neutral|stone)-([5-9]00)\b",
                         lambda k: f"{k.group(1)}-{alvo}-{k.group(2)}", m.group(2))
            return m.group(1) + cls + m.group(3)
        html2 = re.sub(r'(<(?:button|a)\b[^>]*?class=")([^"]*)(")', botao, html)
        html2 = re.sub(r"\b((?:focus:)?(?:ring|border))-(?:gray|slate|zinc|neutral|stone)-([4-6]00)\b(?=[^\"]*\")",
                       lambda k: f"{k.group(1)}-{alvo}-{k.group(2)}" if k.group(1).startswith("focus:") else k.group(0), html2)
        if html2 == html:   # nem botao cinza: o titulo principal ganha a cor
            html2 = re.sub(r'(<h1\b[^>]*?class=")([^"]*)(")',
                           lambda m: m.group(1) + re.sub(r"\btext-(?:gray|slate|zinc|neutral|stone|black)(?:-\d{2,3})?\b",
                                                         f"text-{alvo}-600", m.group(2)) + m.group(3), html)
        html = html2

    def troca(m: re.Match) -> str:
        pre, fam, tom = m.group(1), m.group(2), int(m.group(3))
        base = pre.split(":")[-1]
        if alvo and fam in destaque:
            return f"{pre}-{alvo}-{tom}"
        if fam in _NEUTRAS and (escuro or claro):
            invertido = max(50, min(950, 1000 - tom))
            if (escuro and tom <= 300 and base in ("bg", "from", "via", "to")) or \
               (escuro and tom >= 500 and base in ("text", "placeholder")) or \
               (escuro and tom <= 300 and base in ("border", "divide", "ring")):
                return f"{pre}-neutral-{invertido}"
            if (claro and tom >= 700 and base in ("bg", "from", "via", "to")) or \
               (claro and tom <= 400 and base in ("text", "placeholder")):
                return f"{pre}-neutral-{invertido}"
        return m.group(0)

    novo = html
    if escuro and alvo:
        # Tema escuro: faixas grandes (topo/hero, secoes) ficam escuras e o
        # destaque vai para botoes e textos. Senao o botao dourado sumia no
        # fundo dourado do topo (visto no teste de 28/11).
        def faixa(m: re.Match) -> str:
            cls = m.group(2)
            if not re.search(r"\b(?:py-(?:1[2-9]|[2-9]\d)|min-h-|h-screen|hero)", cls):
                return m.group(0)
            cls = re.sub(rf"\b(bg|from|via|to)-(?:{'|'.join(f for f in _FAMILIAS if f not in _NEUTRAS)})-\d{{2,3}}\b",
                         lambda k: {"bg": "bg-neutral-900", "from": "from-neutral-950", "via": "via-neutral-900",
                                    "to": "to-neutral-800"}[k.group(1)], cls)
            return m.group(1) + cls + m.group(3)
        novo = re.sub(r'(<(?:section|header|div|main)\b[^>]*?class=")([^"]*)(")', faixa, novo)
    novo = _RE_CLASSE.sub(troca, novo)
    if escuro:
        novo = re.sub(r"\b((?:[a-z-]+:)*bg)-white\b", r"\1-neutral-900", novo)
        novo = re.sub(r"\b((?:[a-z-]+:)*text)-black\b", r"\1-white", novo)
        if not re.search(r"<body[^>]*\bbg-", novo):
            novo = re.sub(r"<body([^>]*?)class=\"", r'<body\1class="bg-neutral-950 text-neutral-100 ', novo, count=1) \
                if re.search(r"<body[^>]*class=\"", novo) else novo.replace("<body", '<body class="bg-neutral-950 text-neutral-100"', 1)
    if claro:
        novo = re.sub(r"\b((?:[a-z-]+:)*bg)-black\b", r"\1-white", novo)
    if alvo or escuro:
        # cor de destaque em CSS proprio (#ff6b6b etc.) tambem
        import colorsys

        def _rgb(h: str) -> tuple[float, float, float]:
            h6 = "".join(c * 2 for c in h) if len(h) == 3 else h
            return tuple(int(h6[i:i + 2], 16) / 255 for i in (0, 2, 4))

        def cor_de_fundo_ou_destaque(h: str) -> str:
            _h, l, sat = colorsys.rgb_to_hls(*_rgb(h))
            if alvo and sat > 0.45 and 0.25 < l < 0.8:
                return _HEX_FAMILIA[alvo]
            if escuro and l > 0.9:            # fundo claro em CSS proprio
                return "#171717"
            return "#" + h

        def cor_de_texto(h: str) -> str:
            _h, l, sat = colorsys.rgb_to_hls(*_rgb(h))
            if escuro and l < 0.35 and sat < 0.3:   # texto escuro num fundo que ficou escuro
                return "#e5e5e5"
            if alvo and sat > 0.45 and 0.25 < l < 0.8:
                return _HEX_FAMILIA[alvo]
            return "#" + h

        def troca_hex(m: re.Match) -> str:
            # decide pela propriedade: "color:" e texto; "background-color:",
            # "border-color:", classe text-[#..] etc. seguem a regra de fundo/destaque
            prop, h = m.group(1) or "", m.group(2)
            if re.fullmatch(r"color\s*:\s*", prop):
                return prop + cor_de_texto(h)
            return prop + cor_de_fundo_ou_destaque(h)

        # em <style>, style="..." e classes com valor livre (text-[#FF6B6B]); nunca em <script>
        partes = re.split(r"(<script[^>]*>.*?</script>)", novo, flags=re.S | re.I)

        def css(x: str) -> str:
            x = re.sub(r"((?<![\w-])[\w-]*color\s*:\s*)?#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", troca_hex, x)
            if escuro and alvo:   # degrade colorido do topo vira escuro; o destaque fica nos botoes
                x = re.sub(r"linear-gradient\(([^)]*)\)",
                           lambda m: "linear-gradient(135deg, #0a0a0a 0%, #262626 100%)"
                           if re.search(r"#[0-9a-fA-F]{3,6}", m.group(1)) else m.group(0), x)
            return x
        novo = "".join(x if x.lower().startswith("<script") else css(x) for x in partes)
    return novo if novo != original else None


_BLOCO = re.compile(r"<{5,}\s*BUSCAR\s*\n(.*?)\n={5,}\s*\n(.*?)\n?>{5,}\s*TROCAR", re.S)


def aplicar_trocas(html: str, resposta: str) -> tuple[str, list[str]]:
    """Aplica blocos BUSCAR/TROCAR. Aceita diferenca de espacos/linhas no
    BUSCAR (o modelo copia o trecho com pequenos erros)."""
    import difflib
    blocos = _BLOCO.findall(resposta)
    if not blocos:
        return html, ["nenhum bloco <<<<<<< BUSCAR / ======= / >>>>>>> TROCAR na resposta"]
    falhas = []
    for busca, troca in blocos:
        if busca and busca in html:
            html = html.replace(busca, troca, 1)
            continue
        linhas = html.split("\n")
        alvo = [x.strip() for x in busca.strip("\n").split("\n")]
        n = len(alvo)
        melhor, onde = 0.0, -1
        for k in range(0, max(1, len(linhas) - n + 1)):
            r = difflib.SequenceMatcher(None, "\n".join(x.strip() for x in linhas[k:k + n]), "\n".join(alvo)).ratio()
            if r > melhor:
                melhor, onde = r, k
        if melhor >= 0.8 and onde >= 0:
            linhas[onde:onde + n] = troca.split("\n")
            html = "\n".join(linhas)
        else:
            falhas.append("este trecho BUSCAR não existe no arquivo (copie o trecho exato): " + busca.strip()[:120])
    return html, falhas


_INSTRUCAO_TROCAS = """Faça a alteração com o MÍNIMO de mudança. NÃO devolva o arquivo inteiro.
Responda só com um ou mais blocos neste formato exato:

<<<<<<< BUSCAR
(linhas copiadas EXATAMENTE do arquivo atual)
=======
(as mesmas linhas já alteradas)
>>>>>>> TROCAR

Para mudar cores, troque as classes do Tailwind (bg-, text-, from-, via-, to-, border-, hover:) em cada elemento que tiver cor. Para adicionar uma seção, use como BUSCAR a linha onde ela entra e repita essa linha no TROCAR junto com a seção nova."""


def tentar_recolorir(i: dict) -> str | None:
    """Pedido so de cor: troca em codigo (sem IA, menos de 1 s). None se nao der."""
    if re.search(r"\b(adiciona|adicione|coloca|coloque|inclui|inclua|cria|crie|secao|pagina|botao novo)\b",
                 _sem_acento(i["pedido"].lower())):
        return None
    s = i["nome"]
    p = _pasta(s)
    alvo = p / "index.html"
    if not alvo.exists():
        return None
    atual = alvo.read_text()
    rec = recolorir(atual, i["pedido"])
    if not rec or cores_nao_aplicadas(i["pedido"], atual, rec):
        return None
    _salvar_versao(p)
    alvo.write_text(rec)
    if verificar(alvo, "", _eh_app(p)):
        alvo.write_text(atual)
        return None
    _focar(s)
    _abrir_no_navegador(s)
    return "Feito, senhor. Cores trocadas; atualizei a página no navegador."


def _eh_app(p: Path) -> bool:
    try:
        return json.loads((p / ".jarvis.json").read_text()).get("tipo") == "app"
    except Exception:
        return False


def _editar(i: dict) -> str:
    s = i["nome"]
    p = _pasta(s)
    alvo = p / "index.html"
    m = re.search(r"\b([a-z0-9_-]+)\s*\.html\b", _sem_acento(i["pedido"].lower()))
    if m and (p / f"{m.group(1)}.html").exists():
        alvo = p / f"{m.group(1)}.html"
    atual = alvo.read_text()
    _salvar_versao(p)
    remover = re.search(r"\b(remove|remova|remover|tira|tire|tirar|apaga|apague)\b", _sem_acento(i["pedido"].lower()))
    pedido_check = "" if remover else i["pedido"]   # "tira o WhatsApp" nao exige o WhatsApp de volta

    # 0) so cor: troca exata em codigo, na hora, sem IA
    r = tentar_recolorir(i)
    if r:
        return r

    # 1) trocas pontuais: o resto do site fica intacto
    msgs = [{"role": "system", "content": "Você é um desenvolvedor front-end sênior que edita arquivos HTML com Tailwind."},
            {"role": "user", "content": f"Arquivo atual:\n```html\n{atual}\n```\n\nAlteração pedida: {i['pedido']}\n\n{_INSTRUCAO_TROCAS}"}]
    for tentativa in range(MAX_CORRECOES + 1):
        resp = _gerar(msgs, max_tokens=4000)
        novo, probs = aplicar_trocas(atual, resp)
        if not probs:
            novo = re.sub(r"©\s*20\d\d", f"© {datetime.now().year}", novo)
            alvo.write_text(novo)
            probs = verificar(alvo, pedido_check, _eh_app(p)) + cores_nao_aplicadas(i["pedido"], atual, novo)
        if not probs:
            _focar(s)
            _abrir_no_navegador(s)
            return "Feito, senhor. Atualizei a página no navegador."
        log.info("[CONSTRUTOR] ajuste, tentativa %d: %s", tentativa + 1, probs)
        alvo.write_text(atual)
        msgs = msgs + [{"role": "assistant", "content": resp},
                       {"role": "user", "content": "Problemas:\n- " + "\n- ".join(probs) +
                        "\nRefaça os blocos BUSCAR/TROCAR a partir do arquivo ORIGINAL acima."}]

    # 2) ultimo recurso: arquivo inteiro, com trava contra perder conteudo
    meta = json.loads((p / ".jarvis.json").read_text()) if (p / ".jarvis.json").exists() else {"tipo": "site"}
    roteiro = _ROTEIRO.replace("{ano}", str(datetime.now().year)) + "\n\n" + (_ROTEIRO_APP if meta.get("tipo") == "app" else _ROTEIRO_SITE)
    ok, probs = _produzir([
        {"role": "system", "content": roteiro},
        {"role": "user", "content": f"Este é o arquivo atual:\n```html\n{atual}\n```\n\n"
                                    f"Faça esta alteração: {i['pedido']}\n\n"
                                    "Mantenha TODO o resto igual (mesmos textos, preços e seções). "
                                    "Devolva o arquivo HTML COMPLETO já alterado."},
    ], alvo, minimo=int(len(atual) * 0.6), pedido=pedido_check)
    probs = probs + (cores_nao_aplicadas(i["pedido"], atual, alvo.read_text()) if ok else [])
    if not ok or probs:
        desfazer(s)
        return ("Não consegui fazer essa alteração direito, senhor. Mantive a versão anterior. "
                "Tente pedir de outro jeito, mais específico.")
    _focar(s)
    _abrir_no_navegador(s)
    return "Feito, senhor. Atualizei a página no navegador."


def desfazer(s: str) -> str:
    p = _pasta(s)
    stamp = _ultima_versao(p)
    if not stamp:
        return "Não há versão anterior desse projeto, senhor."
    for f in (p / ".versoes").glob(f"{stamp}__*"):
        destino = p / f.name.split("__", 1)[1].replace("%", "/")
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, destino)
        f.unlink()
    if _tipo(s) in ("site", "app"):
        _abrir_no_navegador(s)
    return "Voltei para a versão anterior, senhor."


def executar(i: dict, avisar=None) -> str:
    """Responde na hora; o trabalho (1 a 4 minutos) roda em segundo plano e o
    resultado e falado por `avisar(texto)` quando termina."""
    it = i["intent"]
    if it == "construtor_listar":
        ps = projetos()
        if not ps:
            return "Ainda não criei nenhum projeto, senhor."
        nomes = ", ".join(p["slug"].replace("-", " ") for p in ps[:6])
        return f"Tenho {len(ps)} projeto{'s' if len(ps) > 1 else ''}, senhor: {nomes}."
    if it == "construtor_abrir":
        _focar(i["nome"])
        if _tipo(i["nome"]) not in ("site", "app"):
            from services import programador
            programador._abrir_no_editor(_pasta(i["nome"]))
            return f"Abrindo o projeto {i['nome'].replace('-', ' ')} no editor, senhor."
        iniciar_servidor()
        _abrir_no_navegador(i["nome"])
        return f"Abrindo o projeto {i['nome'].replace('-', ' ')}, senhor."
    if it == "construtor_desfazer":
        return desfazer(i["nome"])
    if it == "construtor_editar":
        r = tentar_recolorir(i)   # so cor: na hora, sem tirar o modelo de conversa da GPU
        if r:
            return r
    if ocupado():
        return f"Ainda estou trabalhando no {ocupado().replace('-', ' ')}, senhor. Aviso quando terminar."

    def trabalho():
        with _trava:
            _em_andamento["nome"] = i["nome"]
            try:
                _trocar_para_codigo()
                r = _criar(i) if it == "construir" else _editar(i)
            except Exception as e:
                log.exception("[CONSTRUTOR] falhou")
                r = f"Tive um problema construindo o projeto, senhor: {str(e)[:80]}."
            finally:
                _em_andamento.clear()
                _voltar_para_conversa()
            log.info("[CONSTRUTOR] %s -> %s", i.get("nome"), r[:120])
            if avisar:
                try:
                    avisar(r)
                except Exception as e:
                    log.warning("[CONSTRUTOR] aviso falhou: %s", e)

    threading.Thread(target=trabalho, name="construtor", daemon=True).start()
    if it == "construir":
        oque = "o aplicativo" if i["tipo"] == "app" else "o site"
        return (f"Começando {oque} {i['nome'].replace('-', ' ')}, senhor. "
                "Leva de um a três minutos; aviso quando estiver pronto.")
    return "Fazendo a alteração, senhor. Aviso quando terminar."


# ── Aviso falado (ligado pelo main.py) ────────────────────────────────────────

_aviso: dict = {"loop": None, "falar": None}


def configurar(loop: asyncio.AbstractEventLoop, falar) -> None:
    """falar: coroutine(texto) que fala na janela do PC ou na caixa de som."""
    _aviso.update(loop=loop, falar=falar)
    iniciar_servidor()


def avisar(texto: str) -> None:
    if _aviso["loop"] and _aviso["falar"]:
        asyncio.run_coroutine_threadsafe(_aviso["falar"](texto), _aviso["loop"])
