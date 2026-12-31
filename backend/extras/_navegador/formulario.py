"""Preencher formulario numa janela visivel, com perfil so da Sexta-Feira.

    abrir o link -> ler os campos -> propor -> "sim" -> digitar -> o Senhor confere e envia

A Sexta-Feira so digita. Nao ha clique, Enter nem envio neste arquivo, e enquanto ela
digita a pagina nao pode navegar (formulario que se envia sozinho fica parado).
Senha, cartao, documento, codigo, arquivo, caixinha e termos ficam com o Senhor.

O codigo antigo de navegador (actions/browser_control, actions/web_control) nao foi
reaproveitado: clica e digita em qualquer seletor, sem confirmar nem recusar rede de
casa, e o primeiro e invisivel e so abre uma lista fixa de sites.
"""
from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import re
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass, field

import extras
from extras._navegador import rede
from services.ferramentas import _desktop, _norm, sem_ordens
from utils.texto import plano

log = logging.getLogger("jarvis.extras.navegador")

MAX_CAMPOS = 60
MAX_VALOR = 1500
VALE_S = 1800                 # a janela aberta aceita "preenche com ..." por meia hora
SEM_JANELA = ("Para isso eu preciso do Playwright, senhor. No PC, rode: "
              f"{sys.executable} -m pip install playwright && {sys.executable} -m playwright install chromium")


# ── O que ela nunca digita ───────────────────────────────────────────────────

_PROIBIDO = re.compile(
    r"\b(?:senhas?|password|passwd|pwd|passcode|pin|cart(?:ao|oes)|card|cvv|cvc|cv2|validade|vencimento|expiry|cpf|cnpj|rg|cnh|"
    r"passaporte|passport|ssn|pis|pasep|titulo de eleitor|identidade|documento|document|codigo|code|otp|token|2fa|captcha|"
    r"conta|agencia|iban|pix|banco|bank|account)\b")
_CODIGO_OK = re.compile(r"\b(?:codigo postal|postal code|zip code|codigo de area|codigo do pais)\b")
_AUTO_PROIBIDO = re.compile(r"^(?:cc-|one-time-code|current-password|new-password)")


def _cpf_valido(d: str) -> bool:
    if len(d) != 11 or len(set(d)) == 1:
        return False
    return all(int(d[n]) == sum(int(x) * (n + 1 - i) for i, x in enumerate(d[:n])) * 10 % 11 % 10 for n in (9, 10))


def _luhn(d: str) -> bool:
    if not 13 <= len(d) <= 19:
        return False
    soma = sum(sum(divmod(int(x) * (2 if i % 2 else 1), 10)) for i, x in enumerate(reversed(d)))
    return soma % 10 == 0


def valor_proibido(valor: str, tipo: str = "") -> bool:
    """O proprio valor parece documento, cartao ou senha, seja qual for o campo."""
    from services.caderno import tem_segredo
    if tem_segredo(valor):
        return True
    for bloco in re.findall(r"\d[\d .\-/]{9,}\d", valor):
        d = re.sub(r"\D", "", bloco)
        if _luhn(d) or (_cpf_valido(d) and tipo != "telefone") or re.search(r"\d{3}\.\d{3}\.\d{3}-\d{2}", bloco):
            return True
    return False


# ── Que campo e este ─────────────────────────────────────────────────────────

_TIPOS = (   # (tipo, no rotulo da pagina, nas palavras do Senhor e das notas); a ordem decide
    ("email", r"\be-?mails?\b|correio eletronico", r"e-?mail"),
    ("telefone", r"\b(?:telefone|celular|whats ?app|fone|phone|mobile|tel)\b", r"(?:telefone|celular|whats ?app|fone)"),
    ("linkedin", r"\blinkedin\b", r"linkedin"),
    ("github", r"\bgithub\b", r"github"),
    ("cep", r"\b(?:cep|codigo postal|postal code|zip(?: code)?)\b", r"cep"),
    ("empresa", r"\b(?:empresa|company|organizacao|organization)\b", r"empresa"),
    ("cargo", r"\b(?:cargo|profissao|ocupacao|job title|position)\b", r"(?:cargo|profissao)"),
    ("cidade", r"\b(?:cidade|municipio|city)\b", r"cidade"),
    ("estado", r"\b(?:estado(?! civil)|uf|state)\b", r"(?:estado|uf)"),
    ("bairro", r"\bbairro\b", r"bairro"),
    ("endereco", r"\b(?:endereco|logradouro|rua|address|street)\b", r"(?:endereco|rua)"),
    ("nascimento", r"\b(?:nascimento|birth\w*)\b", r"(?:data de )?nascimento"),
    ("sobrenome", r"\b(?:sobrenome|last name|surname|family name)\b", r"sobrenome"),
    ("nome", r"\b(?:nome|name)\b(?! d[aeo]s? (?:mae|pai|usuario|empresa|contato|produto))", r"nome(?: completo)?"),
    ("assunto", r"\b(?:assunto|subject)\b", r"assunto"),
    ("mensagem", r"\b(?:mensagem|message|comentarios?|observac\w+|descricao)\b", r"(?:mensagem|comentario|observacao)"),
)
_AUTOCOMPLETE = {"email": "email", "tel": "telefone", "name": "nome", "family-name": "sobrenome", "postal-code": "cep",
                 "address-level2": "cidade", "address-level1": "estado", "street-address": "endereco", "address-line1": "endereco",
                 "organization": "empresa", "bday": "nascimento", "organization-title": "cargo"}


@dataclass
class Campo:
    n: int
    rotulo: str
    tipo_html: str = "text"
    auto: str = ""
    identificador: str = ""        # name + id
    obrigatorio: bool = False
    opcoes: list[str] = field(default_factory=list)
    valor: str = ""

    @property
    def nome(self) -> str:
        """O rotulo e texto do site: curto e sem ordem."""
        t = re.sub(r"\s+", " ", self.rotulo or self.identificador or f"campo {self.n + 1}").strip(" *:")
        t = re.sub(r"[*_`#<>\[\]|]|https?://\S+", " ", t)[:60].strip()
        return t if t and sem_ordens(t) == t else f"campo {self.n + 1}"

    @property
    def texto(self) -> str:
        ident = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", self.identificador)
        return _norm(re.sub(r"[_\-.\[\]:]+", " ", f"{self.rotulo} {ident}"))

    @property
    def proibido(self) -> bool:
        if self.tipo_html in ("password", "file", "checkbox", "radio", "hidden") or _AUTO_PROIBIDO.match(self.auto):
            return True
        return bool(_PROIBIDO.search(_CODIGO_OK.sub(" ", self.texto)))

    @property
    def tipo(self) -> str:
        if self.auto in _AUTOCOMPLETE:
            return _AUTOCOMPLETE[self.auto]
        if self.tipo_html in ("email", "tel"):
            return _AUTOCOMPLETE[self.tipo_html]
        rotulo = _norm(self.rotulo)
        return next((t for alvo in (rotulo, self.texto) for t, rx, _ in _TIPOS if re.search(rx, alvo)), "")


# ── Os dados do Senhor ───────────────────────────────────────────────────────

_CHAVES = "|".join(rx for _, _, rx in _TIPOS)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_FONE = re.compile(r"(?<![\d.])(?:\+?55 ?)?\(?\d{2}\)? ?9?\d{4}[- ]?\d{4}(?![\d.])")


def _tipo_da_chave(chave: str) -> str:
    return next((t for t, _, rx in _TIPOS if re.fullmatch(rx, _norm(chave))), "")


_PAR = re.compile(rf"(?:^|[,;\n]| e |\bcom |\b(?:meu|minha|o|a) )\s*(?:(?:o |a )?(?:meu |minha )?)(?P<c>{_CHAVES})\b\s*(?:[:=]|(?:e|eh|sao)\b)?\s*(?P<v>\S)")


def dados_do_pedido(texto: str) -> dict[str, str]:
    """"com nome Luiz, e-mail a@b.com e telefone 31 9..." -> {"nome": "Luiz", ...}"""
    texto = re.sub(r"https?://\S+", " ", texto)
    igual, saida = plano(texto), {}
    pares = list(_PAR.finditer(igual))
    for m, prox in zip(pares, [*pares[1:], None]):
        tipo = _tipo_da_chave(igual[m.start("c"):m.end("c")])
        v = texto[m.start("v"):prox.start() if prox else len(texto)]
        if tipo != "mensagem":                   # a mensagem pode ter virgula e linha
            v = re.split(r"[;\n]|, | e (?=(?:o |a )?(?:meu|minha)\b)", v)[0]
        v = v.strip(" \t\n,;\"“”'").rstrip(".")
        if tipo and v:
            saida.setdefault(tipo, v[:MAX_VALOR])
    if "email" not in saida and (m := _EMAIL.search(texto)):
        saida["email"] = m.group(0).rstrip(".")
    if "email" in saida:                         # "email a@b.com pra contato"
        m = _EMAIL.search(saida["email"])
        saida["email"] = m.group(0).rstrip(".") if m else ""
    if (m := _FONE.search(saida.get("telefone") or texto)):
        saida["telefone"] = m.group(0).strip()
    return {k: v for k, v in saida.items() if v and not valor_proibido(v, k)}


_LINHA_NOTA = re.compile(rf"^\s*(?:[-*]\s*)?(?:\d\d/\d\d/\d{{4}}:\s*)?(?:o |a )?(?P<meu>meu |minha )?(?P<c>{_CHAVES})\s*(?P<s>:|=| e | eh )\s*(?P<v>.+)$")


def dados_das_notas() -> dict[str, str]:
    """So da pasta de notas do Senhor, e so linha "e-mail: ..." ou "meu e-mail e ...".
    Documento avulso fica de fora: o e-mail dentro dele pode ser de outra pessoa."""
    from services import base_pessoal
    saida: dict[str, str] = {}
    pasta = base_pessoal.pasta_notas()
    if not base_pessoal.ligado() or not pasta.is_dir():
        return saida
    for arq in sorted(pasta.glob("*.md"))[:200]:
        dele = bool(re.search(r"\b(?:meus dados|sobre mim|meu perfil|curriculo)\b", _norm(arq.stem)))
        try:
            linhas = arq.read_text(encoding="utf-8", errors="replace")[:200_000].split("\n")
        except OSError:
            continue
        for li in linhas:
            if not (m := _LINHA_NOTA.match(plano(li))) or not (m["meu"] or dele):
                continue
            tipo, v = _tipo_da_chave(m["c"]), li[m.start("v"):].strip().rstrip(".")
            if tipo == "email":
                v = (_EMAIL.search(v) or [""])[0]
            if tipo not in ("", "mensagem", "assunto") and 0 < len(v) <= 200 and not valor_proibido(v, tipo):
                saida[tipo] = v                  # a mais nova da nota vale
    return saida


def juntar(pedido: str, conversa: list[str] = ()) -> dict[str, tuple[str, str]]:
    """{tipo: (valor, de onde veio)}. O pedido vale mais que a conversa, que vale mais que as notas."""
    saida = {k: (v, "suas notas") for k, v in dados_das_notas().items()}
    for t in conversa:
        # da conversa so o que e claramente dele: "meu telefone e ..."
        if re.search(rf"\b(?:meu|minha) (?:{_CHAVES})\b", _norm(t)):
            saida.update({k: (v, "nossa conversa") for k, v in dados_do_pedido(t).items() if k not in ("mensagem", "assunto")})
    saida.update({k: (v, "") for k, v in dados_do_pedido(pedido).items()})
    return saida


# ── A proposta ───────────────────────────────────────────────────────────────

@dataclass
class Proposta:
    url: str
    campos: list[Campo]
    valores: dict[int, tuple[str, str]]          # n -> (valor, de onde)
    criada: float = field(default_factory=time.time)


def _opcao(campo: Campo, valor: str) -> str:
    alvo = _norm(valor)
    return next((o for o in campo.opcoes if _norm(o) == alvo), "")


def _data_html(valor: str) -> str:
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", valor)
    return f"{m[3]}-{int(m[2]):02d}-{int(m[1]):02d}" if m else ""


def propor(url: str, campos: list[Campo], dados: dict[str, tuple[str, str]]) -> Proposta:
    valores: dict[int, tuple[str, str]] = {}
    tem_sobrenome = any(c.tipo == "sobrenome" for c in campos)
    for c in campos:
        if c.proibido or c.valor or c.tipo not in dados and not (c.tipo == "sobrenome" and "nome" in dados):
            continue
        valor, de = dados.get(c.tipo) or dados["nome"]
        if "sobrenome" not in dados and tem_sobrenome and c.tipo in ("nome", "sobrenome"):
            primeiro, _, resto = valor.partition(" ")
            valor = primeiro if c.tipo == "nome" else resto
        if c.opcoes:
            valor = _opcao(c, valor)
        elif c.tipo_html == "date":
            valor = _data_html(valor)
        if valor and not valor_proibido(valor, c.tipo):
            valores[c.n] = (valor, de)
    return Proposta(url, campos, valores)


def apresentar(p: Proposta) -> tuple[str, str]:
    """(card, fala) com tudo que seria digitado e o que fica com o Senhor."""
    onde = urllib.parse.urlsplit(p.url).hostname or p.url
    dele = [c for c in p.campos if c.n not in p.valores and not c.valor]
    linhas = [f"- {c.nome}: “{p.valores[c.n][0]}”" + (f" (de {p.valores[c.n][1]})" if p.valores[c.n][1] else "")
              for c in p.campos if c.n in p.valores]
    resto = [c.nome + (" (obrigatório)" if c.obrigatorio else "") for c in dele]
    fica = f"\n\nFicam com o senhor: {'; '.join(resto[:15])}{' e outros' if len(resto) > 15 else ''}." if resto else ""
    if not linhas:
        return (f"Abri o formulário de {onde} no PC, mas não tenho dado para nenhum campo." + fica +
                "\n\nMe diga, por exemplo: “preenche com nome Ana Souza, e-mail ana@exemplo.com”.",
                "Abri o formulário, mas não tenho os dados, senhor. Me diga o que colocar.")
    return (f"Abri o formulário de {onde} no PC. Posso preencher assim?\n" + "\n".join(linhas) + fica +
            "\n\nEu só preencho; quem confere e envia é o senhor. Responda “sim” em até 2 minutos.",
            f"Posso preencher {len(linhas)} campo{'s' if len(linhas) > 1 else ''} do formulário, senhor? Quem envia é o senhor.")


# ── A janela ─────────────────────────────────────────────────────────────────

_LER = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 3 && r.height > 3 && r.right > 0 && r.bottom + scrollY > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const txt = e => (e && (e.innerText || e.textContent) || '').trim();
  const nome = e => (e.labels && e.labels.length ? txt(e.labels[0]) : '')
    || (e.getAttribute('aria-labelledby') || '').split(/\s+/).map(i => i && txt(document.getElementById(i))).filter(Boolean).join(' ')
    || e.getAttribute('aria-label') || e.placeholder || e.title || '';
  let n = 0; const saida = [];
  for (const e of document.querySelectorAll('input,select,textarea')) {
    const t = e.tagName === 'INPUT' ? (e.type || 'text') : e.tagName.toLowerCase();
    if (['hidden','submit','button','image','reset','search','range','color'].includes(t) || e.disabled || e.readOnly || !vis(e)) continue;
    e.setAttribute('data-friday', n);
    saida.push({n, rotulo: nome(e).slice(0, 200), tipo_html: t, auto: (e.autocomplete || '').split(' ').pop(),
      identificador: ((e.name || '') + ' ' + (e.id || '')).slice(0, 120), obrigatorio: e.required || e.getAttribute('aria-required') === 'true',
      opcoes: t === 'select' ? [...e.options].slice(0, 300).map(o => o.text.trim().slice(0, 100)) : [],
      valor: ['checkbox','radio','password','file'].includes(t) || t === 'select' ? '' : (e.value || '').slice(0, 100)});
    if (++n >= """ + str(MAX_CAMPOS) + """) break;
  }
  return saida;
}"""


class SemNavegador(Exception):
    pass


class Janela:
    """Um navegador por vez, no laco proprio: a janela continua viva para o Senhor
    depois que a conversa segue, e o Playwright so aceita ser usado onde nasceu."""

    def __init__(self):
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pw = self._ctx = self._pagina = None
        self._digitando = False
        self._publicos: dict[str, tuple[float, bool]] = {}
        self._trava = threading.Lock()

    def _rodar(self, coro, tempo: float):
        with self._trava:
            if self._loop is None:
                self._loop = asyncio.new_event_loop()
                threading.Thread(target=self._loop.run_forever, name="navegador", daemon=True).start()
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(tempo)

    async def _filtro(self, rota) -> None:
        """Nada desta janela chega a rede de casa, e nada navega enquanto ela digita."""
        pedido = rota.request
        url = pedido.url
        try:
            if self._digitando and pedido.is_navigation_request():
                return await rota.abort("aborted")       # so este codigo deixa a pagina como estava
            if url.startswith(("http://", "https://")):
                raiz = "/".join(url.split("/", 3)[:3])
                visto = self._publicos.get(raiz)
                if not visto or time.time() - visto[0] > 60:
                    visto = self._publicos[raiz] = (time.time(), await asyncio.to_thread(rede.publico, raiz))
                if not visto[1]:
                    return await rota.abort()
            await rota.continue_()
        except Exception as e:                   # a pagina fechou no meio
            log.debug("[NAVEGADOR] rota: %s", type(e).__name__)

    async def _abrir_navegador(self):
        if self._ctx is not None:
            try:
                return await self._ctx.new_page()
            except Exception:                    # o Senhor fechou a janela
                self._ctx = None
        from playwright.async_api import async_playwright
        perfil = extras.pasta_dados() / "navegador_perfil"
        perfil.mkdir(mode=0o700, exist_ok=True)
        self._pw = self._pw or await async_playwright().start()
        erro: Exception | None = None
        for canal in (None, "chrome"):           # sem o Chromium do Playwright, serve o Chrome instalado
            try:
                self._ctx = await self._pw.chromium.launch_persistent_context(
                    str(perfil), headless=False, channel=canal, no_viewport=True, locale="pt-BR",
                    service_workers="block", accept_downloads=False)
                break
            except Exception as e:
                erro = e
        if self._ctx is None:
            log.warning("[NAVEGADOR] nao abriu: %s", str(erro).split("\n")[0][:200])
            raise SemNavegador()
        await self._ctx.route("**/*", self._filtro)
        return self._ctx.pages[0] if self._ctx.pages else await self._ctx.new_page()

    async def _abrir(self, url: str) -> tuple[str, list[Campo]]:
        self._pagina = await self._abrir_navegador()
        await self._pagina.goto(url, wait_until="domcontentloaded", timeout=25_000)
        for _ in range(8):                       # formulario montado por script demora um pouco
            if await self._pagina.evaluate("() => !!document.querySelector('input:not([type=hidden]),textarea,select')"):
                break
            await asyncio.sleep(0.5)
        if not await asyncio.to_thread(rede.publico, self._pagina.url):
            await self._pagina.close()           # redirecionou para dentro da rede
            raise rede.Interno()
        return await self._ler()

    async def _ler(self) -> tuple[str, list[Campo]]:
        return self._pagina.url, [Campo(**c) for c in await self._pagina.evaluate(_LER)]

    async def _digitar(self, p: Proposta) -> tuple[list[str], list[str]]:
        url, agora = await self._ler()
        if url.split("#")[0] != p.url.split("#")[0]:
            raise rede.Falha("a página mudou desde que eu mostrei a proposta")
        atuais = {c.n: c for c in agora}
        feitos, nao = [], []
        self._digitando = True
        try:
            for c in p.campos:
                if c.n not in p.valores:
                    continue
                valor, a = p.valores[c.n][0], atuais.get(c.n)
                # o campo tem de ser o mesmo que o Senhor viu, e continuar permitido
                if a is None or (a.rotulo, a.identificador, a.tipo_html) != (c.rotulo, c.identificador, c.tipo_html) or a.proibido:
                    nao.append(c.nome)
                    continue
                e = self._pagina.locator(f'[data-friday="{c.n}"]').first
                try:
                    if c.opcoes:
                        await e.select_option(label=valor, timeout=4000)
                        ficou = await e.evaluate("e => e.options[e.selectedIndex].text.trim()")
                    else:
                        await e.fill(valor, timeout=4000)
                        ficou = await e.input_value(timeout=2000)
                except Exception as erro:
                    log.info("[NAVEGADOR] campo %s: %s", c.n, type(erro).__name__)
                    ficou = ""
                # mascara de telefone muda a pontuacao; o que importa e o conteudo
                iguais = re.sub(r"\W", "", ficou) == re.sub(r"\W", "", valor)
                (feitos if ficou and iguais else nao).append(c.nome)
            await asyncio.sleep(0.3)             # um envio automatico ainda cai no bloqueio
        finally:
            self._digitando = False
        await self._pagina.bring_to_front()
        return feitos, nao

    def abrir(self, url: str) -> tuple[str, list[Campo]]:
        return self._rodar(self._abrir(url), 60)

    def ler(self) -> tuple[str, list[Campo]]:
        return self._rodar(self._ler(), 15)

    def digitar(self, p: Proposta) -> tuple[list[str], list[str]]:
        return self._rodar(self._digitar(p), 120)


janela = Janela()
abertos: dict[str, Proposta] = {}                # sessao -> a ultima proposta


def instalado() -> bool:
    return importlib.util.find_spec("playwright") is not None


def _tem_tela() -> bool:
    if not _desktop():
        return False
    return not sys.platform.startswith("linux") or bool(os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))


def tem_aberto(sessao: str) -> bool:
    p = abertos.get(sessao)
    return bool(p and time.time() - p.criada < VALE_S)


def preparar(sessao: str, pedido: str, url: str = "", conversa: list[str] = ()) -> tuple[str, str]:
    """Abre (ou continua) o formulario e pergunta se pode preencher."""
    if not instalado():
        return SEM_JANELA, "Para preencher formulário falta instalar o Playwright, senhor. O comando está na tela."
    if not _tem_tela():
        return ("Só preencho formulário com a janela visível, e não achei a tela deste PC, senhor.",) * 2
    try:
        if url:
            rede.ips_de(url)
        final, campos = janela.abrir(url) if url else janela.ler()
    except rede.Falha as e:
        return (f"Não abri o link, senhor: {e}.",) * 2
    except SemNavegador:
        return SEM_JANELA, "O navegador do Playwright não abriu, senhor. O comando para instalar está na tela."
    except Exception as e:
        log.warning("[NAVEGADOR] formulario: %s", type(e).__name__)
        return ("Não consegui abrir essa página, senhor." if url else "A janela do formulário foi fechada, senhor. Me mande o link de novo.",) * 2
    if not campos:
        return ("Abri a página no PC, mas não achei campos para preencher nela, senhor. Pode ser que peça login ou captcha antes.",) * 2
    p = abertos[sessao] = propor(final, campos, juntar(pedido, conversa))
    card, fala = apresentar(p)
    if p.valores:
        extras.confirmar(sessao, "preencher_formulario", {"sessao_formulario": sessao}, card)
    return card, fala


def preencher(sessao: str) -> tuple[bool, str]:
    p = abertos.get(sessao)
    if not p or not p.valores:
        return False, "Não tenho mais essa proposta, senhor. Me mande o link de novo."
    try:
        feitos, nao = janela.digitar(p)
    except rede.Falha as e:
        return False, f"Não preenchi, senhor: {e}. Peça de novo com o link."
    except Exception as e:
        log.warning("[NAVEGADOR] preencher: %s", type(e).__name__)
        return False, "Não consegui preencher: a janela foi fechada ou a página travou, senhor. Confira o que ficou nela."
    if not feitos:
        return False, f"A página não aceitou nenhum campo ({', '.join(nao)}), senhor."
    txt = f"Preenchi {len(feitos)} campo{'s' if len(feitos) > 1 else ''}: {', '.join(feitos)}."
    if nao:
        txt += f" Não consegui: {', '.join(nao)}."
    return True, txt + " Nada foi enviado: confira e envie o senhor mesmo."
