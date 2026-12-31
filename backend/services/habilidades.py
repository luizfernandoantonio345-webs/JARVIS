"""
Habilidades aprendidas (camada C da docs/v6/ROADMAP.md, item 10).

Atalhos de fala: "Sexta-Feira, quando eu disser modo estudo, toca lo-fi no YouTube"
faz "modo estudo" virar "toca lo-fi no YouTube" antes de qualquer outra coisa.
O alvo passa pelo caminho normal (comandos, confirmacoes, modelo): o atalho
nao ganha poder nenhum que a frase original nao tinha.

O caderno tambem sugere atalhos sozinho: uma frase que falhou seguida, na
mesma sessao e em ate 2 min, por outra que deu certo num comando. Sugestao
so vira atalho quando o Senhor aprova ("Sexta-Feira, aprova o atalho").

Mesmo banco e mesma flag do conhecimento (JARVIS_CONHECIMENTO).
"""
from __future__ import annotations

import logging
import re
import time

from core.identidade import chamado
from services import caderno, conhecimento

log = logging.getLogger("jarvis.habilidades")

JANELA_SUGESTAO_S = 120

_SEP = r"(?:(?:é|e) (?:pra|para)|quer dizer|significa|(?:voc[eê]\s+)?(?:fa[cç]a|faz))"
# no texto original: o alvo guarda acentos e maiusculas (musica, sites...)
_ENSINAR = re.compile(
    r"^\s*(?:(?:ei|ok|oi|hey)\s+)?(?:(?:friday|jarvis)\b[\s,]*)?quando eu (?:disser|falar|pedir|mandar)\s+(.+?)"
    rf"\s*(?:,\s*(?:(?:{_SEP}|é)\s+)?|\s+{_SEP}\s+)(.+)$", re.I)
_ESQUECER = re.compile(r"^(?:esquece|esqueca|apaga|remove|tira) (?:o )?atalho (?:do |da |de )?(.+)$")
_LISTAR = re.compile(r"^(?:quais|que) (?:sao )?(?:os )?(?:atalhos|habilidades)(?: (?:que )?(?:voce )?(?:aprendeu|tem|sabe))?$")
_APROVAR = re.compile(r"^(?:aprova|aprovar|pode aprender|aprende) (?:o |esse |este |os )?(?:atalhos?|sugest\w+)$")


def _conn():
    c = caderno._conn()
    c.execute(
        "CREATE TABLE IF NOT EXISTS habilidades ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " ts REAL NOT NULL,"
        " gatilho TEXT NOT NULL,"       # frase normalizada (sem acento, sem 'jarvis')
        " fala TEXT NOT NULL,"          # como o Senhor disse
        " alvo TEXT NOT NULL,"
        " origem TEXT NOT NULL,"        # usuario | sugestao
        " ativo INTEGER NOT NULL DEFAULT 1,"
        " usos INTEGER NOT NULL DEFAULT 0)")
    return c


def _limpa(t: str) -> str:
    return (t or "").strip().strip("\"'“”.!?, ")


def _titulo() -> str:
    from config import get_config
    return get_config().user_title


def ensinar(gatilho: str, alvo: str, origem: str = "usuario") -> bool:
    g = caderno._norm(gatilho)
    if not g or not _limpa(alvo) or g == caderno._norm(alvo):
        return False
    c = _conn()
    try:
        c.execute("UPDATE habilidades SET ativo = 0 WHERE gatilho = ? AND ativo = 1", (g,))
        c.execute("INSERT INTO habilidades (ts, gatilho, fala, alvo, origem) VALUES (?, ?, ?, ?, ?)",
                  (time.time(), g, _limpa(gatilho), _limpa(alvo), origem))
        c.commit()
    finally:
        c.close()
    log.info("[HABILIDADE] %s -> %s (%s)", g, _limpa(alvo)[:60], origem)
    return True


def traduzir(texto: str) -> str | None:
    """Frase que e um atalho -> o alvo; senao None."""
    if not conhecimento.ligado():
        return None
    g = caderno._norm(texto)
    if not g:
        return None
    c = _conn()
    try:
        row = c.execute("SELECT id, alvo FROM habilidades WHERE gatilho = ? AND ativo = 1 AND origem != 'sugestao' "
                        "ORDER BY id DESC LIMIT 1", (g,)).fetchone()
        if row:
            c.execute("UPDATE habilidades SET usos = usos + 1 WHERE id = ?", (row[0],))
            c.commit()
    finally:
        c.close()
    return row[1] if row else None


def atalhos(incluir_sugestoes: bool = False) -> list[dict]:
    c = _conn()
    try:
        q = "SELECT fala, alvo, origem, usos FROM habilidades WHERE ativo = 1"
        if not incluir_sugestoes:
            q += " AND origem != 'sugestao'"
        return [{"fala": f, "alvo": a, "origem": o, "usos": u} for f, a, o, u in c.execute(q + " ORDER BY id")]
    finally:
        c.close()


def sugerir() -> int:
    """Le o caderno e guarda como sugestao: falhou -> logo depois deu certo num comando."""
    c = _conn()
    try:
        ja = {g for (g,) in c.execute("SELECT gatilho FROM habilidades WHERE ativo = 1")}
        rows = c.execute("SELECT sessao, ts, pergunta, caminho, resultado FROM experiencias "
                         "WHERE ts >= ? ORDER BY sessao, id", (time.time() - 30 * 86400,)).fetchall()
        novas = 0
        for a, b in zip(rows, rows[1:]):
            if a[0] != b[0] or b[1] - a[1] > JANELA_SUGESTAO_S:
                continue
            falhou = a[4] in ("repetida", "duvida", "nao_entendeu", "errado", "recusa")
            deu_certo = b[3] in ("comando", "v6") and b[4] == "neutro"
            g = caderno._norm(a[2])
            if falhou and deu_certo and g and g not in ja and len(g) <= 80:
                c.execute("INSERT INTO habilidades (ts, gatilho, fala, alvo, origem) VALUES (?, ?, ?, ?, 'sugestao')",
                          (time.time(), g, _limpa(a[2]), _limpa(b[2])))
                ja.add(g)
                novas += 1
        c.commit()
        return novas
    finally:
        c.close()


def aprovar_sugestoes() -> int:
    c = _conn()
    try:
        n = c.execute("UPDATE habilidades SET origem = 'sugestao_aprovada' WHERE origem = 'sugestao' AND ativo = 1").rowcount
        c.commit()
        return n
    finally:
        c.close()


def comando(texto: str) -> str | None:
    """Ensinar, listar, esquecer e aprovar atalhos por voz. Devolve a fala ou None."""
    if not conhecimento.ligado():
        return None
    texto = chamado(texto or "")
    t = caderno._norm(texto)
    m = _ENSINAR.match(texto)
    if m:
        gatilho, alvo = _limpa(m.group(1)), _limpa(m.group(2))
        if not ensinar(gatilho, alvo):
            return None
        return f"Entendido, {_titulo()}. Quando o senhor disser \"{gatilho}\", vou fazer: {alvo}."
    m = _ESQUECER.match(t)
    if m:
        c = _conn()
        try:
            n = c.execute("UPDATE habilidades SET ativo = 0 WHERE gatilho = ? AND ativo = 1",
                          (caderno._norm(m.group(1)),)).rowcount
            c.commit()
        finally:
            c.close()
        return (f"Atalho esquecido, {_titulo()}." if n else f"Não encontrei esse atalho, {_titulo()}.")
    if _LISTAR.match(t):
        sugeridas = sugerir()
        lista = atalhos()
        sug = [a for a in atalhos(True) if a["origem"] == "sugestao"]
        partes = []
        if lista:
            partes.append("Atalhos: " + "; ".join(f"\"{a['fala']}\" faz {a['alvo']}" for a in lista[:8]) + ".")
        if sug:
            partes.append(f"Tenho {len(sug)} sugestão(ões) tiradas dos meus erros, como \"{sug[0]['fala']}\" "
                          f"querer dizer {sug[0]['alvo']}. Diga \"aprova os atalhos\" para eu usar.")
        if not partes:
            return f"Ainda não aprendi atalhos, {_titulo()}. Diga, por exemplo: quando eu disser modo foco, toca lo-fi."
        log.debug("[HABILIDADE] %d sugestoes novas", sugeridas)
        return " ".join(partes)
    if _APROVAR.match(t):
        n = aprovar_sugestoes()
        return (f"Pronto, {_titulo()}: {n} atalho(s) aprovado(s)." if n
                else f"Não há sugestões para aprovar, {_titulo()}.")
    return None
