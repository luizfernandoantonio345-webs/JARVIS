# Sexta-Feira v6 — CHANGELOG

Branch `features-v6`, a partir da tag `v5-estavel`. Tudo da v6 fica atrás de uma feature flag **desligada por padrão**: com todas desligadas o app é a v5 (conferido no navegador: sem menu novo, sem CSS novo, `Ctrl+K` continua no campo da v5).

Análise inicial: [ANALISE.md](ANALISE.md) · Checklist de regressão: [REGRESSAO.md](REGRESSAO.md)

## Correções da v5 (pré-requisito, antes de qualquer feature)

| Commit | O quê |
|---|---|
| `9465849` | `app.js` abortava na linha 199 (`codeEl` nulo) e a interface inteira ficava parada |
| `6ff27f9` | API e WebSocket usam a origem que serviu a página (funciona fora de `localhost`) |
| `ef17a4f` | CSP libera o microfone da própria página e o Mermaid do CDN |
| `152d6d7` | `manifest.json` e service worker que o HTML pedia e não existiam |
| `01056ca` | `python-multipart==0.0.20` no requirements: sem ele o router `/voice` não montava |
| `19161fa` | `/memory/consolidate` responde 501 em vez de quebrar com 500 (`MemoryLifecycle` não existe) |
| `95594c1` | **Segurança:** lembretes do SO sem injeção de comando (`shell=True` com texto do usuário) |
| `543d7e3` | Dois arquivos convertidos de cp1252 para UTF-8 (impediam o mypy) |
| `cbf8828` | Heartbeat do `app.js` não vira mais pergunta ao LLM |
| `bc9347d` | Roteamento do orquestrador sai do event loop (travava o servidor) |
| `9a27ccf` | CSP permite o áudio silencioso do suporte a headset |

## Base da v6

- `0f7e9d8` **Feature flags** (`FEATURE_X` ou `JARVIS_FEATURE_X`) e `GET /api/features`; módulos montados só com a flag ligada (`features/mount.py`); `/ws/v6` com tópicos; cliente HTTP único para APIs externas (timeout 5 s, 1 retry curto, cache com TTL, falha silenciosa); SQLite próprio da v6 (`data/v6.db`); log de ações (`v6_action_log`).
- `a69ba32` Atividade dos agentes publicada no **event bus existente** (`agent.activity`), base do escritório 3D.
- `341cd2e` three.js 0.187.0, globe.gl 2.46.2 e satellite.js 7.2.0 **vendorizados** como ES modules locais (a CSP não permite CDN). Regerar com `frontend/vendor/build-vendor.sh`.
- `03d8e24` **Command Center:** menu lateral, busca global `Ctrl+K` (páginas + comandos), páginas carregadas sob demanda com `import()`.

## Fases

| Fase | Commit | Flag | O que entrou |
|---|---|---|---|
| 1 | `acd6191` | `FEATURE_ORB` | Orb 3D com ~8 mil partículas reagindo ao estado (ouvindo, pensando, falando) e ao volume da voz. Pausa com a aba oculta; cai para o orb 2D da v5 sem WebGL. |
| 2 | `83855da` | `FEATURE_PRODUCTIVITY` | Tarefas, lembretes, hábitos com sequência, timers/pomodoro, histórico de copiados (com pausa), rotinas com gatilho de voz, gravação de tela (ffmpeg). |
| 3 | `6a1634b` | `FEATURE_PC_HEALTH` | Meu PC: nota de saúde 0–100 com motivos, CPU/RAM/disco/rede ao vivo, processos, limpeza de temporários, programas da inicialização. Linux e Windows (macOS só leitura). |
| 4 | `9fc919d` | `FEATURE_GLOBE` | Globo 3D (fallback 2D): terremotos (USGS), incêndios (FIRMS), desastres (GDACS), voos (OpenSky), satélites (CelesTrak), clima de 42 capitais, rádios, lugares próximos (OSM), fotos de rua, webcams, busca de lugar e CEP. |
| 5 | `fb4a519` | `FEATURE_OFFICE3D` | Escritório 3D: um agente por mesa, descobertos do registro e do barramento; estados ao vivo (pensando, trabalhando, aguardando você, reunião, erro); painel por agente; fallback 2D. |
| — | `263a6e1` | — | Refatoração: `hub.run_sync` e o diálogo de confirmação passam a ser compartilhados. |
| 6 | `a327ebc` | `FEATURE_CONNECTORS` | Conexões: WhatsApp (Evolution API), e-mail IMAP/SMTP, GitHub, Notion, pasta do PC, Context7, servidor MCP por HTTP. Credenciais cifradas. |
| 7 | `40ccb9c` | `FEATURE_ACTIONS` | `POST /api/actions/{nome}` para Stream Deck, hotkey e celular; widget de clima no Início (Open-Meteo) com gráfico das próximas 24 h. |

## Segurança e privacidade (o que vale em todas as fases)

- **Ações no sistema** (apagar temporários, encerrar processo, desativar inicialização): sempre simulação primeiro mostrando exatamente o que será feito; o botão só libera com a caixa "entendi" marcada; token de uso único com validade; cabeçalho `X-Jarvis-Confirm` (força preflight de CORS, então outro site aberto no navegador não dispara nada); sem autenticação configurada, só a partir deste PC; tudo registrado no log.
  - Limpeza: só arquivos comuns, do seu usuário, sem uso há 24 h, dentro de pastas temporárias conhecidas; revalida tudo na hora de apagar; protege as pastas do banco e das gravações.
  - Processos essenciais do sistema e a própria Sexta-Feira aparecem como "protegido" e não podem ser encerrados.
  - Inicialização: HKLM (todos os usuários) é só leitura; no Linux, desativar = `Hidden=true` no autostart do usuário.
  - Por voz, "limpar o PC" só simula.
- **Conexões:** segredos cifrados com o Fernet de `core/encryption.py`; a chave vem de `JARVIS_ENCRYPTION_KEY` ou de `data/v6-secret.key` (modo 600, fora do git). Segredo nunca volta pela API, log ou ferramenta; mensagens de erro passam por limpeza. **Enviar** (WhatsApp, e-mail, ferramenta MCP) só depois de preview + confirmação; o agente só cria **rascunho**. A pasta conectada é só leitura e presa à raiz (sem `../` nem link para fora). Ler e-mail/arquivos sem autenticação configurada: só deste PC.
- **Globo:** só dados públicos e agregados. Incêndios agregados em grade de 0,5°; voos sem o identificador da aeronave e só com callsign de companhia aérea (voos particulares não mostram identificação); sem rastrear pessoas. Nominatim com 1 requisição/s; caches respeitam os limites de cada fonte.
- **APIs externas:** sempre pelo backend, nunca pelo navegador; chaves só no `.env`.

## Comandos de voz novos (nenhum colide com a v5)

O teste `test_todo_exemplo_casa_com_o_proprio_comando` confere cada exemplo contra os gatilhos do `app.js`, e `test_v6_base` falha se alguém acrescentar um gatilho à v5 sem atualizar a lista reservada.

| Flag | Comando | Exemplos | Colide com a v5? |
|---|---|---|---|
| `connectors` | `conexoes_abrir` | “abrir as conexões” | NÃO |
| `connectors` | `conexoes_email` | “tenho e-mails novos?” · “meus e-mails não lidos” | NÃO |
| `connectors` | `conexoes_github` | “minhas notificações do github” · “tenho notificação no github” | NÃO |
| `globe` | `globo_abrir` | “abrir o globo” | NÃO |
| `globe` | `globo_cep` | “mostrar cep 01001-000” | NÃO |
| `globe` | `globo_disasters` | “mostrar desastres” | NÃO |
| `globe` | `globo_fires` | “mostrar queimadas” | NÃO |
| `globe` | `globo_flights` | “mostrar os voos” | NÃO |
| `globe` | `globo_lugar` | “mostrar no globo Lisboa” · “onde fica Petra no globo” | NÃO |
| `globe` | `globo_radio` | “mostrar rádios do mundo” | NÃO |
| `globe` | `globo_satellites` | “mostrar satélites” | NÃO |
| `globe` | `globo_terremotos` | “mostra terremotos acima de 5” · “mostrar terremotos da semana” | NÃO |
| `globe` | `globo_weather` | “mostrar o clima no mundo” | NÃO |
| `office3d` | `escritorio_status` | “o que os agentes estão fazendo?” · “abrir o escritório” | NÃO |
| `pc_health` | `pc_limpar` | “limpar arquivos temporários” · “limpa o PC” | NÃO |
| `pc_health` | `pc_status` | “como está meu PC?” · “saúde do computador” · “o pc está lento” | NÃO |
| `pc_health` | `pc_top` | “o que está pesando o PC?” · “quais programas estão consumindo mais” | NÃO |
| `productivity` | `gravar_iniciar` | “comecar gravacao de tela” · “gravar a tela” | NÃO |
| `productivity` | `gravar_parar` | “parar gravacao” · “encerrar a gravacao de tela” | NÃO |
| `productivity` | `habito_marcar` | “marcar habito leitura” · “fiz o habito academia” | NÃO |
| `productivity` | `lembrete_as` | “me lembra de pagar o boleto as 15h” · “me lembre de treinar amanha as 7:30” | NÃO |
| `productivity` | `lembrete_em` | “me lembra de beber agua em 30 minutos” · “me lembre de ligar pro joao daqui a 2 horas” | NÃO |
| `productivity` | `pomodoro` | “comecar pomodoro” · “iniciar pomodoro” | NÃO |
| `productivity` | `rotina_rodar` | “executar rotina modo foco” | NÃO |
| `productivity` | `tarefa_add` | “adicionar tarefa comprar pao” · “nova tarefa revisar o contrato” | NÃO |
| `productivity` | `tarefa_listar` | “quais sao minhas tarefas” · “o que eu tenho pra fazer” | NÃO |
| `productivity` | `timer_cancelar` | “cancelar timer” · “parar pomodoro” | NÃO |
| `productivity` | `timer_iniciar` | “iniciar timer de 5 minutos” · “timer de dez minutos para o cafe” | NÃO |
| `productivity` | `timer_quanto_falta` | “quanto falta no timer” | NÃO |

17 gatilhos reservados da v5 conferidos.

## Ferramentas novas para os agentes

Registradas no `core/tool_registry` existente. As de leitura são `read_only`; nenhuma apaga nem envia nada.

`todo_add` `todo_list` `todo_complete` `reminder_add` `reminder_list` `habit_check` `habit_list` `timer_start` `timer_list` `clipboard_search` `routine_list` `routine_run` `screen_record` · `pc_health` `pc_top_processes` `pc_cleanup_preview` `pc_startup_apps` · `globe_layer` `geocode_place` · `agents_status` · `connection_list` `connection_read` `connection_draft`

## Dependências adicionadas

| Onde | Pacote | Versão | Por quê |
|---|---|---|---|
| `backend/requirements.txt` | `python-multipart` | `0.0.20` | o router `/voice` da v5 precisava e não montava |
| `frontend/vendor` (só build) | `three` | `0.187.0` | orb 3D e escritório 3D |
| | `globe.gl` | `2.46.2` | globo |
| | `satellite.js` | `7.2.0` | posição dos satélites a partir do TLE |
| | `esbuild` | `0.28.2` | empacota os três acima em ES modules locais |

Nada novo em Python além disso: `psutil`, `httpx`, `cryptography` e `fastapi` já estavam no projeto. `ffmpeg` é opcional (só a gravação de tela usa; sem ele a tela avisa).

## Tamanho do bundle

Nada de 3D no carregamento inicial. Com **todas as flags desligadas**, o navegador baixa só `boot.js` + `api.js` + `events.js` (**~6 KB gzip**), pergunta `/api/features` e para.

| Arquivo | Quando carrega | Bruto | gzip |
|---|---|---|---|
| `v6/boot.js` + `api.js` + `events.js` | sempre | 15,9 KB | 6,0 KB |
| `v6/v6.css` | alguma flag ligada | 11,1 KB | 2,9 KB |
| `v6/orb3d.js` | `FEATURE_ORB` | 10,7 KB | 4,3 KB |
| `vendor/modules/chunk-*.js` (three.js) | orb ou escritório | 773 KB | 196 KB |
| `vendor/modules/globe.js` | ao abrir o Globo | 1,47 MB | 442 KB |
| `v6/pages/productivity.js` | ao abrir a página | 26,5 KB | 7,4 KB |
| `v6/pages/globe.js` | ao abrir a página | 20,9 KB | 7,5 KB |
| `v6/pages/pc.js` | ao abrir a página | 16,4 KB | 4,9 KB |
| `v6/pages/office.js` | ao abrir a página | 16,0 KB | 5,6 KB |
| `v6/pages/connections.js` | ao abrir a página | 12,4 KB | 4,2 KB |
| `v6/widgets/weather.js` | `FEATURE_ACTIONS` | 7,0 KB | 2,7 KB |

## Mudanças em arquivos existentes da v5

14 arquivos, +258/−49 linhas, cada uma justificada no commit: as correções acima; `config.py` (as flags); `main.py` (monta a v6 com um `try`: se a v6 falhar, a v5 sobe igual); `core/event_bus.py` (`emit_threadsafe`, para os agentes que rodam em thread); `core/agent_loop.py` e `agents/*` (emitem `agent.activity`); `routes/chat.py` (comandos de voz da v6 interceptados antes do LLM, só com flag ligada); `actions/weather_report.py` (tabela de códigos do tempo reaproveitada, saída idêntica); `index.html` (+2 linhas: o `<script>` da v6); `app.js` (correções B1 e de origem).

## Testes

- `pytest backend/tests`: **989 passaram, 25 pulados, 0 falhas**. A branch acrescenta 192 testes (`test_v6_*.py`, `test_reminder_action.py`, `test_ws_heartbeat.py`); os testes que já existiam na v5 continuam passando sem alteração, exceto `test_memory.py`, que ganhou o caso do 501.
- `mypy` em todos os pacotes da v6 (51 arquivos): sem erros. `flake8 --max-line-length 120`: limpo.
- No navegador (Chrome headless): cada página com todas as flags ligadas, sem erro de página; com todas desligadas, comportamento da v5.

## VSCode, acesso de outra máquina e privacidade (branch `vscode-extensao`)

| Commit | O quê |
|---|---|
| `3736632` | **Segurança:** nas rotas de conversa (`/chat`, `/chat/stream`, `/chat/process`), com token válido, o corpo não passa pela busca de padrões de ataque. Antes, qualquer trecho de código (crase, `SELECT ... FROM`, `rm -rf`, `../`, `<script>`) virava injeção CRITICAL e banía o aparelho do próprio dono. Sem token continua 401; limite, armadilhas, scanner e path traversal na URL valem igual; as demais rotas seguem com a busca. |
| `9b4c739` | **Extensão do VSCode** (`vscode-extension/`): chat na barra lateral pelo `/chat/stream`, `Ctrl+Alt+J` pergunta sobre a seleção, barra de status com o estado e o modelo. `empacotar.py` gera o `.vsix` sem npm; teste de integração roda dentro de um VSCode real contra a Sexta-Feira. |
| `612040b` | **Privacidade:** texto com bloco de código nunca vai para o buscador (travado em `precisa_internet`, `pesquisar`, `buscar` e no passo da tela). `seguranca.py --help` mostra a ajuda em vez de criar um token chamado `--help`. |
| `8097726` | Extensão 0.3.0: **Sexta-Feira: Conectar com o link de acesso** aceita o link do `seguranca.py`; endereço nas configurações, token no cofre de senhas do sistema (Keychain no Mac). |

Testes: `backend/tests` inteiro passando (~1800), 302 de segurança (5 novos), 36 de internet (2 novos), 6 da extensão em Node e o teste de integração no VSCode (local e pelo Tailscale com token).

## Problemas conhecidos (não introduzidos pela v6)

- `GET /security/guardian` responde 500 quando `JARVIS_SECRET_KEY` não está definida (o Guardian só é iniciado com ela). Arquivo da v5 não tocado.
- `favicon.ico` 404.
- Os demais itens não bloqueantes da [análise](ANALISE.md#problemas-não-bloqueantes-registrar-corrigir-quando-tocar-no-arquivo) continuam como estavam.
