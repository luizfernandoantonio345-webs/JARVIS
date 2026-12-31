# Sexta-Feira no VSCode

Extensão local (não está na loja) que põe o chat da Sexta-Feira na barra lateral do VSCode.

- **Chat na barra lateral**: ícone da Sexta-Feira na barra de atividades. Usa a mesma rota da
  interface (`/chat/stream`), então memória, caderno, "boa resposta" / "isso está errado"
  e atalhos ensinados funcionam igual.
- **Perguntar sobre a seleção**: selecione código e aperte `Ctrl+Alt+J` (no Mac, `Control+Option+J`) (ou botão direito ›
  *Perguntar à Sexta-Feira sobre a seleção*). Vai o arquivo, as linhas e o trecho.
- **Barra de status**: mostra se a Sexta-Feira está no ar e qual modelo está ativo; avisa quando cai.
- `Ctrl+Alt+J` sem seleção abre o chat. Os botões no topo do painel começam uma conversa nova
  e abrem a interface completa numa aba do editor.

## Instalar / atualizar

```bash
python3 vscode-extension/empacotar.py      # gera jarvis-vscode-<versão>.vsix (sem npm)
code --install-extension vscode-extension/jarvis-vscode-*.vsix
```

Ao mudar o código, suba `version` no `package.json` antes de empacotar de novo.

Depois: `Ctrl+Shift+P` › **Developer: Reload Window**.

## Usar em outra máquina (pelo Tailscale)

1. Na outra máquina: Tailscale instalado e logado na mesma conta.
2. No PC da Sexta-Feira: `.venv/bin/python scripts/seguranca.py <nome-da-maquina>`. O link de acesso
   fica em `~/.config/jarvis/tokens/<nome-da-maquina>.txt` (só você lê).
3. Na outra máquina: `code --install-extension jarvis-vscode-<versão>.vsix` e
   `Ctrl+Shift+P` › **Sexta-Feira: Conectar com o link de acesso**, colando o link. O endereço vai para
   as configurações e o token para o cofre de senhas do sistema (nunca para o `settings.json`).
4. Para cortar o acesso: `.venv/bin/python scripts/seguranca.py --revogar <nome-da-maquina>`.

Privacidade: o acesso é só pela sua rede Tailscale (criptografado, sem Funnel), nenhuma chave de
IA na nuvem está configurada, e pergunta com bloco de código nunca vai para a pesquisa na internet.

## Configurações

| Chave | Padrão | Para quê |
| ----- | ------ | -------- |
| `jarvis.url` | `http://localhost:8000` | Endereço da Sexta-Feira |
| `jarvis.token` | vazio | Obsoleto (texto puro). Use **Sexta-Feira: Conectar com o link de acesso**, que guarda no cofre |
| `jarvis.maxCaracteresSelecao` | `6000` | Corta trechos grandes (o modelo de 7B se perde) |

## Testes

```bash
node --test vscode-extension/test/api.test.js    # cliente da API, servidor falso

# integração: abre um VSCode isolado, manda "que horas são" à Sexta-Feira real
# e confere o que o painel mostra (a Sexta-Feira precisa estar no ar)
code --wait --user-data-dir /tmp/jarvis-vsc --extensions-dir /tmp/jarvis-vsc-ext \
  --extensionDevelopmentPath=$PWD/vscode-extension \
  --extensionTestsPath=$PWD/vscode-extension/test/vscode
grep -rh teste-jarvis /tmp/jarvis-vsc/logs | tail
```
