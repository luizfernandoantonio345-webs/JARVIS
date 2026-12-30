"""
Guarda de saída do modelo LOCAL — defesa em profundidade contra alucinação.

O modelo local (7B) às vezes produz artefatos inequivocamente inválidos:
endereços IP impossíveis (octeto > 255, fruto de invenção) e repetição em
loop da mesma palavra. Esta guarda corrige SÓ o que é comprovadamente
quebrado — nunca reescreve prosa legítima. Zero falso positivo é requisito:
um IP válido, uma versão, um número normal passam intactos.

A raiz da alucinação é tratada na persona (proibir encenar execução e inventar
dados). Isto aqui é a última linha de defesa, no ponto único por onde toda
resposta do modelo local passa (`_call_ollama`).
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger("jarvis.resposta_guard")

# 4 grupos decimais separados por ponto (candidato a IPv4). Sem lookbehind de
# palavra: o modelo às vezes gruda o IP numa palavra ("Levin192.761.0.1"), e
# queremos pegar isso também. IP válido (octetos <=255) passa intacto de qualquer
# forma — só o impossível é trocado.
_IPV4 = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?!\.?\d)")
# Mesma palavra (3+ letras) repetida 4+ vezes seguidas: loop típico de modelo pequeno.
_REPETICAO = re.compile(r"\b(\w{3,})(\s+\1\b){3,}", re.IGNORECASE)


def _ip_impossivel(m: re.Match) -> str:
    octetos = m.groups()
    if any(int(o) > 255 for o in octetos):
        log.info("guard: IP impossível removido da saída do modelo: %s", m.group(0))
        return "[endereço inválido]"
    return m.group(0)


def _colapsa_repeticao(m: re.Match) -> str:
    log.info("guard: repetição em loop colapsada: %r", m.group(0)[:40])
    return m.group(1)


def sanitizar(texto: str) -> str:
    """Limpa artefatos de alucinação inequívocos. Idempotente e sem efeito em texto são."""
    if not texto or not isinstance(texto, str):
        return texto
    out = _IPV4.sub(_ip_impossivel, texto)
    out = _REPETICAO.sub(_colapsa_repeticao, out)
    return out


# O Qwen 2.5 (modelo chines) as vezes troca de idioma no meio da frase
# ("Sim, senhor, é完全掌握..."). Han, kana e hangul nunca aparecem numa resposta
# em portugues, a nao ser que a pergunta seja sobre esses idiomas.
_OUTRO_ALFABETO = re.compile("[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uff60]")
_PERGUNTA_SOBRE_IDIOMA = re.compile(r"chin[eê]s|mandarim|canton[eê]s|japon[eê]s|coreano|kanji|hiragana|katakana|hangul",
                                    re.IGNORECASE)
SEM_PORTUGUES = "Desculpe, Senhor, me perdi no idioma. Pode repetir a pergunta?"
# Pedir a resposta de novo nao resolve: depois de "Sim, senhor, é" o qwen2.5
# escolhe 完全 ("completamente") quase sempre. Traduzir o trecho em chines,
# frase por frase, resolve (4 de 4 amostras reais).
TRADUZIR = "Você traduz frases do chinês para o português do Brasil. Responda só com a frase traduzida."
EXEMPLO_TRADUCAO = [{"role": "user", "content": "这需要时间和努力。"},
                    {"role": "assistant", "content": "Isso exige tempo e esforço."}]


def fora_do_portugues(texto: str) -> bool:
    return bool(_OUTRO_ALFABETO.search(texto or ""))


def pergunta_sobre_idioma(pergunta: str) -> bool:
    return bool(_PERGUNTA_SOBRE_IDIOMA.search(pergunta or ""))


# fim de frase: pontuacao chinesa, ! ?, quebra de linha ou ponto seguido de espaco
# (o "2.34" de uma versao nao corta a frase)
_FIM_FRASE = re.compile(r"[。！？!?\n]|\.(?=\s|$)")


def trechos_fora(texto: str) -> list[tuple[int, int, int]]:
    """(inicio da frase, inicio do chines, fim da frase) de cada frase com outro alfabeto.

    So essas frases mudam: o resto da resposta (listas, quebras de linha) fica igual."""
    trechos, pos = [], 0
    while (m := _OUTRO_ALFABETO.search(texto or "", pos)):
        ini = pos
        for p in _FIM_FRASE.finditer(texto, pos, m.start()):
            ini = p.end()
        fim_m = _FIM_FRASE.search(texto, m.start())
        fim = len(texto) if not fim_m else (fim_m.start() if fim_m.group() == "\n" else fim_m.end())
        trechos.append((ini, m.start(), fim))
        pos = fim
    return trechos


def juntar(comeco: str, traducao: str) -> str:
    """O portugues da frase + a traducao do trecho em chines ("como" + "Subproduto." -> "como subproduto.")."""
    if len(comeco.split()) < 4:       # "Sim, senhor, é" pendurado antes de uma frase inteira: sai
        return comeco[:len(comeco) - len(comeco.lstrip())] + traducao
    if traducao[:1].isupper() and traducao[1:2].islower():
        traducao = traducao[0].lower() + traducao[1:]
    ultima = comeco.split()[-1].lower()
    primeira, _, resto = traducao.partition(" ")
    if primeira.lower() == ultima and resto:       # "é" + "é totalmente..." -> uma vez so
        traducao = resto
    return comeco.rstrip() + " " + traducao


# O tradutor as vezes fala da traducao: "A tradução para o português é: ...".
_PREAMBULO = re.compile(r"^\s*(?:aqui est[aá] )?(?:a )?tradu[cç][aã]o(?: para o portugu[eê]s(?: do brasil)?)?"
                        r"(?: [eé])?\s*:\s*", re.IGNORECASE)
_META = re.compile(r"tradu[cç][aã]o|traduzid|\bchin[eê]s\b", re.IGNORECASE)


def limpar_traducao(texto: str) -> str | None:
    """Traducao sem o preambulo; None se ainda fala da traducao (pergunta de idioma nunca chega aqui)."""
    texto = _PREAMBULO.sub("", texto or "").strip()
    return None if not texto or _META.search(texto) else texto


_INGLES = frozenset("the and of to such with for is are which you your first this that from or include".split())


def parece_ingles(texto: str) -> bool:
    """O tradutor as vezes devolve em ingles: 'First, determine which technology stack...'."""
    palavras = re.findall(r"[a-zà-ú]+", (texto or "").lower())
    return len(palavras) >= 4 and sum(p in _INGLES for p in palavras) / len(palavras) >= 0.15
