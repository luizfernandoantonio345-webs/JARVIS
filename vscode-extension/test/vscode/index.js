// Teste de integração: roda dentro de um VSCode de verdade, contra a Sexta-Feira real.
//   code --user-data-dir /tmp/x --extensionDevelopmentPath=vscode-extension \
//        --extensionTestsPath=vscode-extension/test/vscode
// Abre o painel, manda "que horas são" e confere o que a webview mostra.
'use strict';
const vscode = require('vscode');
const assert = require('assert');

const esperar = (ms) => new Promise((r) => setTimeout(r, ms));

async function ate(cond, ms, oQue) {
  const fim = Date.now() + ms;
  for (;;) {
    const v = await cond();
    if (v) return v;
    if (Date.now() > fim) throw new Error(`tempo esgotado esperando: ${oQue}`);
    await esperar(200);
  }
}

async function run() {
  const log = (s) => console.log(`[teste-jarvis] ${s}`);
  const ext = vscode.extensions.getExtension('luiz.jarvis-vscode');
  assert.ok(ext, 'extensão não encontrada');
  const { chat, status, checar } = await ext.activate();
  log('ativou');

  // comandos registrados
  const cmds = await vscode.commands.getCommands(true);
  for (const c of ['jarvis.perguntarSelecao', 'jarvis.novaConversa', 'jarvis.abrirInterface', 'jarvis.focar']) {
    assert.ok(cmds.includes(c), `comando ausente: ${c}`);
  }
  log('comandos ok');

  // barra de status
  await checar();
  assert.match(status.text, /circle-filled|warning/, `status inesperado: ${status.text} (${status.tooltip})`);
  log(`status: ${status.text} | ${String(status.tooltip).split('\n')[1]}`);

  // escuta o que a webview manda de volta
  const recebidas = [];
  const original = chat.receber.bind(chat);
  chat.receber = (m) => { recebidas.push(m); return original(m); };

  // pergunta antes de o painel existir: tem que abrir o painel e enviar sozinho
  await chat.perguntar('que horas são');
  await ate(() => recebidas.find((m) => m.tipo === 'pronto'), 20000, 'webview carregar o chat.js');
  log('webview carregou (CSP e script ok)');

  const diag = async () => {
    const n = recebidas.length;
    chat.postar({ tipo: 'diagnostico' });
    return ate(() => recebidas.slice(n).find((m) => m.tipo === 'diagnostico'), 5000, 'diagnóstico');
  };
  const tela = await ate(async () => {
    const d = await diag();
    return !d.ocupado && d.bolhas.length >= 2 ? d : null;
  }, 90000, 'resposta da Sexta-Feira na tela');

  const [u, j] = tela.bolhas.slice(-2);
  log(`usuário: ${u.texto}`);
  log(`jarvis:  ${j.texto}`);
  assert.match(u.classe, /usuario/);
  assert.strictEqual(u.texto, 'que horas são');
  assert.match(j.classe, /jarvis/);
  assert.doesNotMatch(j.classe, /erro/, `Sexta-Feira respondeu com erro: ${j.texto}`);
  assert.match(j.texto, /\d{1,2}h\d{2}|\d{1,2}:\d{2}/, 'resposta sem horário');

  // nova conversa limpa a tela
  await vscode.commands.executeCommand('jarvis.novaConversa');
  await esperar(300);
  assert.strictEqual((await diag()).bolhas.length, 0, 'nova conversa não limpou');
  log('nova conversa ok');
  log('TUDO OK');
}

module.exports = { run };
