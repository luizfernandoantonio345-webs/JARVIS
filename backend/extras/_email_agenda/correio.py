"""Caixa de e-mail do Senhor: le por IMAP (somente leitura) e envia por SMTP.

A conexao IMAP e a montagem da mensagem sao as dos conectores da v6
(connectors/kinds.py); aqui fica o que a conversa precisa: configuracao pelo
.env, texto limpo e um relato fiel do que o servidor aceitou.
"""
from __future__ import annotations

import email
import email.policy
import imaplib
import os
import re
import smtplib
import ssl
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import make_msgid, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

from services.ferramentas import sem_ordens

MAX_BYTES = 200_000        # por mensagem: anexo grande nao e baixado
JANELA = 300               # ultimas mensagens em que procura um remetente
ENDERECO = re.compile(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")

# (dominios, imap, smtp, onde criar a senha de app)
_PROVEDORES = (
    (r"(?:outlook|hotmail|live|msn)\.", "outlook.office365.com:993", "smtp-mail.outlook.com:587",
     "account.microsoft.com/security"),
    (r"(?:yahoo|ymail)\.", "imap.mail.yahoo.com:993", "smtp.mail.yahoo.com:465", "login.yahoo.com/account/security"),
    (r"", "imap.gmail.com:993", "smtp.gmail.com:465", "myaccount.google.com/apppasswords"),
)


class ErroEmail(Exception):
    """Motivo para dizer ao Senhor. Nunca leva a senha."""


@dataclass
class Conta:
    endereco: str
    senha: str
    imap: tuple[str, int]
    smtp: tuple[str, int]
    onde: str

    def __repr__(self) -> str:                  # a senha nao aparece em log nem em erro
        return f"Conta({self.endereco})"


@dataclass
class Carta:
    num: int
    nome: str
    endereco: str
    assunto: str
    data: datetime | None
    corpo: str = ""

    @property
    def de(self) -> str:
        return self.nome or self.endereco


def _provedor(endereco: str) -> tuple[str, str, str]:
    dominio = endereco.rpartition("@")[2].lower()
    return next(p[1:] for p in _PROVEDORES if re.match(p[0], dominio))


def _servidor(texto: str, padrao: str) -> tuple[str, int]:
    porta_padrao = int(padrao.rpartition(":")[2])
    host, _, porta = (texto.strip() or padrao).partition(":")
    return host, int(porta) if porta.isdigit() else porta_padrao


def conta() -> Conta | None:
    endereco = os.getenv("JARVIS_EMAIL_ENDERECO", "").strip()
    senha = os.getenv("JARVIS_EMAIL_SENHA_APP", "").strip()
    if not senha or not ENDERECO.fullmatch(endereco):
        return None
    imap, smtp, onde = _provedor(endereco)
    if re.fullmatch(r"[a-z]{4}(?: [a-z]{4}){3}", senha):     # o Google mostra a senha de app em 4 blocos
        senha = senha.replace(" ", "")
    return Conta(endereco, senha, _servidor(os.getenv("JARVIS_EMAIL_IMAP", ""), imap),
                 _servidor(os.getenv("JARVIS_EMAIL_SMTP", ""), smtp), onde)


def como_configurar() -> str:
    onde = _provedor(os.getenv("JARVIS_EMAIL_ENDERECO", "").strip())[2]
    return ("Para eu cuidar do seu e-mail, senhor, preencha JARVIS_EMAIL_ENDERECO e JARVIS_EMAIL_SENHA_APP no arquivo .env "
            f"e me reinicie; a senha de app (não a senha normal) se cria em {onde}.")


# ── Texto limpo ──────────────────────────────────────────────────────────────

def limpo(texto: object) -> str:
    """Uma linha so, sem caractere invisivel: eles escondem ordens e forjam cabecalho."""
    t = "".join(" " if c in "\r\n\t" else c for c in str(texto or "") if c in "\r\n\t" or unicodedata.category(c) not in ("Cc", "Cf"))
    return re.sub(r"\s+", " ", t).strip()


class _Html(HTMLParser):
    _FORA = {"script", "style", "head", "title", "template", "noscript"}
    _VAZIAS = {"br", "img", "hr", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}
    _BLOCO = {"p", "div", "tr", "li", "table", "h1", "h2", "h3", "h4", "blockquote", "br", "hr"}
    _OCULTO = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?!\.?\d)|opacity\s*:\s*0(?!\.?\d)", re.I)

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self._pilha: list[tuple[str, bool]] = []

    def handle_starttag(self, tag, attrs):
        if tag in self._BLOCO:
            self.partes.append("\n")
        if tag not in self._VAZIAS:
            d = dict(attrs)
            oculto = tag in self._FORA or "hidden" in d or bool(self._OCULTO.search(d.get("style") or ""))
            self._pilha.append((tag, oculto))

    def handle_endtag(self, tag):
        if tag in self._BLOCO:
            self.partes.append("\n")
        if any(t == tag for t, _ in self._pilha):
            while self._pilha.pop()[0] != tag:
                pass

    def handle_data(self, data):
        if not any(o for _, o in self._pilha):
            self.partes.append(re.sub(r"\s+", " ", data))


_CITACAO = re.compile(r"^(?:>|em .{5,120} escreveu:|on .{5,120} wrote:|-{3,} ?(?:mensagem original|original message|forwarded))", re.I)


def texto_do_corpo(msg) -> str:
    try:
        parte = msg.get_body(preferencelist=("plain", "html"))
    except Exception:
        parte = None
    if parte is None:
        return ""
    try:
        bruto = parte.get_content()
    except Exception:                            # charset inventado ou base64 cortado
        bruto = (parte.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if parte.get_content_type() == "text/html":
        h = _Html()
        h.feed(bruto)
        bruto = "".join(h.partes)
    linhas = []
    for li in bruto.splitlines():
        li = re.sub(r"(?:https?://|www\.)\S+", "[link]", limpo(li))
        if _CITACAO.match(li):                   # daqui em diante e a conversa antiga
            if li.startswith(">"):
                continue
            break
        if li or (linhas and linhas[-1]):
            linhas.append(li)
    return sem_ordens("\n".join(linhas).strip())


# ── Ler ──────────────────────────────────────────────────────────────────────

def _exigir() -> Conta:
    c = conta()
    if c is None:
        raise ErroEmail(como_configurar())
    return c


def _recusou_login(c: Conta) -> ErroEmail:
    extra = " A Microsoft não aceita mais senha em conta Outlook/Hotmail pessoal; aí só com outra conta." if "outlook" in c.imap[0] else ""
    return ErroEmail(f"O servidor recusou o login de {c.endereco}, senhor. Confira JARVIS_EMAIL_SENHA_APP no .env: "
                     f"tem que ser a senha de app, criada em {c.onde}.{extra}")


@contextmanager
def _caixa():
    """INBOX aberta em somente leitura: nada e marcado como lido nem apagado."""
    from connectors import kinds
    c = _exigir()
    try:
        box = kinds._imap({"imap_host": c.imap[0], "imap_port": c.imap[1], "user": c.endereco}, {"password": c.senha})
    except kinds.ConnectorError as e:
        if isinstance(e.__cause__, imaplib.IMAP4.error):
            raise _recusou_login(c) from None
        raise ErroEmail(f"Não consegui falar com {c.imap[0]}, senhor. Confira a internet.") from None
    except UnicodeError:
        raise _recusou_login(c) from None
    try:
        tipo, dados = box.select("INBOX", readonly=True)
        if tipo != "OK":
            raise ErroEmail("O servidor não abriu a caixa de entrada, senhor.")
        yield box, int(dados[0] or 0)
    except (imaplib.IMAP4.error, OSError) as e:
        raise ErroEmail(f"A leitura do e-mail falhou no meio, senhor ({type(e).__name__}).") from None
    finally:
        try:
            box.logout()
        except Exception:
            pass


def _data(texto: object) -> datetime | None:
    try:
        d = parsedate_to_datetime(str(texto))
        return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _carta(num: int, bruto: bytes, com_corpo: bool = False) -> Carta:
    from connectors.kinds import _hdr
    h = email.message_from_bytes(bruto)
    nome, endereco = parseaddr(str(h.get("From") or ""))      # separa ANTES de decodificar: o nome nao forja o endereco
    corpo = texto_do_corpo(email.message_from_bytes(bruto, policy=email.policy.default)) if com_corpo else ""
    return Carta(num, sem_ordens(limpo(_hdr(nome)))[:80], limpo(endereco)[:200],
                 sem_ordens(limpo(_hdr(h.get("Subject"))))[:200] or "(sem assunto)", _data(h.get("Date")), corpo)


def _buscar(box, nums: list[int], o_que: str, com_corpo: bool = False) -> list[Carta]:
    if not nums:
        return []
    _, dados = box.fetch(",".join(map(str, nums)), o_que)
    saida = [_carta(int(p[0].split()[0]), p[1], com_corpo) for p in dados or []
             if isinstance(p, tuple) and p[0].split()[:1] and p[0].split()[0].isdigit()]
    return sorted(saida, key=lambda c: -c.num)


_CABECALHO = "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])"
_INTEIRA = f"(BODY.PEEK[]<0.{MAX_BYTES}>)"
_MESES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _procurar(box, *criterio: str) -> list[int]:
    _, dados = box.search(None, *criterio)
    return [int(x) for x in ((dados or [b""])[0] or b"").split()]


def nao_lidos(limite: int = 8) -> tuple[int, list[Carta]]:
    """(quantos ha, os mais recentes sem o corpo)."""
    with _caixa() as (box, _):
        nums = _procurar(box, "UNSEEN")
        return len(nums), _buscar(box, nums[-limite:], _CABECALHO)


def de_hoje(limite: int = 8, hoje: date | None = None) -> tuple[int, list[Carta]]:
    hoje = hoje or date.today()
    with _caixa() as (box, _):
        nums = _procurar(box, "SINCE", f"{hoje.day}-{_MESES[hoje.month - 1]}-{hoje.year}")     # nome do mes em ingles, em qualquer idioma do PC
        certas = [c.num for c in _buscar(box, nums[-50:], _CABECALHO) if not c.data or c.data.date() == hoje]
        return len(certas), _buscar(box, sorted(certas)[-limite:], _INTEIRA, True)


def recentes(limite: int = 1) -> list[Carta]:
    with _caixa() as (box, total):
        return _buscar(box, list(range(max(1, total - limite + 1), total + 1)), _INTEIRA, True)


def _cabecalhos(box, total: int) -> list[Carta]:
    return _buscar(box, list(range(max(1, total - JANELA + 1), total + 1)), _CABECALHO)


def de_alguem(casa, limite: int = 3) -> list[Carta]:
    """As mais recentes cujo remetente `casa(carta)`. O filtro e local: a busca
    do IMAP nao acha "João" quando se procura "joao"."""
    with _caixa() as (box, total):
        nums = [c.num for c in _cabecalhos(box, total) if casa(c)][:limite]
        return _buscar(box, nums, _INTEIRA, True)


def remetentes() -> list[Carta]:
    with _caixa() as (box, total):
        return _cabecalhos(box, total)


# ── Enviar ───────────────────────────────────────────────────────────────────

class EnvioIncerto(ErroEmail):
    """A conexao caiu depois de entregar o texto: pode ter saido."""


def enviar(para: str, assunto: str, texto: str) -> str:
    """Um destinatario. Devolve o servidor que aceitou; senao, ErroEmail com o motivo."""
    from connectors import kinds
    c = _exigir()
    if not ENDERECO.fullmatch(para):
        raise ErroEmail("Esse endereço de e-mail não é válido, senhor. Não enviei.")
    try:
        m = kinds._mail_msg({"user": c.endereco}, {"para": para, "assunto": assunto, "texto": texto})
    except (kinds.ConnectorError, ValueError) as e:
        raise ErroEmail(f"Não enviei, senhor: {e}.") from None
    m["Message-ID"] = make_msgid(domain=c.endereco.rpartition("@")[2])       # sem isso leva o nome deste PC
    host, porta = c.smtp
    tls = ssl.create_default_context()
    entregando = False
    try:
        s = (smtplib.SMTP_SSL(host, porta, context=tls, timeout=kinds.MAIL_TIMEOUT_S) if porta == 465 else
             smtplib.SMTP(host, porta, timeout=kinds.MAIL_TIMEOUT_S))
        try:
            if porta != 465:
                s.starttls(context=tls)
            s.login(c.endereco, c.senha)
            entregando = True
            s.send_message(m)
        finally:
            try:
                s.quit()                         # ja aceitou (ou ja falhou): a despedida nao muda o resultado
            except Exception:
                pass
    except (smtplib.SMTPAuthenticationError, UnicodeError):
        raise _recusou_login(c) from None
    except smtplib.SMTPRecipientsRefused:
        raise ErroEmail(f"O servidor recusou o endereço {para}, senhor. Não foi enviado.") from None
    except smtplib.SMTPResponseException as e:
        raise ErroEmail(f"O servidor recusou o e-mail (código {e.smtp_code}), senhor. Não foi enviado.") from None
    except (OSError, smtplib.SMTPException) as e:
        if entregando:
            raise EnvioIncerto("A conexão caiu no meio do envio, senhor, e não sei se saiu. "
                               "Confira a pasta Enviados antes de tentar de novo.") from None
        raise ErroEmail(f"Não consegui falar com {host}, senhor ({type(e).__name__}). Não foi enviado.") from None
    return host
