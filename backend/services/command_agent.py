"""Comandos de PC no estilo Alexa: entender a ordem e executar.

Duas etapas separadas (a primeira e testavel sem mexer no desktop):

  entender(msg, sessao) -> dict | None   regras + pergunta pendente + LLM de reserva
  executar(intencao)    -> str           abre app, toca musica, muda volume...

A voz chega pelo Whisper com erros tipicos ("Ja soltamos o Spotify" para
"Sexta-Feira, solta musica no Spotify"; "Espreite-se" para o nome de uma musica).
Por isso:
  - as regras aceitam as variantes faladas (solta, bota, manda, poe, quero ouvir...)
    e ignoram "Sexta-Feira"/"Ja" no comeco;
  - quando falta um dado ("toca uma musica no Spotify"), a Sexta-Feira PERGUNTA
    ("Qual musica, senhor?") e a proxima fala da mesma sessao e a resposta;
  - se as regras nao entenderem mas a frase tiver cara de comando, o modelo
    local extrai a intencao em JSON (tolerante a erro de transcricao);
  - o nome da musica vai para a busca do Spotify/YouTube, que tolera erro
    de grafia ("Sprinted" acha "Sprinter").

Linux: apps por .desktop (gtk-launch), midia por MPRIS (D-Bus), volume por
wpctl (PipeWire), musica no Spotify desktop (services.spotify_control) ou no
YouTube pelo navegador.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import types
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

from core.identidade import FRIDAY, JARVIS, chamado
from services import fala, pilha_desfazer as pilha
from utils.texto import plano

log = logging.getLogger("jarvis.commands")

_DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
         "sexta-feira", "sábado", "domingo"]
_MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
          "agosto", "setembro", "outubro", "novembro", "dezembro"]


# ── Texto ─────────────────────────────────────────────────────────────────────

class Frase:
    """Frase em duas formas do MESMO tamanho: `a` (minuscula, sem acento, para
    as regras casarem) e `o` (minuscula com acento, para extrair o nome da
    musica sem estragar "Leão")."""

    def __init__(self, texto: str):
        o = chamado(texto).lower()
        o = re.sub(r"[!?.,;:\"“”]", " ", o)
        o = re.sub(r"\b(por favor|pfv|pf)\b", lambda m: " " * len(m.group()), o)
        self.o = o
        self.a = plano(o)
        # "Sexta-Feira," / "Ja" / "Jair" no comeco: o Whisper troca o chamado.
        m = re.match(r"^\s*(?:(?:ei|hey|ok|oi)\s+)?(?:" + FRIDAY + "|" + JARVIS + r"|jarbas|jair|ja|charles|alexa)\b\s*", self.a)
        if m and len(self.a) > m.end():
            self.o = " " * m.end() + self.o[m.end():]
            self.a = " " * m.end() + self.a[m.end():]

    @property
    def t(self) -> str:
        return re.sub(r"\s+", " ", self.a).strip()

    def trecho(self, ini: int, fim: int) -> str:
        return re.sub(r"\s+", " ", self.o[ini:fim]).strip()


def _norm(texto: str) -> str:
    return Frase(texto).t


# ── Efeitos (isolados para os testes) ─────────────────────────────────────────

def _run(cmd: list[str], timeout: float = 4.0) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        log.warning("[CMD] %s falhou: %s", cmd[0], exc)
        return None


def _spawn(cmd: list[str]) -> bool:
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return True
    except Exception as exc:
        log.warning("[CMD] nao abriu %s: %s", cmd, exc)
        return False


def _abrir_url(url: str) -> bool:
    return _spawn(["xdg-open", url])


# ── Regras: hora/data ─────────────────────────────────────────────────────────

def _r_ajuda(t: str) -> dict | None:
    if re.search(r"\b(o que (?:e que )?(?:voce|vc) (?:consegue|sabe|pode) fazer|quais (?:sao )?(?:os )?(?:seus|suas) "
                 r"(?:comandos|funcoes|habilidades|capacidades)|o que (?:voce|vc) faz|como (?:eu )?uso (?:voce|(?:friday|jarvis))|"
                 r"me ajuda a usar|(?:voce|vc) (?:consegue|sabe|pode) (?:fazer|criar|mexer em|editar|programar|escrever) (?:um |uns )?(?:sites?|apps?|aplicativos?|programas?|codigos?|scripts?))\b", t):
        return {"intent": "ajuda", "sobre": "sites" if re.search(r"\b(sites?|apps?|aplicativos?|pagina|programas?|codigos?|scripts?)\b", t) else ""}
    return None


def _r_meu_nome(t: str) -> dict | None:
    if re.search(r"\b(qual (?:e |eh )?o meu nome|como (?:e que )?eu me chamo|quem sou eu|"
                 r"(?:voce )?sabe (?:qual (?:e )?)?o meu nome|sabe quem eu sou|lembra (?:do|o) meu nome)\b", t):
        return {"intent": "meu_nome"}
    return None


# Hora e data de AGORA. A frase tem que terminar na pergunta: "que horas e o
# jogo?", "a que horas abre o banco", "que dia e o natal?" e "em que dia caiu o
# muro de Berlim?" sao perguntas de conhecimento e vao ao modelo.
_FIM_HORA = r"(?: (?:agora|ai|ja|hoje|mesmo|senhor|(?:friday|jarvis)|por favor))*$"
_RE_HORA = re.compile(r"(?:^|\b(?:sabe|me diz|me fala|diz|fala|pode me dizer)\s)(?:que horas? (?:sao|e|eh)(?: essa)?"
                      r"|quantas horas (?:sao|tem)|horas sao|hora atual|tem horas|as horas)" + _FIM_HORA
                      + r"|^(?:que horas|horas|hora)" + _FIM_HORA)
_RE_DATA = re.compile(r"(?:^|\b(?:sabe|me diz|me fala|diz|fala|pode me dizer)\s)(?:que dia (?:e|eh|sera)(?: hoje)?"
                      r"|qual (?:e |eh )?(?:a data|o dia)(?: de hoje| hoje)?|que data (?:e|eh)(?: hoje)?"
                      r"|(?:a )?data de hoje|dia de hoje|hoje (?:e|eh) que dia|estamos em que dia)" + _FIM_HORA
                      + r"|^(?:que dia|que data|data|dia)" + _FIM_HORA)


def _r_hora(t: str) -> dict | None:
    if _RE_HORA.search(t):
        return {"intent": "hora"}
    if _RE_DATA.search(t):
        return {"intent": "data"}
    return None


# ── Regras: midia ─────────────────────────────────────────────────────────────

_MIDIA = [
    (r"^(pausa|pause|pausar|pausa a musica|pausa ai|para|para a musica|parar a musica|para de tocar|pare a musica|para o som|stop)$", "pausar"),
    (r"^(continua|continuar|continua a musica|retoma|retomar|despausa|volta a tocar|play|solta de novo|pode tocar)$", "continuar"),
    (r"^(proxima|proxima musica|a proxima|pula|pular|pula essa|pula a musica|passa|passa a musica|passa essa|avanca|next|troca a musica|outra musica)$", "proxima"),
    (r"^(anterior|musica anterior|volta|volta a musica|volta uma|volta essa|previous)$", "anterior"),
]


_SOM = r"(?:musica|som|video|faixa|spotify|playlist)"
_CHATA = r"(?: (?:que )?(?:ta|esta|e|eh) (?:muito |bem |meio )?(?:chat[ao]|ruim|fei[ao]|enjoad[ao]|paia))?"
_MIDIA_FALADA = [
    (rf"^(?:da (?:um )?(?:pause|pausa)|(?:paus[ae]r?|par[ae]r?)(?: (?:um pouco|um instante|um minuto|(?:o|a|essa|esse) {_SOM}))?)(?: um pouco)?$", "pausar"),
    (rf"^(?:da (?:um )?play|(?:volt[ae]r?|continu[ae]r?|pode voltar) (?:a tocar|tocando)(?: (?:o|a) {_SOM})?)$", "continuar"),
    (rf"^(?:(?:pul[ae]r?|pass[ae]r?|avanc[ae]r?|troc[ae]r?)(?: (?:de|a|essa|esta|pra|para))*(?: (?:proxima|seguinte))?(?: {_SOM})?|"
     rf"(?:toca|bota|coloca|poe|vai pra) (?:a )?(?:proxima|seguinte)(?: {_SOM})?|(?:toca|bota|coloca|poe) outra(?: {_SOM})?){_CHATA}$", "proxima"),
    (rf"^(?:volt[ae]r?(?: (?:pra|para))? (?:(?:a|uma|essa) )?(?:(?:{_SOM} )?anterior|{_SOM})|(?:toca|bota|coloca|poe) (?:de novo )?a (?:{_SOM} )?anterior)$", "anterior"),
]


def _r_midia(t: str) -> dict | None:
    for padrao, acao in (*_MIDIA, *_MIDIA_FALADA):
        if re.search(padrao, t):
            return {"intent": "midia", "acao": acao}
    return None


# ── Regras: volume ────────────────────────────────────────────────────────────

def _r_volume(t: str) -> dict | None:
    if re.search(r"^(?:mut[ae]r?|silenci[ae]r?)(?: (?:isso|tudo|o som|o volume))?$|^(?:poe|bota|coloca|deixa|fica) (?:isso |o som |tudo )?(?:no|em) (?:mudo|silencio)\b", t):
        return {"intent": "volume", "mudo": True}
    if re.search(r"^(?:tira|sai|volta) (?:isso |o som )?do (?:mudo|silencio)$", t):
        return {"intent": "volume", "mudo": False}
    if re.search(r"\b(?:volume|som)\b.*\bno (?:maximo|talo|ultimo)$", t):
        return {"intent": "volume", "nivel": 100}
    m = re.search(r"^(abaixa|diminui|baixa|aumenta|sobe)(?: (?:um pouco|um pouquinho|um tiquinho|isso|mais|ai))*(?: que (?:ta|esta) (?:muito |bem )?(?:alto|baixo))?$", t)
    if m:
        return {"intent": "volume", "delta": +10 if m.group(1) in ("aumenta", "sobe") else -10}
    m = re.search(r"\b(?:volume|vol|som) (?:no |em |para |pra |a )?(\d{1,3})\s*(?:%|por cento)?$", t)
    if m:
        return {"intent": "volume", "nivel": max(0, min(100, int(m.group(1))))}
    if re.search(r"\b(aumenta|aumentar|sobe|subir|mais alto|aumente)\b.*\b(volume|som)\b|\b(volume|som) (mais alto|pra cima)\b|^mais alto$", t):
        return {"intent": "volume", "delta": +10}
    if re.search(r"\b(abaixa|abaixar|diminui|diminuir|baixa|mais baixo|abaixe|diminua)\b.*\b(volume|som)\b|\b(volume|som) (mais baixo|pra baixo)\b|^mais baixo$", t):
        return {"intent": "volume", "delta": -10}
    if re.search(r"^(muta|mutar|silencia|silenciar|tira o som|sem som)$", t):
        return {"intent": "volume", "mudo": True}
    if re.search(r"^(desmuta|desmutar|liga o som|volta o som)$", t):
        return {"intent": "volume", "mudo": False}
    return None


# ── Regras: tocar musica ──────────────────────────────────────────────────────

_VERBOS_TOCAR = (
    r"toca|tocar|toque|toka|coloca|colocar|coloque|bota|botar|bote|poe|por|ponha|"
    r"solta|soltar|solte|soltamos|soltem|reproduz|reproduza|reproduzir|play|"
    r"manda|mande|mandar|mete|liga|quero ouvir|queria ouvir|quero escutar|deixa tocando|"
    r"escutar|ouvir|(?:da|de|mete) (?:um )?play (?:em|no|na|nas|nos)"
)
_PLATAFORMA = r"\s*\b(?:no|na|pelo|pela|do|da|de|em|com o|com a|o|a)\s+(spotify|youtube|you tube|youtube music)\b"
_GENERICO = r"(?:a |o |uma |um |as |os )?(?:musica|musicas|cancao|som|sons|faixa|music|playlist|album|algo|alguma coisa|qualquer coisa|uma boa)"


def _limpar_busca(b: str) -> str:
    """Tira o enchimento falado: "ai aquela do Coldplay" -> "Coldplay",
    "ver um rock ai" -> "rock". "um/uma" so sai antes de UMA palavra (genero),
    para nao estragar titulos como "Uma Noite e Meia"."""
    ant = None
    b = re.sub(r"^(?:pra|para) (?:tocar|ouvir)\s+", "", b)
    b = re.sub(r"\s+(?:pra|para) (?:tocar|ouvir|escutar|a gente|eu [a-zà-ú]+r)$", "", b)
    b = re.sub(r"^(?:um |uns |o )?v[ií]deos? (?:de|do|da|sobre)\s+", "", b)
    while ant != b:
        ant = b
        b = re.sub(r"^(?:aquela|essa) (?:m[uú]sica|faixa|can[cç][aã]o)\s+(?=\S)", "", b)
        b = re.sub(r"\s+pra gente$", "", b)
        b = re.sub(r"^(?:ai|aí|ver|ae|agora|entao|então)\s+", "", b)
        b = re.sub(r"^(?:aquela|aquele|aquelas|essa|esse|uma daquelas|um daqueles)\s+(?:(?:do|da|de|dos|das)\s+)?", "", b)
        b = re.sub(r"\s+(?:ai|aí|ae|pra mim|para mim|agora|por favor)$", "", b)
        b = re.sub(r"^(?:um|uma|uns|umas)\s+(?=\S+$)", "", b)
    return b.strip()


def _extrair_musica(f: Frase, ini: int) -> tuple[str, str | None, str]:
    """Do ponto `ini` em diante: (busca, plataforma, tipo). Casa em `a` (sem
    acento) e recorta de `o` (com acento) nas mesmas posicoes."""
    a, o = f.a[ini:], f.o[ini:]
    plataforma = None
    m = re.search(_PLATAFORMA, a)
    if m:
        plataforma = "youtube" if "you" in m.group(1) else "spotify"
        vazio = " " * (m.end() - m.start())
        a = a[:m.start()] + vazio + a[m.end():]
        o = o[:m.start()] + vazio + o[m.end():]
    tipo = "playlist" if re.search(r"\bplaylist\b", a) else "track"
    # tira "a musica", "um som", "a playlist de"... e artigos/preposicoes do comeco
    g = re.match(rf"^\s*(?:{_GENERICO}\b\s*)?(?:(?:de|do|da|dos|das|chamada|chamado|que se chama)\b\s*)?(?:(?:a|o|as|os)\s+(?=\S))?", a)
    off = g.end() if g else 0
    busca = _limpar_busca(re.sub(r"\s+", " ", o[off:]).strip())
    # so "musica"/"som" (ou o Whisper ouvindo "musica" errado): sem nome
    if re.fullmatch(r"(?:a |o |uma |um )?(?:musica|música|musicas|músicas|som|algo|alguma coisa|qualquer coisa|uma boa|"
                    r"mostro|mostra|musga|musca|mosca|musico|músico|musik|music|muzica)?", busca):
        busca = ""
    return busca, plataforma, tipo


# Pergunta nunca e ordem de tocar: "por que o ceu e azul" casava o verbo
# "por" (de "poe uma musica") e tocou "Azul" no Spotify (prova de 28/11).
_PERGUNTA = re.compile(r"^\s*(?:por que|porque|por qual|por quanto|por onde|por quem|por isso|por favor|"
                       r"por exemplo|por enquanto|o que|qual|quais|quem|como|quando|onde|quanto|quantos|quantas|"
                       r"sera que|voce sabe|me explica|explica)\b")


_NAO_E_MUSICA = re.compile(
    r"^\s*(?:(?:um|uma|o|a|os|as|esse|essa|este|esta|meu|minha) )*(?:e ?-?mails?|mensagem|mensagens|msg|zap|whats\w*|recado|sms|"
    r"arquivos?|documentos?|relatorios?|planilhas?|pdf|curriculo|contrato|orcamento|proposta|localizacao|convite|lembretes?|tarefas?)\b|"
    r"\bna (?:minha )?(?:lista|agenda)\b|\bnas (?:minhas )?(?:tarefas|anotacoes)\b|\bno calendario\b")
_PARA_ALGUEM = re.compile(r"\b(?:pro|pra|para|ao) (?!mim\b|mi\b|gente\b|nos\b|tocar\b|ouvir\b|dormir\b|relaxar\b|animar\b|estudar\b|treinar\b)\w+")


# "toca no assunto com calma", "toca a vida", "toca o coracao": nao e musica
_TOCAR_FIGURADO = re.compile(r"\s*(?:n[oa]s?|nesse|nessa|naquele|naquela|[oa]) (?:assunto|tema|ponto|ferida|questao|coracao|alma|vida|barco|campainha|projeto|obra)\b")


def _r_tocar(f: Frase) -> dict | None:
    if _PERGUNTA.match(f.a) and not re.search(r"\b(spotify|youtube|playlist)\b", f.a):
        return None
    m = re.match(rf"^\s*(?:me |pra mim |para mim |ai )?({_VERBOS_TOCAR})\b(?!\s+(?:que|qual|quanto|onde|isso)\b)", f.a)
    if not m:
        # "musica X no spotify" / "X no spotify" sem verbo ("abre o spotify" e abrir)
        if re.match(r"^\s*(?:abre|abrir|abra|abri|inicia|executa|entra|vai|fech\w+|encerr\w+|mata|desinstal\w+|instal\w+|atualiz\w+|tira|sai)\b", f.a):
            return None
        if re.search(_PLATAFORMA + r"\s*$", f.a) or re.match(r"^\s*(?:a )?(?:musica|playlist)\b", f.a):
            busca, plat, tipo = _extrair_musica(f, 0)
            if plat or re.match(r"^\s*(?:a )?(?:musica|playlist)\b", f.a):
                return {"intent": "tocar", "busca": busca, "plataforma": plat, "tipo": tipo}
        return None
    verbo = m.group(1)
    resto = f.a[m.end():]
    if _TOCAR_FIGURADO.match(resto):
        return None
    # "manda as manchetes", "coloca a previsao do tempo": e informacao, nao musica
    if re.search(r"\b(noticias|noticia|manchetes|previsao|clima|cotacao|dolar|euro|bitcoin)\b", resto):
        return None
    # "manda um e-mail pro Joao" tocou uma musica no Spotify (30/12): recado,
    # arquivo ou lista nao e musica, a nao ser que ele diga que e
    if not verbo.startswith("to") and _NAO_E_MUSICA.search(resto) and not re.search(r"\b(musica|som|spotify|youtube|playlist)\b", resto):
        return None
    if verbo in ("manda", "mande", "mandar") and _PARA_ALGUEM.search(resto) and not re.search(
            r"\b(musica|som|spotify|youtube|playlist)\b", resto):
        return None
    # "liga o terminal" e abrir, nao tocar; "ouvir"/"escutar" sozinhos idem
    if verbo in ("liga", "escutar", "ouvir") and not re.search(r"\b(musica|som|spotify|youtube|playlist)\b", resto):
        return None
    busca, plat, tipo = _extrair_musica(f, m.end())
    return {"intent": "tocar", "busca": busca, "plataforma": plat, "tipo": tipo}


# ── Regras: abrir ─────────────────────────────────────────────────────────────

_DIRS_DESKTOP = [
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path.home() / ".local/share/applications",
    Path("/var/lib/snapd/desktop/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
]

_SITES = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "email": "https://mail.google.com",
    "e-mail": "https://mail.google.com",
    "whatsapp": "https://web.whatsapp.com",
    "zap": "https://web.whatsapp.com",
    "github": "https://github.com",
    "google": "https://www.google.com",
    "netflix": "https://www.netflix.com",
    "chatgpt": "https://chatgpt.com",
    "instagram": "https://www.instagram.com",
    "spotify web": "https://open.spotify.com",
    "git hub": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "facebook": "https://www.facebook.com",
    "tiktok": "https://www.tiktok.com",
    "mercado livre": "https://www.mercadolivre.com.br",
    "amazon": "https://www.amazon.com.br",
    "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "agenda": "https://calendar.google.com",
    "google agenda": "https://calendar.google.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "tradutor": "https://translate.google.com",
    "claude": "https://claude.ai",
    "twitch": "https://www.twitch.tv",
    "prime video": "https://www.primevideo.com",
    "disney": "https://www.disneyplus.com",
}

_APPS = {
    "spotify": ["spotify_spotify", "com.spotify.Client", "spotify"],
    "navegador": ["google-chrome", "firefox_firefox", "firefox"],
    "chrome": ["google-chrome"],
    "google chrome": ["google-chrome"],
    "firefox": ["firefox_firefox", "firefox"],
    "vscode": ["com.microsoft.VSCode", "code", "code_code"],
    "vs code": ["com.microsoft.VSCode", "code", "code_code"],
    "visual studio code": ["com.microsoft.VSCode", "code", "code_code"],
    "terminal": ["org.gnome.Terminal"],
    "arquivos": ["org.gnome.Nautilus"],
    "explorador de arquivos": ["org.gnome.Nautilus"],
    "pasta": ["org.gnome.Nautilus"],
    "calculadora": ["org.gnome.Calculator", "gnome-calculator_gnome-calculator"],
    "configuracoes": ["org.gnome.Settings", "gnome-control-center"],
    "discord": ["discord_discord", "com.discordapp.Discord", "discord"],
    "steam": ["steam"],
    "vlc": ["vlc_vlc", "vlc"],
    "obs": ["com.obsproject.Studio"],
    "telegram": ["telegram-desktop_telegram-desktop", "org.telegram.desktop"],
    "editor de texto": ["org.gnome.TextEditor", "org.gnome.gedit"],
    "bloco de notas": ["org.gnome.TextEditor", "org.gnome.gedit"],
    "gerenciador de tarefas": ["org.gnome.SystemMonitor", "gnome-system-monitor_gnome-system-monitor"],
    "monitor do sistema": ["org.gnome.SystemMonitor", "gnome-system-monitor_gnome-system-monitor"],
}


def _alvo_conhecido(alvo: str) -> bool:
    """O microfone ouve "abri o spotify" quando ele diz "abre": vale se for app ou site de verdade."""
    a = alvo.strip()
    return a in _SITES or a in _APPS or any(a == _norm(n) for n, *_ in _apps_instalados())


def _r_abrir(f: Frase) -> dict | None:
    m = re.match(r"^\s*(?:abre|abrir|abra|abri|abram|abrem|abro|inicia|iniciar|inicie|executa|executar|execute|"
                 r"liga|ligar|lanca|entra no|entra na|entra em|vai no|vai na|vai para o|vai para a|mostra|mostrar)\s+"
                 r"(?:o |a |os |as |meu |minha |no |na )?(?:aplicativo |app |programa |site )?(?:do |da |de )?(.+)$", f.t)
    if not m:
        return None
    if re.match(r"(?:pro|pra|para)\b", m.group(1)):
        return None                                  # "liga pro Joao" e telefonema
    if re.match(r"(?:.*\b)?(?:notas|anotacoes)$", m.group(1)) and re.match(r"\s*mostra", f.t):
        return None                                  # "mostra minhas notas": a memoria responde
    if re.match(r"(?:jogo (?:com|comigo)|mao d)", m.group(1)):
        return None                                  # "abre o jogo comigo": jeito de falar
    dois = re.fullmatch(r"(.+?) e (?:o |a )?(.+)", m.group(1))
    if dois and _alvo_conhecido(dois.group(1)) and _alvo_conhecido(dois.group(2)):
        return None                                  # dois programas: as ferramentas abrem os dois
    if re.match(r"\s*(?:abri|abro|abrem|abram)\b", f.t) and not _alvo_conhecido(m.group(1)):
        return None                                  # "abri mao do emprego", "abri o jogo com ela": ele conta
    return {"intent": "abrir", "alvo": m.group(1).strip()}


def _r_abrir_e_tocar(f: Frase) -> dict | None:
    """ "abre o Spotify e toca Sprinter": comando composto. Antes virava
    abrir(alvo="spotify e toca sprinter") e nada acontecia."""
    m = re.match(r"^\s*(?:abre|abrir|abra|abri|entra no|entra na|vai no|vai na)\s+(?:o |a |no |na )?"
                 r"(spotify|youtube|you tube)\s+e\s+", f.a)
    if not m:
        return None
    resto = Frase(" " * m.end())  # mesma frase, so a parte depois do "e"
    resto.o, resto.a = " " * m.end() + f.o[m.end():], " " * m.end() + f.a[m.end():]
    i = _r_tocar(resto)
    if not i:
        return None
    i["plataforma"] = i.get("plataforma") or ("youtube" if "you" in m.group(1) else "spotify")
    return i


# ── Rotinas (bom dia / boa tarde / boa noite) ────────────────────────────────

_VAZIAS = frozenset("""a o as os isso isto essa esse esta tudo ai de do da dos das em no na novo outra outro vez mais uma um ultima ultimo
ultimas ultimos anterior acao acoes coisa coisas comando que voce vc fez acabou fazer agora ja por favor pra para mim senhor friday jarvis
mudanca mudancas e me pode""".split())
_QUANTAS = {"duas": 2, "dois": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10}


def _r_desfazer(t: str) -> dict | None:
    """"desfaz" (a mais recente), "desfaz as duas ultimas", "desfaz o lembrete"."""
    t = re.sub(r"^\s*(?:(?:nao(?: era isso)?|errado|errei|ops|opa|epa|era outra coisa)\s+)+(?=desfa)", "", t)
    m = re.match(r"^\s*(desfaz|desfazer|desfaca|volta como estava|volta como tava|volta atras|volta tras|cancela isso|anula|anular)\b(.*)$", t)
    if not m:
        return None
    r: dict = {"intent": "desfazer"}
    if m.group(1).startswith(("volta", "cancela")):
        return r
    if re.search(r"\b(mesmo assim|assim mesmo)\b", m.group(2)):
        return {**r, "forcar": True}
    resto = m.group(2)
    # so no comeco: em "desfaz o lembrete das 10" o 10 nao e quantidade
    n = re.match(rf"^\s*(?:(?:as|os|mais|ultimas|ultimos)\s+)*(\d{{1,2}}|{'|'.join(_QUANTAS)})\b", resto)
    if n:
        r["quantas"] = _QUANTAS.get(n.group(1)) or int(n.group(1))
        resto = resto[n.end():]
    resto = re.findall(r"\w+", resto)
    if "como" in resto:                          # "desfazer um commit, como faz?" e pergunta
        return None
    sobre = [w for w in resto if w not in _VAZIAS]
    if sobre:
        r["sobre"] = " ".join(sobre)
    return r


def _r_rotina(t: str) -> dict | None:
    m = re.match(r"^\s*(bom dia|boa tarde|boa noite)\b(?:\s+(?:(?:friday|jarvis)|senhor|tudo bem|tudo certo|como vai))*\s*$", t)
    if not m:
        return None
    return {"intent": "rotina", "tipo": {"bom dia": "manha", "boa tarde": "tarde", "boa noite": "noite"}[m.group(1)]}


def _nome_do_dono() -> str:
    try:
        from actions.save_memory import _load_memory
        ident = _load_memory().get("identity", {})
        v = (ident.get("name") or ident.get("nome") or {})
        return (v.get("value") if isinstance(v, dict) else v) or ""
    except Exception:
        return ""


def _x_rotina(tipo: str) -> str:
    """Bom dia: saudacao, hora, clima, lembretes de hoje e a manchete do dia.
    Cada parte e opcional: sem internet, a rotina sai so com o que der."""
    from services import info_tempo_real as info
    from services import lembretes
    now = datetime.now()
    nome = _nome_do_dono()
    trat = f"senhor {nome}" if nome else "senhor"
    hora = f"{now.hour}h{now.minute:02d}" if now.minute else f"{now.hour}h"
    partes = []
    if tipo == "manha":
        partes.append(f"Bom dia, {trat}. São {hora} de {_DIAS[now.weekday()]}, {now.day} de {_MESES[now.month - 1]}.")
    elif tipo == "tarde":
        partes.append(f"Boa tarde, {trat}. São {hora}.")
    else:
        partes.append(f"Boa noite, {trat}.")

    try:
        if tipo == "noite":
            partes.append(info.clima(None, dia=1))
        else:
            partes.append(info.clima(None, dia=0))
    except Exception as e:
        log.info("[ROTINA] clima indisponivel: %s", e)

    try:
        hoje = lembretes.hoje()
        if hoje:
            partes.append("Para hoje o senhor tem: " + "; ".join(hoje[:3]) + ".")
        elif tipo == "manha":
            partes.append("Nenhum lembrete para hoje.")
    except Exception as e:
        log.info("[ROTINA] lembretes indisponiveis: %s", e)

    if tipo == "manha":
        try:
            _, itens = info.manchetes("", n=1)
            if itens:
                partes.append(f"Destaque do dia: {itens[0]['titulo'].rstrip('.')}.")
        except Exception as e:
            log.info("[ROTINA] noticias indisponiveis: %s", e)
        partes.append("Quer uma música para começar o dia?")
    elif tipo == "noite":
        partes.append("Bom descanso.")
    return " ".join(p for p in partes if p and "Não sei a sua cidade" not in p)


# ── Pergunta pendente (slot filling) ──────────────────────────────────────────

_PENDENTE: dict[str, dict] = {}
_PENDENTE_TTL = 40.0


def _pendente(sessao: str) -> dict | None:
    p = _PENDENTE.get(sessao)
    if p and p["ate"] > time.time():
        return p
    _PENDENTE.pop(sessao, None)
    return None


def _perguntar(sessao: str, intent: dict, pergunta: str) -> dict:
    _PENDENTE[sessao] = {"intent": intent, "ate": time.time() + _PENDENTE_TTL}
    return {"intent": "perguntar", "texto": pergunta}


# ── LLM de reserva ────────────────────────────────────────────────────────────

_CARA_DE_COMANDO = re.compile(
    r"\b(spotify|youtube|musica|som|cancao|playlist|album|volume|toca|toque|solta|solte|soltar|soltamos|"
    r"coloca|coloque|bota|bote|poe|abre|abra|abrir|abram|abri|abro|pausa|pause|proxima|pula|play|video|app|aplicativo|"
    r"liga|desliga|ouvir|escutar)\b")

_PROMPT_NLU = """Você converte ordens faladas (vindas de reconhecimento de voz, COM erros de transcrição) em JSON.
Intenções possíveis:
- {"intent":"tocar","busca":"<nome da música/artista ou vazio>","plataforma":"spotify"|"youtube"|null}
- {"intent":"midia","acao":"pausar"|"continuar"|"proxima"|"anterior"}
- {"intent":"volume","nivel":0-100} ou {"intent":"volume","delta":10|-10}
- {"intent":"abrir","alvo":"<app ou site>"}
- {"intent":"conversa"}  (pergunta ou papo, não é ordem)
Regras: "Sexta-Feira" costuma virar "Já", "Jair", "JavaScript" ou sumir; isso NÃO é nome de música. "solta/bota/manda/põe uma música" = tocar.
Não invente nome de música: se a pessoa não disse qual, busca = "".
Exemplos:
"Já soltamos o Spotify" -> {"intent":"tocar","busca":"","plataforma":"spotify"}
"Sexta-Feira solta mostro de Spotify" -> {"intent":"tocar","busca":"","plataforma":"spotify"}
"música no Spotify Sprinted" -> {"intent":"tocar","busca":"Sprinted","plataforma":"spotify"}
"coloca aí Ruja o Leão" -> {"intent":"tocar","busca":"Ruja o Leão","plataforma":null}
"dá uma pausa aí" -> {"intent":"midia","acao":"pausar"}
"o que é Python" -> {"intent":"conversa"}
Responda só o JSON."""


def _nlu_llm(texto: str) -> dict | None:
    if os.getenv("JARVIS_NLU_LLM", "1") == "0":
        return None
    try:
        import httpx
        from ai.client import ollama_url, payload
        r = httpx.post(f"{ollama_url()}/api/chat", json=payload(
            [{"role": "system", "content": _PROMPT_NLU}, {"role": "user", "content": texto}],
            json_mode=True, temperature=0, num_predict=80), timeout=8)
        d = json.loads(r.json()["message"]["content"])
    except Exception as e:
        log.warning("[CMD] NLU do modelo falhou: %s", e)
        return None
    it = d.get("intent")
    if it == "tocar" and (_NAO_E_MUSICA.search(_norm(str(d.get("busca") or ""))) or
                          re.match(r"(?:manda|mande|mandar|envia|envie|enviar|liga|ligue|ligar) .*\b(?:pro|pra|para|ao)\b", _norm(texto))):
        return None
    if it == "tocar":
        plat = d.get("plataforma")
        return {"intent": "tocar", "busca": str(d.get("busca") or "").strip(),
                "plataforma": plat if plat in ("spotify", "youtube") else None, "tipo": "track"}
    if it == "midia" and d.get("acao") in ("pausar", "continuar", "proxima", "anterior"):
        return {"intent": "midia", "acao": d["acao"]}
    if it == "volume":
        if isinstance(d.get("nivel"), (int, float)):
            return {"intent": "volume", "nivel": max(0, min(100, int(d["nivel"])))}
        if d.get("delta") in (10, -10):
            return {"intent": "volume", "delta": d["delta"]}
    if it == "abrir" and d.get("alvo"):
        return {"intent": "abrir", "alvo": _norm(str(d["alvo"]))}
    return None


# ── Entender ──────────────────────────────────────────────────────────────────

def entender(message: str, sessao: str = "default", usar_llm: bool = True) -> dict | None:
    if not message or len(message) > 1500:
        return None
    f = Frase(message)
    t = f.t
    if not t:
        return None
    # Revisao falada em andamento: toda fala e resposta (vem antes de tudo)
    from services import revisao
    r = revisao.entender(t, sessao)
    if r:
        return r
    # Programar (Python/Node) e construir site/app vem primeiro e aceita
    # pedido longo (descricao digitada)
    from services import construtor, programador
    pedido = re.sub(r"^\s*(?:(?:ei|hey|ok|oi)\s+)?(?:friday|jarvis)\b[\s,.:!-]*", "", message.strip(), flags=re.I)
    c = programador.entender(t, original=pedido) or construtor.entender(t, original=pedido)
    if c:
        return c
    if len(message) > 200:
        return None

    # Resposta a uma pergunta da Sexta-Feira ("Qual musica, senhor?" -> "Sprinter")
    p = _pendente(sessao)
    if p and re.fullmatch(r"(nada|esquece|deixa|deixa pra la|cancela|cancelar|nenhuma|nao|nao obrigado|agora nao)", t):
        _PENDENTE.pop(sessao, None)
        return {"intent": "cancelado"}
    if p and p["intent"]["intent"] == "lembrete_criar":
        # "Quando devo lembrar?" -> "daqui a 2 horas" / "as 18h"
        from services import lembretes
        quando = lembretes.quando_de(t, data=p["intent"].get("data", ""))
        if p["intent"].get("amanha") and not re.search(r"\b(amanha|hoje|daqui|em \d)", t):
            # "lembrete para amanha" -> "as 9": amanha as 9, nao hoje
            quando = lembretes.quando_de("amanha " + (t if re.match(r"(as|a)\b", t) else "as " + t)) or quando
        _PENDENTE.pop(sessao, None)  # sem horario na resposta: segue como pedido normal
        if quando:
            return {k: v for k, v in {**p["intent"], "quando": quando}.items() if k not in ("amanha", "data")}
    if p and p["intent"]["intent"] == "confirmar_musica":
        _PENDENTE.pop(sessao, None)
        if re.match(r"^(sim|pode|claro|quero|bora|manda|toca|solta|coloca|isso|por favor|ok)\b", t):
            return {"intent": "tocar", "busca": p["intent"]["busca"], "plataforma": None, "tipo": "playlist"}
        p = None  # outra coisa: segue como pedido normal
    if p and p["intent"]["intent"] == "tocar":
        novo = _r_midia(t) or _r_volume(t) or _r_abrir(f) or _r_hora(t)
        if not novo:
            _PENDENTE.pop(sessao, None)
            intent = dict(p["intent"])
            r = _r_tocar(f)
            if r and r.get("busca"):
                intent["busca"] = r["busca"]
                intent["plataforma"] = r.get("plataforma") or intent.get("plataforma")
            else:
                busca, plat, _ = _extrair_musica(f, 0)
                intent["busca"] = busca or f.trecho(0, len(f.o))
                intent["plataforma"] = plat or intent.get("plataforma")
            if re.fullmatch(r"(nada|esquece|deixa|deixa pra la|cancela|cancelar|nenhuma)", t):
                return {"intent": "cancelado"}
            return intent
        _PENDENTE.pop(sessao, None)

    from services import info_tempo_real as info
    from services import lembretes
    from services import ti
    from services import pentest_voz
    c = Frase(fala.comeco(message))               # sem "mano, voce pode..."
    f = Frase(fala.enxuta(message))               # e sem o "aí, pra mim" do fim
    e = f.t
    original = re.sub(r"\s+", " ", c.o).strip()   # mesmas posicoes que c.t, com acento
    intent = (_r_ajuda(t) or _r_meu_nome(t) or pentest_voz.entender(t, original=message) or ti.entender(t, original=message)
              or _r_desfazer(t) or _r_desfazer(e) or _r_rotina(t) or _r_abrir_e_tocar(f) or lembretes.entender(c.t, original=original)
              or _r_hora(t) or _r_hora(e) or _r_midia(t) or _r_midia(e) or _r_volume(e) or _r_tocar(f) or _r_abrir(f) or info.entender(e))
    if intent and intent["intent"] == "rotina" and intent["tipo"] == "manha":
        _PENDENTE[sessao] = {"intent": {"intent": "confirmar_musica",
                                        "busca": os.getenv("JARVIS_PLAYLIST_BOM_DIA") or "bom dia"},
                             "ate": time.time() + _PENDENTE_TTL}
    if intent and intent["intent"] == "perguntar_quando":
        dia = " amanhã" if intent.get("amanha") else ""
        if intent.get("data"):
            d = datetime.fromisoformat(intent["data"])
            dia = f" de {_DIAS[d.weekday()]}, dia {d.day},"
        pergunta = (f"A que horas{dia} devo lembrar o senhor?" if intent.get("sem_texto")
                    else f"Quando{dia} devo lembrar o senhor de {intent['texto']}?")
        return _perguntar(sessao, {"intent": "lembrete_criar", "texto": intent["texto"], "timer": False,
                                   "amanha": intent.get("amanha", False), "dias": intent.get("dias", ""),
                                   **({"data": intent["data"]} if intent.get("data") else {})}, pergunta)
    if not intent and usar_llm and _CARA_DE_COMANDO.search(t) and not _PERGUNTA.match(t):
        intent = _nlu_llm(message)
        if intent:
            log.info("[CMD] NLU do modelo: %r -> %s", message, intent)

    if intent and intent["intent"] == "tocar" and intent.get("busca"):
        b = _limpar_busca(intent["busca"])
        if re.fullmatch(r"(?:a |o |uma |um )?(?:musica|música|musicas|som|algo|alguma coisa|qualquer coisa)?", _norm(b)):
            b = ""
        intent["busca"] = b
    if intent and intent["intent"] == "tocar" and not intent.get("busca"):
        onde = {"spotify": " no Spotify", "youtube": " no YouTube"}.get(intent.get("plataforma") or "", "")
        return _perguntar(sessao, intent, f"Qual música{onde}, senhor?")
    return intent


# ── Executar ──────────────────────────────────────────────────────────────────

_mpris_bloqueado = False  # AppArmor (Spotify snap) recusou o ultimo comando


def _players() -> list[str]:
    r = _run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
              "--object-path", "/org/freedesktop/DBus",
              "--method", "org.freedesktop.DBus.ListNames"])
    if not r or r.returncode != 0:
        return []
    nomes = re.findall(r"'(org\.mpris\.MediaPlayer2\.[^']+)'", r.stdout)
    return sorted(nomes, key=lambda n: (0 if "spotify" in n else 1, n))


def _mpris(metodo: str) -> bool:
    players = _players()
    if not players:
        return False
    alvo = players[0]
    for p in players:  # quem esta tocando agora tem prioridade
        r = _run(["gdbus", "call", "--session", "--dest", p, "--object-path",
                  "/org/mpris/MediaPlayer2", "--method", "org.freedesktop.DBus.Properties.Get",
                  "org.mpris.MediaPlayer2.Player", "PlaybackStatus"])
        if r and "Playing" in r.stdout:
            alvo = p
            break
    r = _run(["gdbus", "call", "--session", "--dest", alvo, "--object-path",
              "/org/mpris/MediaPlayer2", "--method", f"org.mpris.MediaPlayer2.Player.{metodo}"])
    global _mpris_bloqueado
    _mpris_bloqueado = bool(r and r.returncode != 0 and "AccessDenied" in (r.stderr or ""))
    return bool(r and r.returncode == 0)


def _primeiro_video_youtube(busca: str) -> tuple[str, str] | None:
    try:
        import httpx
        r = httpx.get("https://www.youtube.com/results", params={"search_query": busca},
                      headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "pt-BR"},
                      timeout=6.0, follow_redirects=True)
        m = re.search(r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})".{0,1500}?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', r.text, re.S)
        if m:
            return m.group(1), json.loads(f'"{m.group(2)}"')
        m = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', r.text)
        return (m.group(1), busca) if m else None
    except Exception as exc:
        log.warning("[CMD] busca no YouTube falhou: %s", exc)
        return None


# Pedido de genero/clima ("toca um rock", "coloca musica pra estudar") vira
# playlist: como faixa, "rock" tocava uma musica chamada "ROCK".
_GENEROS = re.compile(
    r"^(?:musica |musicas |som )?(?:de |do |da |pra |para )?(rock|rock nacional|sertanejo|sertanejo universitario|"
    r"pagode|funk|samba|mpb|forro|piseiro|arrocha|rap|rap nacional|trap|hip hop|pop|pop rock|eletronica|"
    r"lofi|lo-fi|jazz|blues|gospel|louvor|worship|reggae|axe|metal|classica|piano|relaxante|relaxar|"
    r"academia|treino|estudar|estudo|foco|concentracao|dormir|natal|anos 80|anos 90|flashback|"
    r"internacional|nacional|romantica|romanticas|kpop|k-pop|reggaeton)$")


def _nome_falado(nome: str) -> str:
    """Nome curto para a voz: sem emoji, sem "| MAIS TOCADAS | ...", sem "- Ao Vivo"."""
    n = re.split(r"\s[|•·]\s|\s-\s(?=ao vivo|remaster|live|versao|ver\.)", nome, maxsplit=1, flags=re.I)[0]
    n = re.sub(r"[^\w\s'&/.,!?()-]", "", n).strip(" -|")
    n = re.sub(r"\s+", " ", n)
    if len(n) > 45:
        n = n[:45].rsplit(" ", 1)[0]
    return n or nome[:45]


def _eh_genero(busca: str) -> bool:
    return bool(_GENEROS.match(_norm(busca)))


def _semelhanca(busca: str, achado: dict) -> float:
    from difflib import SequenceMatcher
    b = _norm(busca)
    return max(SequenceMatcher(None, b, _norm(x)).ratio()
               for x in (achado["nome"], achado.get("artista", ""), f"{achado['nome']} {achado.get('artista', '')}"))


def _corrigir_nome_musica(busca: str) -> str | None:
    """Nome de musica/artista que o reconhecimento de voz escreveu errado ->
    grafia real ("imagem de dragos" -> "Imagine Dragons")."""
    if os.getenv("JARVIS_NLU_LLM", "1") == "0":
        return None
    try:
        import httpx
        from ai.client import ollama_url, payload
        r = httpx.post(f"{ollama_url()}/api/chat", json=payload([
            {"role": "system", "content": (
                "O texto veio de reconhecimento de voz em português e é o nome de uma música ou artista, "
                "possivelmente escrito errado (nomes em inglês viram palavras em português). "
                "Responda o nome real mais provável em JSON {\"nome\": \"...\"}. "
                "Exemplos: \"imagem de dragos\" -> Imagine Dragons; \"codeplay\" -> Coldplay; "
                "\"rujuleu\" -> Ruja o Leão; \"bohemian rapsódia\" -> Bohemian Rhapsody. "
                "Se já estiver certo, repita.")},
            {"role": "user", "content": busca}], json_mode=True, temperature=0, num_predict=40), timeout=8)
        return str(json.loads(r.json()["message"]["content"]).get("nome") or "").strip() or None
    except Exception as e:
        log.warning("[CMD] correcao do nome falhou: %s", e)
        return None


def _x_tocar(i: dict) -> str:
    from services import spotify_control as sp
    busca, plat = i["busca"], i.get("plataforma")
    if i.get("tipo") != "playlist" and _eh_genero(busca):
        i = {**i, "tipo": "playlist"}
    if plat is None:
        plat = "spotify" if (sp.configurado() and sp.instalado()) else "youtube"

    if plat == "spotify":
        if sp.configurado():
            tipo_busca = "playlist" if i.get("tipo") == "playlist" else "track"
            achado = sp.buscar(busca, tipo_busca)
            # Resultado pouco parecido com o que foi ouvido = provavel erro do
            # Whisper no nome ("imagem de dragos" -> tocava "Generalissima").
            # O modelo local corrige o nome e busca de novo.
            if tipo_busca == "track" and (not achado or _semelhanca(busca, achado) < 0.45):
                corrigido = _corrigir_nome_musica(busca)
                if corrigido and _norm(corrigido) != _norm(busca):
                    novo = sp.buscar(corrigido, tipo_busca)
                    if novo and (not achado or _semelhanca(corrigido, novo) > _semelhanca(busca, achado)):
                        log.info("[CMD] nome corrigido: %r -> %r", busca, corrigido)
                        achado, busca = novo, corrigido
            if not achado:
                return f"Não encontrei {busca} no Spotify, senhor."
            nome = _nome_falado(achado["nome"])
            if i.get("tipo") == "playlist":
                nome, de = f"a playlist {nome}", ""
            else:
                de = f", de {achado['artista']}" if achado.get("artista") else ""
            achado = {**achado, "nome": nome}
            if sp.tocar_uri(achado["uri"]):
                return f"Tocando {achado['nome']}{de}, no Spotify."
            if sp.bloqueado_pelo_apparmor() and sp.abrir_uri_no_app(achado["uri"]):
                return (f"Abri {achado['nome']}{de} no Spotify; aperte o play. Para eu tocar sozinho, "
                        f"inicie a Sexta-Feira por um terminal normal, fora do VS Code.")
            return "O Spotify não respondeu ao comando de tocar, senhor."
        if sp.instalado() and sp.abrir_busca(busca):
            return (f"Abri {busca} no Spotify. Para eu tocar direto, falta conectar a API do "
                    f"Spotify; por enquanto, escolha a música na tela.")
        plat = "youtube"

    v = _primeiro_video_youtube(busca)
    if v:
        _abrir_url(f"https://www.youtube.com/watch?v={v[0]}&autoplay=1")
        return f"Tocando {v[1]}, no YouTube."
    _abrir_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote(busca))
    return f"Abri a busca de {busca} no YouTube, senhor."


_PASTAS = {
    "downloads": "Downloads", "download": "Downloads", "documentos": "Documentos", "documents": "Documents",
    "imagens": "Imagens", "fotos": "Imagens", "musicas": "Música", "musica": "Música", "videos": "Vídeos",
    "area de trabalho": "Área de trabalho", "desktop": "Área de trabalho", "pasta pessoal": "", "home": "",
    "projetos": "projetos", "projeto jarvis": "projetos/JARVIS", "jarvis": "projetos/JARVIS",
}

# Paineis do GNOME: "abre as configuracoes de wifi"
_CONFIGS = {
    "wifi": "wifi", "wi-fi": "wifi", "rede": "network", "internet": "network", "bluetooth": "bluetooth",
    "som": "sound", "audio": "sound", "tela": "display", "monitor": "display", "energia": "power",
    "bateria": "power", "teclado": "keyboard", "mouse": "mouse", "impressora": "printers",
    "notificacoes": "notifications", "aparencia": "ubuntu", "papel de parede": "background",
    "usuarios": "users", "data e hora": "datetime",
}


def _apps_instalados() -> list[tuple[str, str, str]]:
    """[(id .desktop, Name, Keywords+GenericName)] dos apps visiveis no menu."""
    if not hasattr(_apps_instalados, "_cache") or _apps_instalados._cache[0] < time.time() - 300:
        apps = []
        for d in _DIRS_DESKTOP:
            if not d.is_dir():
                continue
            for f in d.glob("*.desktop"):
                try:
                    txt = f.read_text(errors="ignore")
                except OSError:
                    continue
                if re.search(r"^NoDisplay=true", txt, re.M) or re.search(r"^Type=(?!Application)", txt, re.M):
                    continue
                nome = re.search(r"^Name=(.+)$", txt, re.M)
                extra = " ".join(re.findall(r"^(?:GenericName|Keywords)=(.+)$", txt, re.M))
                if nome:
                    apps.append((f.stem, _norm(nome.group(1)), _norm(extra)))
        _apps_instalados._cache = (time.time(), apps)
    return _apps_instalados._cache[1]


def _achar_app(alvo: str) -> tuple[str, str] | None:
    """Melhor app instalado para o nome falado: exato > contem > parecido.
    "visual studio" acha "Visual Studio Code"; "navegador" acha pelo GenericName."""
    from difflib import SequenceMatcher
    for c in _APPS.get(alvo, []):
        for d in _DIRS_DESKTOP:
            if (d / f"{c}.desktop").exists():
                return c, alvo
    melhor, nota_max = None, 0.0
    for app_id, nome, extra in _apps_instalados():
        if nome == alvo:
            return app_id, nome
        nota = SequenceMatcher(None, alvo, nome).ratio()
        if alvo in nome.split() or (len(alvo) >= 4 and nome.startswith(alvo)) or (len(alvo) >= 5 and alvo in nome):
            nota = max(nota, 0.9)
        elif alvo and alvo in extra.split():
            nota = max(nota, 0.75)
        if nota > nota_max:
            melhor, nota_max = (app_id, nome), nota
    return melhor if nota_max >= 0.72 else None


def _x_abrir(i: dict) -> str:
    """Abre o que for pedido. Nunca recusa: sem app, pasta ou site conhecido,
    pesquisa o nome no navegador ("abre o GitHub" antes caia no modelo, que
    respondia "nao posso abrir aplicativos")."""
    alvo = re.sub(r"^(?:o|a|os|as)\s+", "", i["alvo"].strip())
    alvo = re.sub(r"\s+(?:pra mim|para mim|ai|agora|por favor)$", "", alvo)

    if alvo in _SITES:
        _abrir_url(_SITES[alvo])
        return f"Abrindo {alvo}, senhor."

    m = re.match(r"^(?:as )?(?:configuracoes|configuracao|ajustes)(?: de| do| da)? ?(.*)$", alvo)
    if m and shutil.which("gnome-control-center"):
        painel = _CONFIGS.get(m.group(1).strip(), "")
        _spawn(["gnome-control-center"] + ([painel] if painel else []))
        return f"Abrindo as configurações{(' de ' + m.group(1)) if painel else ''}, senhor."

    pasta = re.sub(r"^(?:a )?pasta (?:de |do |da )?", "", alvo)
    if pasta in _PASTAS or alvo.startswith("pasta "):
        caminho = Path.home() / _PASTAS.get(pasta, pasta)
        if caminho.is_dir():
            _spawn(["xdg-open", str(caminho)])
            return f"Abrindo a pasta {pasta or 'pessoal'}, senhor."

    app = _achar_app(alvo)
    if app and shutil.which("gtk-launch") and _spawn(["gtk-launch", app[0]]):
        return f"Abrindo {alvo}, senhor."
    for c in _APPS.get(alvo, [alvo, alvo.replace(" ", "-")]):
        if shutil.which(c) and _spawn([c]):
            return f"Abrindo {alvo}, senhor."

    if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.(com|com\.br|org|net|io|dev|br|app|ai|gov\.br)", alvo):
        _abrir_url(f"https://{alvo}")
        return f"Abrindo {alvo}, senhor."
    # Nome de servico conhecido sem ser app ("netflix", "chatgpt", "github"...)
    # ou qualquer outra coisa: busca no navegador; o 1o resultado costuma ser o site.
    _abrir_url("https://www.google.com/search?q=" + urllib.parse.quote(alvo))
    return f"Não achei um aplicativo chamado {alvo}; abri a pesquisa no navegador, senhor."


def _x_volume(i: dict) -> str | None:
    if not shutil.which("wpctl"):
        return "Não consigo controlar o volume nesta máquina, senhor."
    sink = "@DEFAULT_AUDIO_SINK@"
    if "nivel" in i:
        _run(["wpctl", "set-mute", sink, "0"])
        _run(["wpctl", "set-volume", sink, f"{i['nivel']}%"])
        return f"Volume em {i['nivel']}%."
    if "delta" in i:
        if i["delta"] > 0:
            _run(["wpctl", "set-mute", sink, "0"])
            _run(["wpctl", "set-volume", "-l", "1.0", sink, "10%+"])
            return "Volume aumentado."
        _run(["wpctl", "set-volume", sink, "10%-"])
        return "Volume reduzido."
    _run(["wpctl", "set-mute", sink, "1" if i.get("mudo") else "0"])
    return "Som desligado." if i.get("mudo") else "Som ligado."


# As acoes que da para desfazer ficam em services/pilha_desfazer. `_DESFAZER`
# continua existindo (ver _Modulo, no fim): ler = a mais recente; escrever = empilhar.
TROCA_FAIXA_S = 180       # depois disso a faixa ja mudou sozinha: "voltar" cairia em outra

def _guardar_volta(d: dict, assunto: str) -> None:
    pilha.guardar(d, assunto, direta=True)


def _volume_atual() -> tuple[float, bool] | None:
    r = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    m = re.search(r"Volume:\s*([\d.]+)(\s*\[MUTED\])?", r.stdout if r else "")
    return (float(m.group(1)), bool(m.group(2))) if m else None


def _status_midia() -> str | None:
    """"tocando", "parado" ou None (nao da para saber)."""
    achou = None
    for p in _players():
        r = _run(["gdbus", "call", "--session", "--dest", p, "--object-path",
                  "/org/mpris/MediaPlayer2", "--method", "org.freedesktop.DBus.Properties.Get",
                  "org.mpris.MediaPlayer2.Player", "PlaybackStatus"])
        if r and "Playing" in r.stdout:
            return "tocando"
        if r and re.search(r"Paused|Stopped", r.stdout):
            achou = "parado"
    return achou


def _ativos() -> dict[int, tuple]:
    """Lembretes de pe: id -> (texto, quando, dias)."""
    from services import lembretes
    with lembretes._conn() as c:
        return {r[0]: r[1:] for r in c.execute("SELECT id, texto, quando, dias FROM lembretes WHERE feito=0")}


def _x_desfazer(i: dict | None = None) -> str:
    i = i or {}
    if i.get("forcar"):
        r = pilha.recusada()
        return _desfazer_volta(*r, forcar=True)[1] if r else "Desfazer o quê, senhor? Diga, por exemplo: desfaz o lembrete."
    sobre, quantas = i.get("sobre"), max(1, min(pilha.MAX, i.get("quantas", 1)))
    if not sobre and quantas == 1:
        v = pilha.ultima()
        if v:
            return _desfazer_volta(v)[1]
        return _desfazer_lembrete_solto() or "Não há nada para desfazer, senhor."
    feitas, recusas = [], []
    while len(feitas) + len(recusas) < quantas:
        if sobre:
            alvo = pilha.achar(sobre)
        else:
            v = pilha.ultima()
            alvo = (v, len(v.registros) - 1) if v else None
        if not alvo:
            break
        ok, txt = _desfazer_volta(*alvo)
        (feitas if ok else recusas).append(txt)
        if alvo[0].velha():                      # recusada por ser antiga: o resto e mais antigo ainda
            break
    if not feitas and not recusas:
        v = pilha.ultima()
        dica = f" A última ação que dá para desfazer é: {v.assunto()}." if v and v.assunto() else ""
        return (f"Não achei nada sobre {sobre} para desfazer, senhor.{dica}" if sobre else "Não há nada para desfazer, senhor.")
    if quantas == 1:
        return (feitas or recusas)[0]
    partes = [re.sub(r"^Desfeito[:.,]?\s*|\.$", "", x) or "a última ação" for x in feitas]
    txt = f"Desfiz {len(feitas)}, senhor: {'; '.join(partes)}." if feitas else ""
    if not recusas and len(feitas) < quantas:
        txt += " Não havia mais nada para desfazer."
    return " ".join(x for x in (txt, *recusas) if x)


def _desfazer_lembrete_solto() -> str | None:
    """Lembrete criado fora daqui (nao esta na pilha), se for recente."""
    from services import lembretes
    with lembretes._conn() as c:
        r = c.execute("SELECT criado FROM lembretes WHERE id=?", (lembretes.ultimo_id,)).fetchone()
    return lembretes.desfazer_ultimo() if r and time.time() - r[0] < pilha.VALE_S else None


def _desfazer_volta(v: "pilha.Volta", k: int | None = None, forcar: bool = False) -> tuple[bool, str]:
    """Desfaz um pedido da pilha (ou so a parte k) e anota no historico."""
    if v.velha() and not forcar:
        pilha.recusar(v, k)
        h = datetime.fromtimestamp(v.ts)
        oque = f" ({v.assunto(k)})" if v.assunto(k) else ""
        return False, (f"Isso foi às {h.hour}h{h.minute:02d}{oque}, há mais de meia hora, então não desfiz. "
                       "Se quiser, diga: desfaz mesmo assim.")
    nome = v.assunto(k)
    tirada = pilha.tirar(v, k)
    if not tirada:
        return False, "Isso já foi desfeito, senhor."
    d, registros = tirada
    deu, txt = _voltar(d)
    if txt == "Desfeito, senhor." and nome:       # a ferramenta nao diz o que voltou
        txt = f"Desfeito, senhor: {nome}."
    ok = all(deu)
    try:
        from features import actionlog
        actionlog.record("friday", "desfazer", {"de": [r for r, bom in zip(registros, deu) if r and bom],
                                                "resultado": txt, "via": "regra"}, dry_run=False, ok=ok)
    except Exception as e:
        log.debug("[CMD] registro do desfazer: %s", e)
    return ok, txt


def desfazer_registro(rid: int) -> tuple[bool, str]:
    """Botao "Desfazer" de uma linha do historico."""
    alvo = pilha.do_registro(rid)
    if not alvo:
        return False, "Essa ação não dá mais para desfazer, senhor."
    return _desfazer_volta(*alvo)


def _desfazer(d: dict) -> str:
    return _voltar(d)[1]


def _voltar(d: dict) -> tuple[list[bool], str]:
    """Desfaz de verdade. Se algo mudou depois da acao, nao mexe e explica.
    -> (deu certo?, para cada parte; frase)."""
    if d["tipo"] == "ferramentas":       # varias acoes de um pedido so (services/agir.py)
        deu, motivos = [], []
        for volta in reversed(d["dados"]):
            try:
                r = volta()
                if isinstance(r, str) and not r.startswith("Desfeito"):
                    motivos.append(r)
                deu.insert(0, not isinstance(r, str) or r.startswith("Desfeito"))
            except Exception as e:
                deu.insert(0, False)
                motivos.append(f"{e}." if isinstance(e, RuntimeError) else "")
                log.warning("[CMD] desfazer: %s", e)
        n = len(deu)
        if not all(deu):
            porque = " ".join(m[0].upper() + m[1:] for m in motivos if m)
            return deu, f"Desfiz {sum(deu)} de {n} ações, senhor. {porque}".strip()
        return deu, "Desfeito, senhor." if n == 1 else f"Desfeito: voltei as {n} ações, senhor."
    pilha.esquecer(d)
    ok, txt = _voltar_uma(d["tipo"], d["dados"], d)
    return [ok], txt


def _voltar_uma(tipo: str, dados, d: dict) -> tuple[bool, str]:
    from services import lembretes
    if tipo == "volume":
        vol, mudo = dados
        agora, depois = _volume_atual(), d.get("depois")
        if agora and depois and agora != depois:
            return False, f"O volume mudou depois disso (está em {round(agora[0] * 100)}%), então não mexi, senhor."
        r = _run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{vol:.2f}"])
        _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if mudo else "0"])
        if not r or r.returncode != 0:
            return False, "Não consegui voltar o volume, senhor."
        return True, f"Desfeito: volume de volta a {round(vol * 100)}%."
    if tipo in ("midia", "tocar"):
        metodo = {"Pause": "Play", "Play": "Pause", "Next": "Previous", "Previous": "Next"}[dados] if tipo == "midia" else "Pause"
        status = _status_midia()
        if metodo == "Play" and status == "tocando":
            return False, "A música já voltou a tocar, senhor."
        if metodo == "Pause" and status == "parado":
            return False, "A música já está parada, senhor."
        if dados in ("Next", "Previous") and time.time() - d.get("quando", time.time()) > TROCA_FAIXA_S:
            return False, "Já passou tempo demais e a faixa deve ter mudado sozinha, então não mexi, senhor."
        if not _mpris(metodo):
            return False, "Não consegui: o tocador de música não respondeu, senhor."
        return True, "Desfeito: parei a música." if tipo == "tocar" else "Desfeito."
    if tipo == "lembrete":
        era, atual = d.get("era"), _ativos().get(dados)
        if atual and era and not era[2] and atual != era:
            return False, f"O lembrete de {atual[0]} foi alterado depois, então não cancelei, senhor."
        lembretes.ultimo_id = dados
        r = lembretes.desfazer_ultimo()
        return bool(r), r or "Esse lembrete já não existe, senhor."
    if tipo == "lembrete_cancelado":
        valem = [i for i, (_, quando, dias) in dados.items() if dias or quando > time.time()]
        if not valem:
            return False, "O horário desse lembrete já passou, então não voltei ele, senhor."
        with lembretes._conn() as c:
            c.executemany("UPDATE lembretes SET feito=0 WHERE id=? AND feito=2", [(i,) for i in valem])
        textos = [dados[i][0] for i in valem if i in _ativos()]
        if not textos:
            return False, "Não consegui voltar esse lembrete, senhor."
        return True, (f"Desfeito: o lembrete de {textos[0]} está de volta." if len(textos) == 1
                      else f"Desfeito: {len(textos)} lembretes de volta.")
    return False, "Não há nada para desfazer, senhor."


def executar(i: dict) -> str | dict | None:
    it = i["intent"]
    if it == "desfazer":
        return _x_desfazer(i)
    if it == "hora":
        now = datetime.now()
        return (f"São {now.hour} horas em ponto, senhor." if now.minute == 0
                else f"São {now.hour}h{now.minute:02d}, senhor.")
    if it == "data":
        now = datetime.now()
        return f"Hoje é {_DIAS[now.weekday()]}, {now.day} de {_MESES[now.month - 1]} de {now.year}, senhor."
    if it == "perguntar":
        return i["texto"]
    if it == "ajuda":
        if i.get("sobre") == "sites":
            return ("Crio sites e aplicativos para o senhor, aqui no PC. Diga, por exemplo: cria um site para a "
                    "barbearia tal, com preços e WhatsApp; ou faz um app de lista de tarefas. Depois é só pedir ajustes: "
                    "muda as cores para preto e dourado, adiciona uma seção de contato, ou volta a versão anterior. "
                    "Também escrevo programas testados em Python ou Node: cria um script em Python que organiza "
                    "meus downloads, ou faz uma API de tarefas; e depois roda os testes do projeto quando quiser.")
        return ("Posso abrir aplicativos e sites, tocar música no Spotify e no YouTube, controlar volume e mídia, "
                "criar lembretes e timers, dizer clima, cotações e notícias, responder perguntas, "
                "criar sites e aplicativos, escrever programas em Python ou Node já testados, e cuidar da "
                "segurança e da TI: verificar o PC, a rede de casa, portas e sites. "
                "Também faço a rotina de bom dia. É só pedir, senhor.")
    if it == "meu_nome":
        nome = _nome_do_dono()
        return (f"O senhor é o {nome}." if nome else
                "Ainda não sei o nome do senhor. Diga: meu nome é, e o seu nome.")
    if it == "cancelado":
        return "Tudo bem, senhor."
    if it.startswith("revisao_"):
        from services import revisao
        return revisao.executar(i)
    if it == "rotina":
        return _x_rotina(i.get("tipo", "manha"))
    if it.startswith("lembrete_"):
        from services import lembretes
        if it == "lembrete_criar":
            r = lembretes.criar(i["texto"], i["quando"], i.get("timer", False), i.get("dias", ""))
            novo = lembretes.ultimo_id
            _guardar_volta({"tipo": "lembrete", "dados": novo, "era": _ativos().get(novo)}, f"lembrete: {i['texto']}")
            return r
        if it == "lembrete_listar":
            return lembretes.listar()
        if it in ("lembrete_feito", "lembrete_pulado", "lembrete_adiar"):
            antes = lembretes.ultimo_id
            r = lembretes.responder_disparo(i)
            if lembretes.ultimo_id not in (None, antes):         # adiar cria outro lembrete
                novo = lembretes.ultimo_id
                _guardar_volta({"tipo": "lembrete", "dados": novo}, f"lembrete: {_ativos().get(novo, ('',))[0]}")
            return r
        if it == "lembrete_historico":
            return lembretes.historico_da_semana()
        if it == "lembrete_hoje":
            dia = i.get("dia")
            if dia == "semana":
                txt = lembretes.rotina_da_semana(i.get("dias") or "0123456", com_datas=bool(i.get("com_datas")))
                if len(txt) <= 400:
                    return txt
                # a semana inteira falada leva minutos: a lista fica na tela
                return {"card": re.sub(r"(?<=\d)\. (?=[A-ZÀ-Ú])", ".\n\n", re.sub(r"(?<=\d); ", ";\n", txt)),
                        "fala": f"{lembretes.rotina_de_hoje()} A semana completa está na tela, senhor."[:400]}
            hoje_ = datetime.now()
            if dia == "amanha":
                return lembretes.rotina_do_dia(hoje_ + timedelta(days=1))
            if dia and dia.isdigit():
                return lembretes.rotina_do_dia(hoje_ + timedelta(days=(int(dia) - hoje_.weekday()) % 7))
            return lembretes.rotina_de_hoje()
        antes = _ativos()
        r = lembretes.cancelar(i.get("sobre"), i.get("todos", False))
        depois = _ativos()
        sairam = {k: v for k, v in antes.items() if k not in depois}
        if sairam:
            _guardar_volta({"tipo": "lembrete_cancelado", "dados": sairam},
                           "lembrete cancelado: " + "; ".join(v[0] for v in sairam.values())[:120])
        return r
    if it in ("clima", "cotacao", "noticias"):
        from services import info_tempo_real as info
        try:
            if it == "clima":
                return info.clima(i.get("cidade"), i.get("dia", 0))
            if it == "cotacao":
                return info.cotacao(i.get("moedas") or [])
            return info.manchetes(i.get("tema", ""))[0]
        except Exception as e:
            log.warning("[CMD] %s indisponivel: %s", it, e)
            return "Não consegui acessar essa informação agora, senhor. Verifique a internet."
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return None
    if it == "pentest_voz":
        from services import pentest_voz
        return pentest_voz.executar(i)
    if it.startswith("ti_"):
        from services import ti
        return ti.executar(i)
    if it == "programar" or it.startswith("programador_"):
        from services import construtor, programador
        return programador.executar(i, avisar=construtor.avisar)
    if it == "construir" or it.startswith("construtor_"):
        from services import construtor
        return construtor.executar(i, avisar=construtor.avisar)
    if it == "midia":
        metodo = {"pausar": "Pause", "continuar": "Play", "proxima": "Next", "anterior": "Previous"}[i["acao"]]
        if _mpris(metodo):
            _guardar_volta({"tipo": "midia", "dados": metodo, "quando": time.time()}, f"música: {i['acao']}")
            return {"pausar": "Pausado.", "continuar": "Continuando.", "proxima": "Próxima.",
                    "anterior": "Voltando uma."}[i["acao"]]
        if _mpris_bloqueado:
            return ("O Spotify recusou o comando, senhor: a Sexta-Feira foi iniciada de dentro do VS Code. "
                    "Inicie por um terminal normal.")
        return "Não há nenhum player de mídia aberto, senhor."
    if it == "volume":
        antes = _volume_atual()
        r = _x_volume(i)
        if antes:
            _guardar_volta({"tipo": "volume", "dados": antes, "depois": _volume_atual()}, "volume")
        return r
    if it == "tocar":
        r = _x_tocar(i)
        if r and r.startswith("Tocando"):
            _guardar_volta({"tipo": "tocar", "dados": None}, f"música: {i['busca']}")
        return r
    if it == "abrir":
        return _x_abrir(i)
    return None


# Intencoes que fazem alguma coisa (as outras so respondem) e vao para o historico.
_ACOES = frozenset({"tocar", "midia", "volume", "abrir", "lembrete_criar", "lembrete_cancelar", "lembrete_feito",
                    "lembrete_pulado", "lembrete_adiar", "construir", "construtor_editar", "construtor_desfazer",
                    "construtor_abrir", "programar", "programador_editar", "programador_testar", "pentest_voz",
                    "ti_rede", "ti_portas", "ti_site", "ti_auditoria"})
_NAO_DEU = re.compile(r"^(?:n[aã]o |nenhum|o spotify (?:recusou|n[aã]o respondeu))", re.I)


def _registrar(i: dict, r: str | dict | None) -> int | None:
    """Anota a acao da regra fixa. So try_command chama: o que vem por ferramenta
    passa direto por executar() e ja e anotado em services/ferramentas."""
    txt = str((r.get("card") or r.get("fala") or "") if isinstance(r, dict) else r or "").strip()
    if i["intent"] not in _ACOES or not txt or txt.endswith("?"):       # pergunta de volta: nada foi feito
        return None
    try:
        from features import actionlog
        args = {k: v[:200] if isinstance(v, str) else v for k, v in i.items() if k != "intent"}
        return actionlog.record("friday", i["intent"], {"argumentos": args, "resultado": txt[:500], "via": "regra"},
                                dry_run=False, ok=not _NAO_DEU.match(txt))
    except Exception as e:
        log.debug("[CMD] registro: %s", e)
        return None


def try_command(message: str, sessao: str = "default") -> str | dict | None:
    """Resposta pronta se a mensagem for um comando de PC; senao None."""
    desktop = os.getenv("JARVIS_NO_DESKTOP") != "1"
    i = entender(message, sessao, usar_llm=desktop)
    if not i:
        return None
    from extras import permissoes as px
    if (q := px.da_regra(i, sessao, message)):               # "sempre pergunta antes de abrir programas"
        return {"card": q[0], "fala": q[1]}
    antes = pilha.ultima()
    try:
        r = executar(i)
    except Exception as e:
        _registrar(i, f"Não deu certo: {type(e).__name__}.")
        raise
    if r:
        log.info("[CMD] %r -> %s -> %s", message, i, r)
    registro, volta = _registrar(i, r), pilha.ultima()
    if volta is not None and volta is not antes and volta.direta:
        volta.registros, volta.direta = [registro], False
    return r


class _Modulo(types.ModuleType):
    """`ca._DESFAZER = {...}` empilha e `ca._DESFAZER = None` esvazia: agir.py,
    os extras e os testes escrevem direto na variavel."""

    @property
    def _DESFAZER(self) -> dict | None:
        v = pilha.ultima()
        return v.d if v else None

    @_DESFAZER.setter
    def _DESFAZER(self, d: dict | None) -> None:
        if d is None:
            pilha.limpar()
        else:
            pilha.guardar(d)


sys.modules[__name__].__class__ = _Modulo
