# Guia de instalação e operação

A Sexta-Feira é para uma pessoa e roda no computador dela. Este guia cobre o Linux (Ubuntu e Debian), que é a plataforma mantida.

## O que é preciso

| | Sem GPU | Com GPU NVIDIA |
|---|---|---|
| Python | 3.11 a 3.13 | 3.11 a 3.13 |
| Disco livre | uns 8 GB | uns 15 GB |
| Modelo escolhido | `qwen2.5:1.5b` ou `qwen2.5:3b`, conforme a memória | `qwen2.5:7b` com 6 GB de vídeo; `qwen2.5:3b` com 4 GB |

## Instalar com o script

```bash
git clone https://github.com/luizfernandoantonio345-webs/JARVIS.git
cd JARVIS
./scripts/instalar.sh
```

| Opção | O que muda |
|---|---|
| `--so-verificar` | só mostra o que falta; não altera nada |
| `--sem-perguntas` | aceita os passos comuns; não usa `sudo` nem roda script da internet, só mostra o comando |

Ele nunca sobrescreve o `.env`. Se um download cair, rode de novo.

## Instalar à mão

```bash
sudo apt install python3-venv ffmpeg xclip libportaudio2 tesseract-ocr tesseract-ocr-por
python3 -m venv .venv
# só sem GPU, para não baixar as bibliotecas da NVIDIA:
.venv/bin/python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.venv/bin/python -m pip install -r backend/requirements.txt

cp .env.example .env && chmod 600 .env
```

No `.env`, ajuste `JARVIS_MODEL` (um modelo que apareça em `ollama list`) e `JARVIS_HOST=127.0.0.1`.
Instale o Ollama por [ollama.com/download](https://ollama.com/download), baixe o modelo com `ollama pull qwen2.5:7b` e confira tudo:

```bash
.venv/bin/python check_jarvis.py
./start.sh
```

Na primeira vez ela baixa os modelos de fala e de busca na memória; depois inicia sem internet.

## Rodar como serviço

```bash
./scripts/instalar_servico.sh               # início com a sessão, ícone, Super+J e backup diário
./scripts/instalar_servico.sh --sem-janela  # sem abrir a interface ao entrar
./scripts/instalar_servico.sh desinstalar   # remove o serviço; o projeto fica
```

É um serviço do usuário (`systemd --user`), porque precisa da sessão gráfica para abrir programas e mexer no som.

```bash
systemctl --user status jarvis
systemctl --user restart jarvis     # depois de mudar o .env
journalctl --user -u jarvis -f
curl http://127.0.0.1:8000/health
```

## Usar no celular

```bash
./scripts/configurar_tailscale.sh       # publica só para os seus aparelhos do Tailscale
.venv/bin/python scripts/seguranca.py   # cria a chave e o link de acesso do aparelho
systemctl --user restart jarvis
```

O link fica em `~/.config/jarvis/tokens/`; abra-o uma vez no aparelho. `scripts/seguranca.py --listar` mostra os aparelhos e
`--revogar <nome>` corta o acesso de um deles.

**Não abra a porta 8000 no roteador nem publique por um proxy na internet.** Ela controla o seu computador. Sem `JARVIS_SECRET_KEY`,
qualquer aparelho que alcance a porta tem acesso; por isso o instalador deixa `JARVIS_HOST=127.0.0.1`.

## Atualizar, copiar e voltar

```bash
./scripts/atualizar.sh --ver       # o que mudaria
./scripts/atualizar.sh             # atualiza; se a versão nova não subir, volta sozinho
./scripts/atualizar.sh --voltar    # volta para a versão anterior
.venv/bin/python scripts/backup.py            # cópia agora
.venv/bin/python scripts/backup.py --listar   # cópias em ~/.local/share/jarvis/backups
```

## Recursos opcionais

Pergunte **"o que falta configurar?"** ou abra Configurações > Primeiros passos. As variáveis estão explicadas no
[`.env.example`](../.env.example). As páginas da v6 (globo, Meu PC, escritório, conexões) ligam com `FEATURE_...=true`.

Para os programas que ela escreve rodarem sem internet no Ubuntu 24.04 ou mais novo: `./scripts/isolamento_bwrap.sh` (usa `sudo`).

## Docker

```bash
JARVIS_MODEL=qwen2.5:3b docker compose --profile setup up -d
```

Sobe o Ollama, baixa o modelo e inicia a Sexta-Feira em `http://localhost:8000`. O contêiner não vê a sua área de trabalho: conversa, memória e
pesquisa funcionam; abrir programas, volume, escuta no PC e leitura da tela não. O arquivo não passa a GPU ao Ollama e publica as portas
8000 e 11434 na rede: use só em rede de confiança e defina `JARVIS_SECRET_KEY`.

## Windows

`start.bat` inicia a Sexta-Feira se houver um ambiente em `venv311`:

```powershell
python -m venv venv311
venv311\Scripts\pip install -r backend\requirements.txt
copy .env.example .env
start.bat
```

Os testes também rodam no Windows, mas os recursos de área de trabalho são do Linux.

## Problemas comuns

| Sintoma | O que fazer |
|---|---|
| Não inicia | `journalctl --user -u jarvis -n 60 --no-pager`, ou `./start.sh` num terminal, que diz o motivo |
| "Ollama não respondeu" | `systemctl status ollama` e `sudo systemctl start ollama` |
| "Modelo não existe localmente" | `ollama pull <modelo>` ou ajuste `JARVIS_MODEL` |
| Porta em uso | `ss -ltnp 'sport = :8000'`, ou mude `JARVIS_PORT` |
| Resposta lenta | `ollama ps` mostra quanto do modelo está na GPU; feche o que usa a placa ou escolha um modelo menor |
| Não ouve | pergunte "como está meu microfone?"; confira a permissão do navegador para o microfone |
| Fala sem voz | a voz padrão precisa de internet; pergunte "como configuro a voz sem internet?" |
