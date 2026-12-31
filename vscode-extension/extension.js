'use strict';
const vscode = require('vscode');
const crypto = require('crypto');
const path = require('path');
const api = require('./jarvis-api');

const CHAVE_TOKEN = 'jarvis.token';
let segredos; // context.secrets: cofre de senhas do sistema (keyring)

function cfg() {
  const c = vscode.workspace.getConfiguration('jarvis');
  return {
    url: c.get('url', 'http://localhost:8000'),
    max: c.get('maxCaracteresSelecao', 6000),
  };
}

/** Endereço + token. O token vem do cofre; a configuração antiga em texto puro ainda vale. */
async function credenciais() {
  const c = vscode.workspace.getConfiguration('jarvis');
  const token = (segredos && await segredos.get(CHAVE_TOKEN)) || c.get('token', '');
  return { url: cfg().url, token };
}

function novaSessao() {
  return `vscode-${crypto.randomBytes(4).toString('hex')}`;
}

class ChatView {
  constructor(context) {
    this.context = context;
    this.view = undefined;
    this.sessao = context.workspaceState.get('jarvis.sessao') || novaSessao();
    this.pendentes = [];   // mensagens pedidas antes do painel abrir
    this.controle = undefined;
  }

  resolveWebviewView(view) {
    this.view = view;
    const media = vscode.Uri.joinPath(this.context.extensionUri, 'media');
    view.webview.options = { enableScripts: true, localResourceRoots: [media] };
    view.webview.html = this.html(view.webview, media);
    view.webview.onDidReceiveMessage((m) => this.receber(m));
    view.onDidDispose(() => { this.view = undefined; });
  }

  async receber(m) {
    if (m.tipo === 'pronto') {
      const fila = this.pendentes.splice(0);
      for (const texto of fila) this.enviar(texto);
    } else if (m.tipo === 'enviar') {
      this.enviar(m.texto, true);
    } else if (m.tipo === 'parar') {
      if (this.controle) this.controle.abort();
    } else if (m.tipo === 'abrirInterface') {
      vscode.commands.executeCommand('jarvis.abrirInterface');
    }
  }

  postar(m) {
    if (this.view) this.view.webview.postMessage(m);
  }

  /** Pergunta vinda de um comando (ex.: seleção); abre o painel se preciso. */
  async perguntar(texto) {
    if (!this.view) {
      this.pendentes.push(texto);
      await vscode.commands.executeCommand('jarvis.chat.focus');
      return;
    }
    this.view.show(true);
    this.enviar(texto);
  }

  /** jaNaTela=true quando o usuário digitou no próprio painel (a bolha já existe). */
  async enviar(texto, jaNaTela = false) {
    if (this.controle) this.controle.abort();
    const controle = new AbortController();
    this.controle = controle;
    if (!jaNaTela) this.postar({ tipo: 'usuario', texto });
    this.postar({ tipo: 'inicio' });
    const { url, token } = await credenciais();
    try {
      await api.conversar({
        url, token, mensagem: texto, sessao: this.sessao, sinal: controle.signal,
        aoEvento: (ev) => this.postar({ tipo: 'evento', ev }),
      });
    } catch (e) {
      if (e.name !== 'AbortError') {
        const msg = e.cause && e.cause.code === 'ECONNREFUSED'
          ? `a Sexta-Feira não está respondendo em ${url}. Veja com: systemctl --user status jarvis`
          : e.message;
        this.postar({ tipo: 'evento', ev: { type: 'error', detail: msg } });
      }
    } finally {
      if (this.controle === controle) this.controle = undefined;
      this.postar({ tipo: 'fim' });
    }
  }

  novaConversa() {
    if (this.controle) this.controle.abort();
    this.sessao = novaSessao();
    this.context.workspaceState.update('jarvis.sessao', this.sessao);
    this.postar({ tipo: 'limpar' });
  }

  html(webview, media) {
    const nonce = crypto.randomBytes(16).toString('base64');
    const css = webview.asWebviewUri(vscode.Uri.joinPath(media, 'chat.css'));
    const js = webview.asWebviewUri(vscode.Uri.joinPath(media, 'chat.js'));
    return `<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}';">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="stylesheet" href="${css}">
<title>Sexta-Feira</title>
</head>
<body>
<div id="mensagens" aria-live="polite">
  <div class="vazio" id="vazio">
    <p><strong>Sexta-Feira</strong> às ordens, senhor.</p>
    <p>Pergunte aqui, ou selecione um trecho de código e aperte <kbd>Ctrl+Alt+J</kbd>
    (ou botão direito › <em>Perguntar à Sexta-Feira sobre a seleção</em>).</p>
    <p>Diga "boa resposta" ou "isso está errado" para ensinar a Sexta-Feira, como na interface.</p>
  </div>
</div>
<div id="passo" hidden></div>
<form id="form">
  <textarea id="entrada" rows="3" placeholder="Fale com a Sexta-Feira… (Enter envia, Shift+Enter quebra linha)"></textarea>
  <div class="acoes">
    <button type="button" id="parar" class="secundario" hidden>Parar</button>
    <button type="submit" id="enviar">Enviar</button>
  </div>
</form>
<script nonce="${nonce}" src="${js}"></script>
</body>
</html>`;
  }
}

function activate(context) {
  segredos = context.secrets;
  const chat = new ChatView(context);
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider('jarvis.chat', chat, {
      webviewOptions: { retainContextWhenHidden: true },
    }),
  );

  // ── barra de status: a Sexta-Feira está no ar? ───────────────────────────────
  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  status.command = 'jarvis.focar';
  status.text = '$(sync~spin) Sexta-Feira';
  status.show();
  context.subscriptions.push(status);

  let ultimoOk;
  async function checar() {
    const { url, token } = await credenciais();
    const s = await api.saude(url, token);
    if (s.ok) {
      status.text = s.degradado ? '$(warning) Sexta-Feira' : '$(circle-filled) Sexta-Feira';
      status.tooltip = `Sexta-Feira no ar em ${api.base(url)}\nModelo: ${s.modelo || '?'}${s.degradado ? '\nAlgum serviço degradado' : ''}\nClique para abrir o chat`;
      status.backgroundColor = s.degradado
        ? new vscode.ThemeColor('statusBarItem.warningBackground') : undefined;
    } else {
      status.text = '$(debug-disconnect) Sexta-Feira';
      status.tooltip = `Sexta-Feira ${s.erro} em ${api.base(url)}\nVeja: systemctl --user status jarvis`;
      status.backgroundColor = new vscode.ThemeColor('statusBarItem.errorBackground');
    }
    if (ultimoOk === true && !s.ok) {
      vscode.window.showWarningMessage(`Sexta-Feira saiu do ar (${s.erro}).`);
    }
    ultimoOk = s.ok;
  }
  checar();
  const timer = setInterval(checar, 30000);
  context.subscriptions.push({ dispose: () => clearInterval(timer) });
  context.subscriptions.push(vscode.workspace.onDidChangeConfiguration((e) => {
    if (e.affectsConfiguration('jarvis')) checar();
  }));

  // ── comandos ─────────────────────────────────────────────────────────────
  context.subscriptions.push(
    vscode.commands.registerCommand('jarvis.focar', () =>
      vscode.commands.executeCommand('jarvis.chat.focus')),

    vscode.commands.registerCommand('jarvis.novaConversa', () => chat.novaConversa()),

    vscode.commands.registerCommand('jarvis.definirToken', async () => {
      const valor = await vscode.window.showInputBox({
        title: 'Conectar à Sexta-Feira',
        prompt: 'Cole o link de acesso gerado por scripts/seguranca.py (https://…/?auth=…) ou só o token. Vazio apaga o token.',
        password: true,
        ignoreFocusOut: true,
      });
      if (valor === undefined) return;
      const { url, token } = api.lerLinkDeAcesso(valor);
      if (url) {
        await vscode.workspace.getConfiguration('jarvis').update('url', url, vscode.ConfigurationTarget.Global);
      }
      if (token) {
        await context.secrets.store(CHAVE_TOKEN, token);
        const s = await api.saude(url || cfg().url, token);
        vscode.window.showInformationMessage(
          `Token guardado no cofre de senhas${url ? ` e endereço definido (${url})` : ''}. ` +
          (s.ok ? 'Sexta-Feira respondeu.' : `Mas a Sexta-Feira não respondeu (${s.erro}): o Tailscale está ligado aqui?`));
      } else {
        await context.secrets.delete(CHAVE_TOKEN);
        vscode.window.showInformationMessage('Token da Sexta-Feira apagado.');
      }
      checar();
    }),

    vscode.commands.registerCommand('jarvis.abrirInterface', () =>
      vscode.commands.executeCommand('simpleBrowser.show', api.base(cfg().url))),

    vscode.commands.registerCommand('jarvis.perguntarSelecao', async () => {
      const ed = vscode.window.activeTextEditor;
      if (!ed || ed.selection.isEmpty) {
        vscode.window.showInformationMessage('Selecione um trecho de código primeiro.');
        return;
      }
      const pergunta = await vscode.window.showInputBox({
        title: 'Perguntar à Sexta-Feira sobre a seleção',
        value: 'Explique este código',
        valueSelection: [0, 'Explique este código'.length],
        prompt: 'Ex.: "Tem algum bug aqui?", "Como eu testo isso?", "Explique este código"',
      });
      if (!pergunta) return;
      const sel = ed.selection;
      const doc = ed.document;
      const pasta = vscode.workspace.getWorkspaceFolder(doc.uri);
      const arquivo = pasta ? path.relative(pasta.uri.fsPath, doc.uri.fsPath) : path.basename(doc.fileName);
      const texto = api.perguntaSobreTrecho({
        pergunta,
        arquivo,
        linguagem: doc.languageId,
        linhaIni: sel.start.line + 1,
        linhaFim: sel.end.line + 1,
        codigo: doc.getText(sel),
        max: cfg().max,
      });
      await chat.perguntar(texto);
    }),
  );

  // usado pelo teste de integração (test/vscode): não é API pública
  return { chat, status, checar };
}

function deactivate() {}

module.exports = { activate, deactivate };
