// Teste de ponta a ponta da interface da Sexta-Feira (docs/v6/ROADMAP.md, item 11).
//
// Abre todas as abas do menu, cria/conclui/apaga itens "teste-e2e" em Tarefas,
// Lembretes, Habitos e Timers (e apaga o que criou), e conversa digitando como
// uma pessoa. A sessao "prova-e2e-ui" nao grava memoria nem caderno.
//
// Uso (precisa do Chrome e do pacote playwright-core):
//   npm i --no-save playwright-core   (CHROME=caminho troca o navegador)
//   node backend/avaliacao/interface_e2e.mjs http://localhost:8000 /tmp/saida-e2e
import { chromium } from 'playwright-core';
const BASE = process.argv[2] || 'http://localhost:8000';
const OUT = process.argv[3] || '.';
await import('node:fs').then((fs) => fs.mkdirSync(OUT, { recursive: true }));
const res = []; const erros = [];
const ok = (nome, passou, det = '') => { res.push({ nome, passou, det }); console.log(`${passou ? 'ok ' : 'XX '} ${nome}${det ? '  ' + det : ''}`); };
const browser = await chromium.launch({ executablePath: process.env.CHROME || (process.platform === 'win32' ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : '/usr/bin/google-chrome'), headless: true,
  args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] });
const ctx = await browser.newContext({ viewport: { width: 1600, height: 950 } });
const page = await ctx.newPage();
page.on('dialog', (d) => (/teste-e2e/.test(d.message()) ? d.accept() : d.dismiss()));
page.on('pageerror', (e) => erros.push('pageerror: ' + e.message));
page.on('console', (m) => { if (m.type() === 'error') erros.push('console: ' + m.text().slice(0, 200)); });
page.on('response', (r) => { if (r.status() >= 500) erros.push(`HTTP ${r.status()} ${r.url()}`); });
await page.addInitScript(() => { try { sessionStorage.setItem('jarvis_intro', '1'); localStorage.setItem('jarvis_session', 'prova-e2e-ui'); } catch (_) {} });
await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
await page.waitForSelector('#v6-nav a[data-page]', { timeout: 30000, state: 'attached' });
const abas = await page.$$eval('#v6-nav a[data-page]', (as) => as.map((a) => [a.dataset.page, a.textContent.trim()]));
ok('menu lateral carregou', abas.length >= 5, `${abas.length} abas: ${abas.map((a) => a[0]).join(', ')}`);

// ── abrir cada aba ───────────────────────────────────────────────────────────
for (const [id] of abas) {
  const antes = erros.length;
  await page.evaluate((i) => { location.hash = '#/' + i; }, id);
  if (['home', 'chat', 'memory'].includes(id)) {
    await page.waitForTimeout(1200);
    ok(`aba ${id}`, erros.length === antes, erros.slice(antes).join(' | '));
    if (id === 'memory') await page.keyboard.press('Escape');
    continue;
  }
  try {
    await page.waitForFunction(() => { const b = document.getElementById('v6-page-body'); return b && !/Carregando…/.test(b.textContent) && b.children.length; }, null, { timeout: 20000 });
    await page.waitForTimeout(1500);
    const err = await page.$eval('#v6-page-body', (b) => (b.querySelector('.v6-error') || {}).textContent || '');
    const titulo = await page.$eval('#v6-page-title', (h) => h.textContent);
    await page.screenshot({ path: `${OUT}/aba-${id}.png` });
    ok(`aba ${id} (${titulo})`, !err && erros.length === antes, err || erros.slice(antes).join(' | '));
  } catch (e) { ok(`aba ${id}`, false, e.message.split('\n')[0]); }
}

// ── criar e apagar ───────────────────────────────────────────────────────────
async function abrir(id) {
  await page.evaluate(() => { location.hash = '#/home'; }); await page.waitForTimeout(300);
  await page.evaluate((i) => { location.hash = '#/' + i; }, id);
  await page.waitForSelector('#v6-page-body form#f', { timeout: 15000, state: 'attached' });
}
async function criarApagar(id, preencher, seletorItem, extra) {
  const nome = `teste-e2e ${id} ${Date.now() % 100000}`;
  try {
    await abrir(id);
    await preencher(nome);
    await page.click('#v6-page-body form#f button.primary');
    const item = page.locator(seletorItem, { hasText: nome });
    await item.first().waitFor({ timeout: 10000 });
    ok(`${id}: criar "${nome}"`, true);
    if (extra) await extra(item.first(), nome);
    await item.first().locator('[data-del], [data-act="cancel"]').first().click();
    await item.first().waitFor({ state: 'detached', timeout: 10000 });
    ok(`${id}: apagar`, true);
  } catch (e) { ok(`${id}: criar/apagar`, false, e.message.split('\n')[0]); }
}
await criarApagar('todos', (n) => page.fill('input[name=title]', n), 'li[data-id]', async (it, n) => {
  await it.locator('input[type=checkbox]').check();
  await page.waitForTimeout(800);
  const riscado = await page.locator('li[data-id]', { hasText: n }).first().locator('span').first().getAttribute('style');
  ok('todos: concluir', /line-through/.test(riscado || ''), riscado || '');
});
await criarApagar('reminders', async (n) => {
  await page.fill('input[name=text]', n);
  const d = new Date(Date.now() + 3 * 86400e3); const p = (x) => String(x).padStart(2, '0');
  await page.fill('input[name=when]', `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T09:30`);
}, 'li[data-id]');
await criarApagar('habits', (n) => page.fill('input[name=name]', n), 'section.v6-card[data-id]', async (it) => {
  await it.locator('[data-check]').click();
  await page.waitForTimeout(800);
  ok('habits: marcar feito hoje', /Desmarcar/.test(await page.locator('section.v6-card[data-id] [data-check]').last().textContent()));
});
await criarApagar('timers', async (n) => { await page.fill('input[name=min]', '30'); await page.fill('input[name=label]', n); }, 'section.v6-card[data-id]');

// ── conversa pela interface ──────────────────────────────────────────────────
async function conversar(texto, rx, tempo = 90000) {
  await page.evaluate(() => { location.hash = '#/home'; }); await page.waitForTimeout(300);
  await page.evaluate(() => { location.hash = '#/chat'; });
  await page.waitForTimeout(800);
  const antes = await page.locator('.conv-who-jarvis').count();
  // como uma pessoa: sem foco em nada, comeca a digitar e o campo abre (modo rosto)
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  await page.keyboard.type(texto, { delay: 15 });
  const valor = await page.inputValue('#cmdtext');
  ok(`digitar abre o campo ("${texto.slice(0, 12)}…")`, await page.locator('#cmdtext').isVisible() && valor === texto, `valor="${valor}"`);
  if (valor !== texto) await page.fill('#cmdtext', texto);
  await page.press('#cmdtext', 'Enter');
  try {
    await page.waitForFunction((n) => document.querySelectorAll('.conv-who-jarvis').length > n, antes, { timeout: tempo });
    await page.waitForTimeout(4000);  // termina o streaming
    const resp = await page.locator('.conv-entry').last().textContent();
    ok(`conversa: "${texto}"`, rx.test(resp.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()), resp.slice(0, 140));
  } catch (e) { ok(`conversa: "${texto}"`, false, e.message.split('\n')[0]); }
}
await conversar('qual é o seu nome', /friday/);
await conversar('que horas são', /\d{1,2} ?h|\d{1,2}:\d{2}/);
await conversar('quanto é 17 vezes 23', /391/);
await page.screenshot({ path: `${OUT}/conversa.png` });

const passou = res.filter((r) => r.passou).length;
console.log(`\n${passou}/${res.length} passaram`);
if (erros.length) console.log('Erros no navegador:\n  ' + [...new Set(erros)].slice(0, 20).join('\n  '));
await browser.close();
process.exit(passou === res.length ? 0 : 1);
