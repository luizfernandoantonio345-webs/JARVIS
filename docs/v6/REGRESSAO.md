# Sexta-Feira v6 — Checklist de regressão

Estado em 2026-12-10, branch `features-v6` (`40ccb9c`). Legenda da coluna **Como**:
**auto** = teste automatizado (`pytest`) · **navegador** = Chrome headless contra o backend real · **você** = depende de microfone, som ou Windows de verdade, que este ambiente não tem.

## 1. A v5 com todas as flags desligadas

| # | O que | Como | Resultado |
|---|---|---|---|
| 1 | Suíte completa (`pytest backend/tests`) | auto | ✅ 989 passaram, 25 pulados, 0 falhas |
| 2 | Página inicial carrega sem erro de JavaScript | navegador | ✅ 0 erros de página |
| 3 | Nada da v6 aparece: sem menu, sem `v6.css`, sem `data-v6` | navegador | ✅ |
| 4 | `Ctrl+K` continua focando o campo de comando da v5 | navegador | ✅ |
| 5 | Polling de `/health`, `/status`, `/metrics`, `/system/info`, `/network/info` | navegador | ✅ todas 200 |
| 6 | WebSocket `/ws/jarvis` conecta (barra mostra `WS: ONLINE`) | navegador | ✅ |
| 7 | Heartbeat do `app.js` não vira pergunta ao LLM | auto | ✅ `test_ws_heartbeat.py` |
| 8 | Chat e roteamento (rotas `/chat`, intents, orquestrador) | auto | ✅ testes da v5 sem alteração |
| 9 | Memória (`/memory/*`); `/memory/consolidate` → 501 | auto | ✅ |
| 10 | Lembrete do SO sem injeção de comando | auto | ✅ `test_reminder_action.py` |
| 11 | `actions/weather_report.py` com a mesma saída de antes | auto | ✅ comparado antes/depois |
| 12 | Push-to-talk (`POST /voice/command`) monta com `python-multipart` | auto | ✅ rota existe |
| 13 | Falar com o microfone e ouvir a resposta (TTS) | **você** | ⬜ |
| 14 | Palavra de ativação e modo headset | **você** | ⬜ |
| 15 | Instalar como PWA (manifest + service worker) | **você** | ⬜ arquivos servidos com 200 |

## 2. A v6 com todas as flags ligadas

| # | O que | Como | Resultado |
|---|---|---|---|
| 16 | As 12 páginas abrem sem erro (Tarefas, Lembretes, Hábitos, Timers, Copiados, Rotinas, Gravar tela, Meu PC, Globo, Escritório, Conexões, Configurações) | navegador | ✅ |
| 17 | Orb 3D no Início; cai para o 2D sem WebGL | navegador | ✅ |
| 18 | `Ctrl+K` lista páginas + comandos (40 itens) | navegador | ✅ |
| 19 | Tarefa criada por voz aparece na tela pelo WebSocket | navegador | ✅ |
| 20 | Timer: pausar, retomar, aviso + fala no fim | navegador | ✅ |
| 21 | Rotina com gatilho que colide com a v5 é recusada | navegador + auto | ✅ |
| 22 | Meu PC: limpeza só simula até confirmar; botão travado sem "entendi" | navegador | ✅ 92 arquivos simulados, nada apagado |
| 23 | Encerrar processo pela tela (um `sleep` de teste) + registro no log | navegador | ✅ |
| 24 | Processos do sistema aparecem como protegidos | navegador + auto | ✅ |
| 25 | Globo com dados reais: terremotos, satélites, clima; "sem chave" nas camadas que precisam | navegador | ✅ |
| 26 | Escritório: eventos do barramento acendem o agente certo; clique abre o painel | navegador | ✅ |
| 27 | Conexões: segredo nunca volta pela API; envio exige preview + aceite | navegador + auto | ✅ |
| 28 | Widget de clima com dados reais, troca de cidade, tooltip do gráfico | navegador | ✅ |
| 29 | `POST /api/actions/*` recusado sem token/cabeçalho | navegador + auto | ✅ 403 |
| 30 | Meu PC no **Windows**: registro (inicialização), `%TEMP%`, processos | **você** | ⬜ coberto por testes com o registro simulado |
| 31 | Gravação de tela com `ffmpeg` instalado | **você** | ⬜ sem ffmpeg aqui; o aviso de ausência foi conferido |
| 32 | Conexões com contas reais (Evolution API, Gmail, GitHub, Notion) | **você** | ⬜ coberto por testes com os serviços simulados |

## 3. v6-linux (v6 sobre a setup-linux): tela, internet, voz e modelo

| # | O que | Como | Resultado |
|---|---|---|---|
| 33 | Pergunta atual pesquisa na web: passos ao vivo, cards das fontes, citações [n] clicáveis | navegador + auto | ver relatório da entrega |
| 34 | Modelo diz "não tenho internet" → pesquisa e responde de novo (evento `reset`) | auto | ✅ `test_internet.py` |
| 35 | Leitura de página nunca abre rede local (127.0.0.1, 192.168.x, 169.254.x) | auto | ✅ |
| 36 | Resposta longa / fala cortada abre o painel de detalhes; Esc e ✕ fecham | navegador | ver relatório |
| 37 | Frases da v6 ("abrir o globo") abrem a página em vez de "abrir aplicativo" | navegador + auto | ✅ `test_v6_base.py` |
| 38 | Lembretes por voz continuam na Sexta-Feira da setup-linux (push no celular) | auto | ✅ |
| 39 | Escuta espera a frase terminar (pausa 1,1 s + continuação após conectivo) | auto + **você** | ✅ simulado; ⬜ microfone real |
| 40 | qwen3:8b sem modo "pensando", contexto único de 4096 (sem recarregar) | auto | ✅ |

## 4. VSCode e acesso de outra máquina

| # | O que | Como | Resultado |
|---|---|---|---|
| 41 | Extensão ativa, painel carrega (CSP), pergunta abre o painel e a resposta aparece | auto (VSCode real) | ✅ `vscode-extension/test/vscode` |
| 42 | Pela rede Tailscale: sem token 401; com token, pergunta cheia de código responde e não bane | auto + curl | ✅ `test_security_guardian.py` |
| 43 | Pergunta com bloco de código não pesquisa na internet; a mesma sem código pesquisa | auto + ao vivo | ✅ `test_internet.py` |
| 44 | "Conectar com o link de acesso" grava endereço e token (Keychain no Mac) | **você** | ⬜ caixa de entrada não automatizável |
| 45 | Mac na mesma conta Tailscale usando a extensão | **você** | ⬜ |

## Como repetir

```bash
# testes
pytest backend/tests
node --test vscode-extension/test/api.test.js

# v5 pura: deixe todas as FEATURE_* vazias/false no .env e suba como sempre
# v6 completa:
FEATURE_ORB=true FEATURE_PRODUCTIVITY=true FEATURE_PC_HEALTH=true FEATURE_GLOBE=true \
FEATURE_OFFICE3D=true FEATURE_CONNECTORS=true FEATURE_ACTIONS=true \
python -m uvicorn backend.main:app --port 8000
```
