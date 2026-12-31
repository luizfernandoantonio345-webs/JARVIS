<div align="center">

# Sexta-Feira

**Assistente pessoal em português que roda no seu próprio computador**

[![Testes](https://github.com/luizfernandoantonio345-webs/JARVIS/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/luizfernandoantonio345-webs/JARVIS/actions/workflows/test.yml)
[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12-blue?logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Ollama](https://img.shields.io/badge/Ollama-modelo_local-black?logo=ollama)](https://ollama.com)
[![Licença](https://img.shields.io/badge/Licen%C3%A7a-MIT-green)](LICENSE)

<img src="docs/v6/img/clima.jpg" alt="Tela principal da Sexta-Feira, com o orbe animado e os painéis de clima e sistema" width="100%">

<table>
<tr>
<td width="33%"><img src="docs/v6/img/escritorio.jpg" alt="Escritório 3D com a atividade de cada agente"><br><sub><b>Escritório</b>: o que cada agente está fazendo</sub></td>
<td width="33%"><img src="docs/v6/img/globo.jpg" alt="Globo 3D com camadas de dados públicos"><br><sub><b>Globo</b>: camadas de dados públicos</sub></td>
<td width="33%"><img src="docs/v6/img/meu-pc.jpg" alt="Página de saúde do computador"><br><sub><b>Meu PC</b>: saúde, processos e limpeza</sub></td>
</tr>
</table>

</div>

A Sexta-Feira conversa por voz ou texto, controla o computador e cuida de lembretes, e-mail, arquivos e projetos.
O modelo de linguagem roda na máquina, pelo [Ollama](https://ollama.com), e foi pensado para caber numa placa de 6 GB.
O backend é FastAPI; a tela é HTML, CSS e JavaScript, sem framework.

> O projeto se chamava JARVIS (e, por uns dias, Friday). O repositório, as variáveis `JARVIS_*` e o serviço mantêm o nome antigo por compatibilidade, e ela ainda atende pelos dois nomes.

## O que ela faz

| Área | Exemplos do que dizer |
|---|---|
| Computador e música | "abre o VS Code", "volume em 30%", "toca Coldplay", "desfaz" |
| Lembretes e rotinas | "me lembra do remédio às 22h", "todo dia útil às 8h, abre o VS Code e me diz a agenda" |
| E-mail e agenda | "resume meus e-mails de hoje", "o que eu tenho amanhã?" |
| Arquivos, memória e tela | "o que falta no projeto X?", "esquece que meu tênis é 42", "que erro é esse na tela?" |
| Estudo e trabalho | "grava essa aula", "faz uma entrevista comigo sobre Docker", "novo freela: site da Ana, 1500 reais" |
| Código | "como está o projeto X?", "roda os testes do X", "cria um script que renomeia fotos pela data" |
| Internet | "pesquisa a fundo sobre energia solar e me avisa", "compara o preço do SSD de 1 TB" |
| Casa | "acende a luz da sala" (pelo Home Assistant) |

Também funciona no celular pelo Tailscale, com a mesma conversa, e na barra lateral do [VS Code](vscode-extension/README.md).
Parte dos recursos depende de conta, chave ou aparelho seu. Pergunte **"o que falta configurar?"** e ela confere cada um e diz o passo.

## Como funciona

```mermaid
flowchart LR
    voz[Microfone] --> stt[Whisper local] --> chat
    tela[Navegador, celular, VS Code] --> chat[chat_service]
    chat --> regras{Regra resolve?}
    regras -- sim --> acao[Executa a ação]
    regras -- não --> extras[Extras: e-mail, agenda, casa...]
    extras -- não é com eles --> agir[Modelo local escolhe ferramentas]
    agir --> confere[Confere os argumentos com a frase]
    confere --> sim{Envia, apaga ou compra?}
    sim -- sim --> pergunta[Pede o seu sim] --> acao
    sim -- não --> acao
    acao --> resposta[Resposta feita do resultado real]
    agir -- só conversa --> resposta
    resposta --> tts[Voz e tela]
```

| Pasta | Conteúdo |
|---|---|
| `backend/services/` | conversa, ferramentas, memória, lembretes, pesquisa |
| `backend/extras/` | um arquivo por recurso; um que falha não derruba os outros |
| `backend/voice_v2/` | escuta e reconhecimento de fala |
| `backend/security/` | tokens por aparelho, detecção de ataque, bloqueio |
| `backend/routes/` | rotas HTTP; com ela rodando, a lista completa fica em `/docs` |
| `frontend/` | a interface |

## Instalar

Linux (feito para Ubuntu e Debian), Python 3.11 a 3.13:

```bash
git clone https://github.com/luizfernandoantonio345-webs/JARVIS.git
cd JARVIS
./scripts/instalar.sh
```

O script vê se há GPU NVIDIA, escolhe um modelo que caiba, cria o `.venv` e o `.env`, baixa o que falta e testa.
Tudo que usa `sudo` aparece na tela e espera a sua resposta. Pode rodar de novo sem medo: ele só completa o que falta.

```bash
./scripts/instalar.sh --so-verificar   # só mostra o que falta
./start.sh                             # inicia à mão, em http://localhost:8000
./scripts/atualizar.sh                 # atualiza; se a versão nova não subir, volta sozinho
```

Sem GPU funciona com um modelo menor e respostas mais lentas. No Windows existe o `start.bat`, mas a plataforma mantida é o Linux.
Acesso pelo celular, serviço, backup, Docker e solução de problemas: [guia de instalação](docs/DEPLOYMENT_GUIDE.md).
Todas as opções estão comentadas no [`.env.example`](.env.example).

## Testar

```bash
.venv/bin/python -m pip install -r backend/requirements-dev.txt
.venv/bin/python -m pytest
```

Os testes não usam rede, modelo nem o seu `.env`. No GitHub rodam em Linux e Windows, com Python 3.11 e 3.12.
Há também uma prova de perguntas fixas contra a Sexta-Feira rodando, corrigida por regras: `cd backend && ../.venv/bin/python -m avaliacao.prova`.

## Decisões de engenharia

- **Quem diz o que foi feito é a ferramenta, não o modelo.** Um modelo de 7B afirma "criei o lembrete" sem criar. A resposta sai do
  resultado da execução, e uma afirmação sem ferramenta por trás é refeita ou desmentida ([`agir.py`](backend/services/agir.py)).
- **Os argumentos são conferidos com a frase.** O modelo completa o que falta: "me lembra da conta de luz" virava "amanhã às 8h".
  Horário, dia e repetição que ninguém disse são recusados ([`fidelidade.py`](backend/services/fidelidade.py)).
- **Texto de fora não dá ordens.** Ordens escondidas em site, e-mail ou arquivo são retiradas por regra antes do modelo, e uma ação pedida
  depois de ler algo de fora exige confirmação ([`blindagem.py`](backend/services/blindagem.py)).
- **Regra antes de modelo.** Comando conhecido é resolvido por regra, na hora; a GPU fica para o que precisa de linguagem.
- **Admitir dúvida.** Em pergunta de fato, duas respostas curtas são comparadas; se divergem, ela pesquisa e cita a fonte ou diz que não sabe
  ([`duvida.py`](backend/extras/duvida.py)).
- **Ação desconhecida não é ação liberada.** No portão de risco, o que não está mapeado cai em risco médio e pede confirmação
  ([`safety_gate.py`](backend/core/safety_gate.py)).
- **Código gerado roda isolado.** Os testes do que ela programa rodam no bubblewrap, sem internet e sem ver a pasta pessoal
  ([`programador.py`](backend/services/programador.py)). No Ubuntu 24.04 ou mais novo, o bloqueio de rede exige o perfil de `scripts/isolamento_bwrap.sh`.

Decisões mais antigas estão em [docs/ADR](docs/ADR).

## O que sai do computador

Conversa, memória, arquivos e áudio são processados pelo modelo e pelo Whisper locais. Saem do PC:

- o texto que ela **fala**, porque a voz padrão (edge-tts) é um serviço da Microsoft; sem internet, uma voz Piper local assume, se instalada;
- o que ela **pesquisa** e os serviços que você ligar, como e-mail, Spotify e clima;
- uma pergunta ao Claude ou à OpenAI, só se você puser a chave; no modo padrão ela pede o "sim" antes e manda apenas a pergunta.

## Limites conhecidos

- Um modelo de 7B erra em raciocínio longo e em fatos. As conferências reduzem o estrago, não eliminam.
- Controle de janelas, volume e atalhos foi feito para o GNOME; em outro ambiente, parte não funciona.
- Só entende bem português.
- É feita para uma pessoa: não há contas separadas.
- A voz do dono ajuda a ignorar a TV e as visitas, mas não é senha.

## Como este projeto foi construído

**O código deste repositório foi escrito por agentes de IA, a partir das minhas especificações.** O que é meu é a arquitetura, as decisões de projeto, as especificações de cada parte, os critérios de aceite e a validação do que os agentes entregaram. Eu dirijo os agentes, reviso o que volta e recuso o que não atende.

Digo isso com clareza por dois motivos: quem lê merece o retrato correto, e especificar sistemas e dirigir agentes de código é justamente a habilidade que estou construindo.

## Licença

[MIT](LICENSE)
