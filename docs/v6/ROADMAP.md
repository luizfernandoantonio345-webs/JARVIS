# Sexta-Feira — Rota de melhorias

Data: 2026-12-11 · Branch `v6-linux`

Objetivo: a Sexta-Feira fica mais inteligente com o uso e depende cada vez menos de
qualquer IA de fora (Ollama, Claude ou outra).

## A ideia central: quatro camadas de inteligência própria

Para conversar livremente, ele sempre vai precisar de um modelo de linguagem.
O que dá para mudar é **quem** é esse modelo e **quanto** ele é preciso. A cada
semana, uma parte maior das respostas pode vir do que é dele: conhecimento
guardado, habilidades aprendidas e, por fim, um modelo com pesos próprios
rodando no PC.

| Camada | O que guarda | Quem responde | Status |
|---|---|---|---|
| **A. Caderno** | toda conversa: pergunta, caminho, resposta, origem e resultado | ninguém; é a matéria-prima das outras camadas | pronto |
| **B. Conhecimento** | respostas e fatos aprovados, buscáveis pelo sentido | a própria Sexta-Feira, sem modelo, quando a pergunta já foi respondida bem | pronto |
| **C. Habilidades** | frases que caíram no modelo, mas eram comandos, viram regras | a própria Sexta-Feira, em milissegundos | pronto |
| **D. Modelo próprio** | ajuste fino (LoRA) periódico de um modelo aberto com as conversas aprovadas | um modelo que é dele, local, sem internet | pronto (desligado nas respostas até superar o modelo atual) |

Cada pergunta respondida pelas camadas B e C é uma pergunta a menos que
depende de modelo. A camada D faz do modelo que sobra um modelo dele.

### A biblioteca e a prova das frases

- `backend/biblioteca/*.json`: mais de 300 perguntas de tecnologia (a stack do Senhor) com
  resposta conferida. Pergunta igual é respondida na hora, sem modelo; pergunta parecida
  leva o material para o modelo. O que o Senhor ensina vale mais, e "isso está errado" cala
  a resposta. É consulta: **não entra no treino da camada D**. `JARVIS_BIBLIOTECA=0` desliga.
- `backend/avaliacao/frases.json`: frases do dia a dia com a ação certa. O CI roda todas sem
  modelo e sem executar nada; frase que ela entender errado entra aqui e nunca mais volta.
  Para ver uma: `python -m avaliacao.frases "me lembra sexta às 9h"`.

### Quando o Claude for conectado: modo professor

- O Claude responde só o que as camadas B e C não resolvem. Cada resposta boa
  dele vai para o **Conhecimento** (camada B): da próxima vez, a mesma pergunta
  é respondida localmente, sem custo e sem internet.
- Cada registro do caderno guarda a **origem** (`regra`, `cache`,
  `ollama:<modelo>`, `claude:<modelo>`). **Atenção aos termos:** os termos de uso
  da Anthropic proíbem usar as respostas do Claude para treinar modelos de IA
  concorrentes. Por isso, por padrão, registros com origem `claude` **não**
  entram no ajuste fino da camada D. Eles ficam no Conhecimento, que é uso
  normal: guardar e consultar respostas. Antes de mudar isso, leia os termos
  vigentes.
- O que pode ir para o treino: as suas conversas e correções, respostas do
  modelo local que você aprovou (Qwen 2.5 tem licença Apache 2.0) e dados
  públicos com licença aberta.
- Pronto para conectar: o modelo padrão é `claude-opus-5-5` e a chamada usa o
  SDK oficial `anthropic`, com o modelo reserva do próprio servidor em caso de
  recusa. Para ligar, basta preencher `JARVIS_ANTHROPIC_API_KEY` no `.env`.

### Hardware (medido)

| Recurso | Capacidade |
|---|---|
| GPU | RTX 4050 Laptop, 6 GB |
| RAM | 30 GB |
| Disco livre | 356 GB |

Isso dá para ajuste fino QLoRA de um modelo de 1,5B a 3B com folga. Um de 7B
fica no limite. O treino roda de madrugada; a IA de conversa fica parada
enquanto ele roda.

## Fases

Cada item é um commit pequeno, atrás de flag, com testes, instalado só depois
de verificado.

### Fase 1 — parar de inventar e de errar comandos
1. ✅ **Caderno de experiências** (camada A): registro de toda conversa com
   caminho, origem e resultado. Falhas são marcadas sozinhas quando:
   - ele não entende;
   - ele recusa;
   - dá erro;
   - você repete a pergunta logo em seguida.

   Você também pode marcar por voz: "isso está errado" ou "boa resposta".
2. ✅ **Responder com dados ou dizer "não sei"**: perguntas sobre a rotina, a
   memória e o próprio sistema dele respondidas com dados reais. Ele ganha uma
   descrição verdadeira do que sabe fazer.
3. ✅ **Não ouvir a própria voz**: o que é ouvido por cima da fala dele é descartado, menos "Sexta-Feira, para".
4. ✅ **Limpar a memória**: 85 lembranças apagadas com confirmação (a senha do Modo Dono, testes e respostas ruins que voltavam como contexto).

### Fase 2 — arrumar a base
5. ✅ **Um só sistema de lembretes** (hoje há o da v5 e o da v6).
6. ✅ **Aviso quando o iPhone fica dias fora do Tailscale.**

### Fase 3 — rotina de estudos de verdade
7. ✅ **Lembrete com resposta**: "feito" ou "adiar 10 min", com registro do que
   foi estudado.
8. ✅ **Revisão das 21h30 com perguntas** sobre o tema da manhã. Os erros voltam
   nas revisões seguintes.

### Fase 4 — crescer sozinho
9. ✅ **Conhecimento** (camada B): respostas aprovadas viram respostas locais,
   sem modelo.
10. ✅ **Habilidades** (camada C): falhas repetidas do caderno viram regras novas
    de comando, propostas para você aprovar.
11. ✅ **Prova fixa** de perguntas (rotina, comandos, conversa, código) para medir
    cada mudança, inclusive troca de modelo.
12. ✅ **Modo professor** com o Claude, quando a chave for colocada.

### Fase 5 — modelo próprio
13. ✅ **Conjunto de treino** exportado do caderno: só registros aprovados e com
    origem permitida.
14. ✅ **Ajuste fino LoRA noturno** de um modelo aberto. O modelo novo só
    substitui o atual se passar na prova fixa (item 11).
