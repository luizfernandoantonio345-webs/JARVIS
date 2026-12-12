# JARVIS no VSCode

Extensão local (não está na loja) que põe o chat do JARVIS na barra lateral do VSCode.

- **Chat na barra lateral**: ícone do JARVIS na barra de atividades. Usa a mesma rota da
  interface (`/chat/stream`), então memória, caderno, "boa resposta" / "isso está errado"
  e atalhos ensinados funcionam igual.
- **Perguntar sobre a seleção**: selecione código e aperte `Ctrl+Alt+J` (ou botão direito ›
  *Perguntar ao JARVIS sobre a seleção*). Vai o arquivo, as linhas e o trecho.
- **Barra de status**: mostra se o JARVIS está no ar e qual modelo está ativo; avisa quando cai.
- `Ctrl+Alt+J` sem seleção abre o chat. Os botões no topo do painel começam uma conversa nova
  e abrem a interface completa numa aba do editor.

## Instalar / atualizar

```bash
python3 vscode-extension/empacotar.py      # gera jarvis-vscode-<versão>.vsix (sem npm)
code --install-extension vscode-extension/jarvis-vscode-*.vsix
```

Ao mudar o código, suba `version` no `package.json` antes de empacotar de novo.

Depois: `Ctrl+Shift+P` › **Developer: Reload Window**.

## Configurações

| Chave | Padrão | Para quê |
| ----- | ------ | -------- |
| `jarvis.url` | `http://localhost:8000` | Endereço do JARVIS |
| `jarvis.token` | vazio | Só quando o JARVIS está em outra máquina (com `JARVIS_SECRET_KEY`) |
| `jarvis.maxCaracteresSelecao` | `6000` | Corta trechos grandes (o modelo de 7B se perde) |

## Testes

```bash
node --test vscode-extension/test/api.test.js    # cliente da API, servidor falso

# integração: abre um VSCode isolado, manda "que horas são" ao JARVIS real
# e confere o que o painel mostra (o JARVIS precisa estar no ar)
code --wait --user-data-dir /tmp/jarvis-vsc --extensions-dir /tmp/jarvis-vsc-ext \
  --extensionDevelopmentPath=$PWD/vscode-extension \
  --extensionTestsPath=$PWD/vscode-extension/test/vscode
grep -rh teste-jarvis /tmp/jarvis-vsc/logs | tail
```
