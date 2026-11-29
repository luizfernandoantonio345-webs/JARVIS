"""Documentacao offline para o programador (item 3 do plano).

O defeito que mais derruba codigo de modelo pequeno e API velha ou inventada:
python-telegram-bot com Updater/Filters (versao 13), discord.py sem intents,
pydantic .dict(), pandas .append(), node-fetch num Node que ja tem fetch...
Aqui ficam fichas curtas com a forma ATUAL de cada biblioteca e as armadilhas,
escolhidas pelo que o pedido (ou o codigo do projeto) cita. Nada sai do PC.

Para acrescentar uma ficha: uma entrada em FICHAS com as palavras que a ativam.
"""
from __future__ import annotations

import re
import unicodedata

FICHAS: list[dict] = [
    {"nome": "python-telegram-bot 21 (assíncrono)", "linguagem": "python",
     "gatilho": r"\b(telegram|telegram\.ext)\b",
     "texto": """\
Biblioteca: python-telegram-bot (requirements: python-telegram-bot). API ATUAL, toda async:
```python
import os
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Olá!")

def main() -> None:
    app = Application.builder().token(os.environ["TELEGRAM_TOKEN"]).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, responder))
    app.run_polling()
```
NÃO existe mais: Updater, Filters (maiúsculo), dispatcher, use_context, update.message.reply_text sem await.
Token só por variável de ambiente (nunca no código). Testes: teste as funções que montam as respostas
(texto -> texto); não inicie o bot nos testes."""},
    {"nome": "discord.py 2", "linguagem": "python", "gatilho": r"\bdiscord\b",
     "texto": """\
Biblioteca: discord.py (requirements: discord.py). Intents são OBRIGATÓRIOS:
```python
import os, discord
intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)

@client.event
async def on_message(message: discord.Message) -> None:
    if message.author == client.user:
        return
    if message.content.startswith("!oi"):
        await message.channel.send("Olá!")

client.run(os.environ["DISCORD_TOKEN"])
```
Comandos: from discord.ext import commands; bot = commands.Bot(command_prefix="!", intents=intents).
Testes: teste as funções de regra (texto -> resposta); não conecte ao Discord nos testes."""},
    {"nome": "FastAPI + Pydantic 2", "linguagem": "python", "gatilho": r"\b(fastapi|api|rest|endpoint|crud|pydantic)\b",
     "texto": """\
FastAPI com Pydantic 2 (requirements: fastapi, uvicorn, httpx):
- Modelos: class Item(BaseModel): nome: str = Field(min_length=1). Para dict use item.model_dump()
  (NÃO .dict(), que é da versão 1). Validação errada responde 422 sozinha.
- Erros: raise HTTPException(status_code=404, detail="não encontrado"). Criação: @app.post(..., status_code=201).
- Inicialização: use lifespan (o @app.on_event está obsoleto).
- Testes: from fastapi.testclient import TestClient; cliente = TestClient(app); cliente.get("/x").json().
  Zere o estado entre testes com uma fixture autouse.
- Rodar: uvicorn main:app --reload (documentação em /docs)."""},
    {"nome": "requests / httpx", "linguagem": "python", "gatilho": r"\b(requests|httpx|http|url|site|api externa|cotacao|clima|scraper|raspador|baixa|download)\b",
     "texto": """\
Requisições HTTP (requirements: requests):
- Sempre com timeout: r = requests.get(url, params={...}, timeout=10); r.raise_for_status(); dados = r.json().
- Testes NUNCA usam a internet: simule com monkeypatch:
```python
class Resp:
    status_code = 200
    def json(self): return {"valor": 5.3}
    def raise_for_status(self): pass
def test_x(monkeypatch):
    monkeypatch.setattr("modulo.requests.get", lambda *a, **k: Resp())
```"""},
    {"nome": "BeautifulSoup", "linguagem": "python", "gatilho": r"\b(beautifulsoup|bs4|scraper|raspador|raspar|extrair .* site|html)\b",
     "texto": """\
BeautifulSoup (requirements: beautifulsoup4, requests):
- sopa = BeautifulSoup(html, "html.parser"); sopa.select("div.noticia a"); el.get_text(strip=True); el.get("href").
- Separe baixar (requests) de extrair (função que recebe o HTML em texto). Teste a extração com um HTML
  pequeno escrito no próprio teste; não acesse a internet."""},
    {"nome": "pandas 2", "linguagem": "python", "gatilho": r"\b(pandas|planilha|excel|csv|xlsx|dataframe|tabela)\b",
     "texto": """\
pandas 2 (requirements: pandas; para Excel também openpyxl):
- df.append NÃO existe mais: use pd.concat([df, novo], ignore_index=True).
- CSV brasileiro: pd.read_csv(caminho, sep=";", decimal=",", encoding="utf-8").
- Agrupar: df.groupby("categoria", as_index=False)["valor"].sum().
- Sem pandas também dá: csv.DictReader / csv.DictWriter da biblioteca padrão (prefira se for simples).
- Testes: crie o arquivo em tmp_path com 3 a 5 linhas e confira o resultado."""},
    {"nome": "sqlite3", "linguagem": "python", "gatilho": r"\b(sqlite|banco|banco de dados|database|sql)\b",
     "texto": """\
sqlite3 (biblioteca padrão):
- `with sqlite3.connect(caminho) as con:` faz commit mas NÃO fecha: use contextlib.closing(sqlite3.connect(...)).
- Parâmetros sempre com ?: con.execute("SELECT * FROM t WHERE id = ?", (id_,)) (nunca f-string no SQL).
- con.row_factory = sqlite3.Row para acessar por nome.
- O caminho do banco é parâmetro das funções; nos testes use tmp_path / "teste.db"."""},
    {"nome": "arquivos e pastas", "linguagem": "python",
     "gatilho": r"\b(pasta|pastas|arquivos|renomeia|renomear|organiza|organizar|mover|copiar|backup|downloads|fotos)\b",
     "texto": """\
Arquivos e pastas (pathlib + shutil):
- for f in pasta.iterdir(): if f.is_file(): ext = f.suffix.lower()
- shutil.move(str(origem), str(destino)); destino.parent.mkdir(parents=True, exist_ok=True)
- Nome repetido no destino: acrescente " (1)", " (2)"... em vez de sobrescrever.
- Ofereça --simular (só mostra o que faria) antes de mexer de verdade.
- Data de foto: f.stat().st_mtime -> datetime.fromtimestamp(...).
- Testes: crie arquivos de exemplo em tmp_path e confira para onde foram."""},
    {"nome": "datas", "linguagem": "python", "gatilho": r"\b(data|datas|hora|horario|agenda|prazo|aniversario|calendario|dias)\b",
     "texto": """\
Datas:
- Fuso do Brasil: from zoneinfo import ZoneInfo; datetime.now(ZoneInfo("America/Sao_Paulo")).
- Formato brasileiro: d.strftime("%d/%m/%Y %H:%M"); ler: datetime.strptime(texto, "%d/%m/%Y").
- Funções recebem a data "de hoje" como parâmetro (hoje: date | None = None) para os testes não
  dependerem do relógio."""},
    {"nome": "Node: módulos nativos e testes", "linguagem": "node", "gatilho": r".",
     "texto": """\
Node 22+ (ES modules):
- fetch é global (NÃO instale node-fetch). Arquivos: import { readFile, writeFile } from "node:fs/promises".
- Entrada do programa: if (process.argv[1] === fileURLToPath(import.meta.url)) process.exitCode = main(process.argv.slice(2));
  (import { fileURLToPath } from "node:url"). __dirname e require NÃO existem em ES modules.
- Testes: import test from "node:test"; import assert from "node:assert/strict"; assert.equal / assert.deepEqual /
  assert.throws / await assert.rejects. Silenciar console: t.mock.method(console, "log", () => {}).
- Arquivo temporário nos testes: mkdtemp(join(tmpdir(), "teste-")) de node:fs/promises e node:os."""},
    {"nome": "Express", "linguagem": "node", "gatilho": r"\b(express|api|rest|servidor|server|endpoint|rotas?)\b",
     "texto": """\
API em Node:
- Sem dependência: node:http (como no esqueleto). Com Express (dependencies: express):
  import express from "express"; export const app = express(); app.use(express.json());
  app.get("/itens", (req, res) => res.json(itens)); res.status(404).json({ erro: "..." }).
- O app é exportado SEM listen; o listen fica em server.js. Testes: const s = app.listen(0); porta
  s.address().port; fetch(...); s.close() no t.after."""},
]


def _norm(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(ch))


def fichas_para(texto: str, linguagem: str, maximo: int = 3) -> list[dict]:
    t = _norm(texto)
    return [f for f in FICHAS if f["linguagem"] == linguagem and re.search(f["gatilho"], t)][:maximo]


def contexto(pedido: str, linguagem: str, codigo: str = "") -> str:
    """Bloco para o prompt. codigo: imports do projeto (num ajuste) tambem ativam fichas."""
    imports = " ".join(a or b for a, b in re.findall(r"^\s*(?:from|import)\s+([\w.]+)|from\s+[\"']([\w@/.-]+)[\"']",
                                                     codigo, re.M))
    fs = fichas_para(pedido + " " + imports, linguagem)
    if not fs:
        return ""
    return "Referência das bibliotecas (versões ATUAIS; siga isto, não a memória):\n\n" + \
        "\n\n".join(f"## {f['nome']}\n{f['texto']}" for f in fs)
