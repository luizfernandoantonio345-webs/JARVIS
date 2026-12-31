"""A prova das 50: perguntas reais do Senhor, medidas toda semana.

As perguntas saem do caderno por regra (nada pessoal, nada que envelhece). Só
vale nota a que o Senhor aprovou. A conferência é por fatos (extras/_duvida),
nunca por texto igual, e tem três saídas: certa, errada e "não deu para conferir".
"""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import defaultdict

import extras
from extras._duvida.fatos import _palavras, mesmos_fatos, norm, tipo

log = logging.getLogger("jarvis.extras.qualidade")

TAMANHO, MINIMO = 50, 5
DIAS_LIDOS = 180
MAX_CERTA = 600
SEMANA_S = 7 * 86400
SESSAO = "prova-qualidade-"

_TABELAS = (
    "CREATE TABLE IF NOT EXISTS itens (id INTEGER PRIMARY KEY, ts REAL NOT NULL, pergunta TEXT NOT NULL, chave TEXT NOT NULL UNIQUE,"
    " certa TEXT NOT NULL, estado TEXT NOT NULL)",                                      # revisar | valendo | fora
    "CREATE TABLE IF NOT EXISTS rodadas (id INTEGER PRIMARY KEY, ts REAL NOT NULL, avisada INTEGER NOT NULL DEFAULT 0)",
    # guarda a resposta certa do dia: se o Senhor a mudou, comparar com a semana anterior seria injusto
    "CREATE TABLE IF NOT EXISTS notas (rodada INTEGER, item INTEGER, ok INTEGER, ms INTEGER, dada TEXT, certa TEXT, PRIMARY KEY (rodada, item))",
)
_rodando = threading.Lock()


def _banco():
    return extras.banco("qualidade", *_TABELAS)


# ── Escolher ─────────────────────────────────────────────────────────────────

_PERGUNTA = re.compile(r"^(?:quem|quando|onde|qua(?:l|is)|quant[oa]s?|o que|oq|por ?que|(?:para|pra) que|como|em (?:que|qual)|de que|que|"
                       r"(?:me )?expli(?:ca|que)|defin[ae]|cite|existe|e verdade)\b")
_ENVELHECE = re.compile(
    r"\b(?:hoje|ontem|amanha|agora|atual\w*|atualmente|ultim[oa]s?|recentes?|(?:est|ess|nest|ness)[ea] (?:semana|mes|ano)|20[2-9]\d|"
    r"prec[oa]s?|custa\w*|cotacao|dolar|euro|bitcoin|selic|inflacao|salario|taxa|imposto|clima|chov\w+|chuva|noticias?|placar|jog[oa]u?|campeao|"
    r"versao|lancament\w+|lancou|horas|que dia|presidente|vice|prefeit[oa]|governador\w*|ministr[oa]|papa|rei|ceo|tecnico|recordista|"
    r"populacao|idade|mais ric[oa]|melhor(?:es)?|pior(?:es)?|aberto|horario|transito)\b")
_INTIMO = re.compile(
    r"\b(?:estou|to|tenho|tomo|sinto|posso|devo|deveria|preciso|quero|vou|fui|fiz|ganho|gasto|trabalho|moro|ganhei|perdi|terminei|"
    r"nossa?|gente|remedios?|dor(?:es)?|sintomas?|doencas?|depressao|ansiedade|terapia|gravid\w+|sexo|sexual|divida|emprestimo|"
    r"compromissos?|agenda|lembretes?|tarefas?|reuniao|pastas?|arquivos?|projetos?|musica|playlist|"
    r"voces?|vc|friday|jarvis|seu nome|te|contigo)\b")
_SOBRA = re.compile(r"\s*Eu não tinha certeza e pesquisei.*$", re.S)


def serve(pergunta: str, resposta: str) -> bool:
    """Pergunta que se sustenta sozinha, sem nada pessoal e com a mesma resposta daqui a um ano."""
    from extras import duvida
    from features import actionlog
    from services import agir, base_pessoal, caderno, conhecimento, internet
    p = (pergunta or "").strip()
    if not 8 <= len(p) <= 200 or "\n" in p:
        return False
    t = duvida._CHAMADO.sub("", norm(p), count=1).rstrip(" ?.!")
    if not _PERGUNTA.match(t) or _ENVELHECE.search(t) or _INTIMO.search(t) or duvida._CONTEXTO.search(t) or duvida._MUDA.search(t):
        return False
    if any(caderno.tem_segredo(x) or actionlog._SIGILO.search(x) for x in (p, resposta or "")) or internet.precisa_internet(p):
        return False
    if not conhecimento.pergunta_autossuficiente(p) or agir.quer_acao(p) or agir.composto(p) or base_pessoal.pessoal(p):
        return False
    # conta exata não mede nada: a calculadora nunca erra
    return not re.search(r"\d\s*[-+*/x%]\s*\d|\bquanto e \d", t) and duvida.pode_pesquisar(p) and conhecimento.rota(p) == "conversa"


def _boa_sugestao(resposta: str, resultado: str) -> str:
    """A resposta que ela deu, se servir de ponto de partida; vazio = o Senhor escreve."""
    from extras import duvida
    r = _SOBRA.sub("", (resposta or "").strip())
    return "" if resultado == "errado" or duvida._NAO_SABE.search(norm(r)) or len(r) > MAX_CERTA else r


def _candidatas() -> list[dict]:
    from services import caderno, conhecimento
    if not caderno.ligado():
        return []
    conhecimento._conn().close()                 # garante a tabela
    c = caderno._conn()
    try:
        ls = c.execute("SELECT pergunta, resposta, resultado FROM experiencias WHERE ts >= ? AND caminho IN ('modelo', 'conhecimento', 'comando') "
                       "AND origem != 'regra' AND resultado IN ('neutro', 'aprovado', 'errado') ORDER BY id DESC LIMIT 6000",
                       (time.time() - DIAS_LIDOS * 86400,)).fetchall()
        ensinadas = dict(c.execute("SELECT chave, resposta FROM conhecimento WHERE ativo = 1 AND origem = 'usuario'"))
    finally:
        c.close()
    por: dict[str, dict] = {}
    for p, r, res in ls:                         # da mais nova para a mais antiga
        k = conhecimento.chave(p)
        x = por.setdefault(k, {"pergunta": p, "chave": k, "resposta": r, "resultado": res, "vezes": 0})
        x["vezes"] += 1
        if res == "aprovado" and x["resultado"] == "neutro":
            x.update(resposta=r, resultado=res)
    saida = []
    for x in por.values():
        if not x["chave"] or not serve(x["pergunta"], x["resposta"]):
            continue
        sugerida = _boa_sugestao(x["resposta"], x["resultado"])
        ensinada = ensinadas.get(x["chave"], "")[:MAX_CERTA]
        # "boa resposta" e "o certo é ..." já são a aprovação do Senhor
        x.update(certa=ensinada or sugerida, aprovada=bool(ensinada or sugerida and x["resultado"] == "aprovado"),
                 peso=3 * (x["resultado"] == "aprovado") + 2 * (x["resultado"] == "errado") + min(3, x["vezes"]))
        saida.append(x)
    return saida


def _grupo(pergunta: str) -> str:
    return tipo(pergunta) or (m[0] if (m := _PERGUNTA.search(norm(pergunta))) else "outra")


def _parecida(a: str, b: str) -> bool:
    x, y = set(a.split()), set(b.split())
    return len(x & y) >= .75 * len(x | y)


def montar() -> dict:
    """Completa a prova até 50, revezando os tipos de pergunta. Não mexe no que já está nela."""
    with _banco() as c:
        tem = c.execute("SELECT chave, estado FROM itens").fetchall()
        chaves, vagas = [k for k, _ in tem], TAMANHO - sum(e != "fora" for _, e in tem)
        grupos: dict[str, list[dict]] = defaultdict(list)
        for x in sorted(_candidatas() if vagas > 0 else [], key=lambda x: -x["peso"]):
            grupos[_grupo(x["pergunta"])].append(x)
        novas = 0
        while vagas > novas and any(grupos.values()):
            for g in list(grupos.values()):
                while g and novas < vagas:
                    x = g.pop(0)
                    if any(_parecida(x["chave"], k) for k in chaves):
                        continue
                    c.execute("INSERT INTO itens (ts, pergunta, chave, certa, estado) VALUES (?, ?, ?, ?, ?)",
                              (time.time(), x["pergunta"], x["chave"], x["certa"], "valendo" if x["aprovada"] else "revisar"))
                    chaves.append(x["chave"])
                    novas += 1
                    break
    return {"novas": novas, **resumo()}


def itens() -> list[dict]:
    with _banco() as c:
        return [dict(zip(("id", "pergunta", "certa", "estado"), r)) for r in c.execute(
            "SELECT id, pergunta, certa, estado FROM itens WHERE estado != 'fora' ORDER BY estado = 'valendo', id")]


def decidir(ident: int, certa: str | None) -> str:
    """`certa` = a resposta aprovada pelo Senhor; None = tirar da prova. Devolve o erro, ou vazio."""
    from features import actionlog
    from services import caderno
    certa = certa.strip() if certa is not None else None
    if certa is not None:
        if not certa or len(certa) > MAX_CERTA:
            return f"Escreva a resposta certa, com até {MAX_CERTA} letras."
        if caderno.tem_segredo(certa) or actionlog._SIGILO.search(certa):
            return "Não guardo senhas nem dados de cartão."
    with _banco() as c:
        n = c.execute("UPDATE itens SET estado = ?, certa = COALESCE(?, certa) WHERE id = ? AND estado != 'fora'",
                      ("fora" if certa is None else "valendo", certa, ident)).rowcount
    return "" if n else "Essa pergunta não está mais na prova."


# ── Conferir ─────────────────────────────────────────────────────────────────

_PALPITE = re.compile(r"^Não tenho certeza, senhor\. Acho que (.*?)(?:, mas confira\.)?$", re.S)
_SIM_NAO = re.compile(r"^(?:senhor,? )?(sim|nao)\b")


def conferir(pergunta: str, certa: str, dada: str) -> bool | None:
    """True, False, ou None quando a regra não consegue dizer (explicação com outras palavras)."""
    from extras import duvida
    dada = _SOBRA.sub("", (dada or "").strip())
    if (m := _PALPITE.match(dada)):
        dada = m[1]
    if not dada or duvida._NAO_SABE.search(norm(dada)):
        return False
    a, b = _SIM_NAO.match(norm(certa)), _SIM_NAO.match(norm(dada))
    if a and b and a[1] != b[1]:
        return False
    if tipo(pergunta):
        return mesmos_fatos(certa, dada, pergunta)
    fora = set(_palavras(pergunta))
    querem, tem = {p for p in _palavras(certa) if p not in fora}, {p[:6] for p in _palavras(dada)}
    if not querem:
        return True if a and b else None
    parte = sum(p[:6] in tem for p in querem) / len(querem)
    return True if parte >= .4 else False if parte < .15 else None


# ── Rodar ────────────────────────────────────────────────────────────────────

class ModeloFora(RuntimeError):
    """O modelo não respondeu: isso não é nota baixa, é prova que não houve."""


def _perguntar(pergunta: str) -> tuple[str, int]:
    """O mesmo caminho da conversa. A sessão "prova-" não executa, não grava e não gasta o modelo pago."""
    from services import chat_service as cs
    t0 = time.monotonic()
    r = cs.coletar(cs.responder(pergunta, SESSAO + uuid.uuid4().hex[:8]))
    if r["erro"] or r["response"].startswith("Sexta-Feira offline"):
        raise ModeloFora(r["erro"] or "sem modelo")
    return r["response"], int((time.monotonic() - t0) * 1000)


def rodar(parar=lambda: False) -> int | None:
    """Uma rodada inteira. None = não valeu (parada no meio, poucas perguntas ou já rodando)."""
    if not _rodando.acquire(blocking=False):
        return None
    try:
        prova = [x for x in itens() if x["estado"] == "valendo"]
        if len(prova) < MINIMO:
            return None
        notas = []
        for x in prova:
            if parar():
                return None
            dada, ms = _perguntar(x["pergunta"])
            ok = conferir(x["pergunta"], x["certa"], dada)
            if ok is False:                      # o modelo varia: só é erro quando erra duas vezes
                segunda = _perguntar(x["pergunta"])[0]
                if (de_novo := conferir(x["pergunta"], x["certa"], segunda)) is not False:
                    ok, dada = de_novo, segunda
            notas.append((x["id"], ok, ms, dada[:MAX_CERTA], x["certa"]))
        with _banco() as c:
            rid = c.execute("INSERT INTO rodadas (ts) VALUES (?)", (time.time(),)).lastrowid
            c.executemany("INSERT INTO notas VALUES (?, ?, ?, ?, ?, ?)", [(rid, *n) for n in notas])
            velhas = [r for (r,) in c.execute("SELECT id FROM rodadas ORDER BY id DESC LIMIT -1 OFFSET 26")]
            c.executemany("DELETE FROM notas WHERE rodada = ?", [(r,) for r in velhas])
            c.executemany("DELETE FROM rodadas WHERE id = ?", [(r,) for r in velhas])
        return rid
    finally:
        _rodando.release()


# ── Ler o resultado ──────────────────────────────────────────────────────────

def rodadas(limite: int = 8) -> list[dict]:
    """Da mais antiga para a mais nova. `conferidas` = certas + erradas."""
    with _banco() as c:
        ls = c.execute("SELECT r.id, r.ts, SUM(n.ok = 1), SUM(n.ok IS NOT NULL), COUNT(*) FROM rodadas r JOIN notas n ON n.rodada = r.id "
                       "GROUP BY r.id ORDER BY r.id DESC LIMIT ?", (limite,)).fetchall()
    return [{"id": i, "ts": ts, "certas": a or 0, "conferidas": b or 0, "total": n, "sem_conferir": n - (b or 0)}
            for i, ts, a, b, n in reversed(ls)]


def mudancas() -> dict[str, list[dict]]:
    """O que passou a errar e a acertar da penúltima para a última rodada, só com a mesma resposta certa."""
    saida: dict[str, list[dict]] = {"piorou": [], "melhorou": []}
    ult = rodadas(2)
    if len(ult) == 2:
        with _banco() as c:
            for ok, ident, p, certa, dada in c.execute(
                    "SELECT b.ok, i.id, i.pergunta, b.certa, b.dada FROM notas a JOIN notas b ON a.item = b.item AND a.certa = b.certa "
                    "JOIN itens i ON i.id = b.item WHERE a.rodada = ? AND b.rodada = ? AND a.ok + b.ok = 1 AND i.estado = 'valendo'",
                    (ult[0]["id"], ult[1]["id"])):
                saida["melhorou" if ok else "piorou"].append({"id": ident, "pergunta": p, "certa": certa, "dada": dada})
    return saida


def resumo() -> dict:
    """Só números: esta parte aparece também no celular."""
    estados = [x["estado"] for x in itens()]
    ult, m = rodadas(2), mudancas()
    r = {"valendo": estados.count("valendo"), "revisar": estados.count("revisar"), "minimo": MINIMO, "tamanho": TAMANHO,
         "rodando": _rodando.locked(), "ultima": ult[-1] if ult else None, "anterior": ult[0] if len(ult) == 2 else None,
         "piorou": len(m["piorou"]), "melhorou": len(m["melhorou"])}
    r["atrasada"] = bool(ult) and time.time() - ult[-1]["ts"] > 9 * 86400
    return r


def texto(r: dict | None = None) -> str:
    r = r or resumo()
    u = r["ultima"]
    if not u:
        return ""
    t = f"Prova das suas perguntas: {u['certas']} certas de {u['conferidas']}"
    if u["sem_conferir"]:
        t += f" ({u['sem_conferir']} não deu para conferir)"
    if (a := r["anterior"]):
        t += f"; na anterior, {a['certas']} de {a['conferidas']}"
        if r["piorou"]:
            t += f". {r['piorou']} {'passou' if r['piorou'] == 1 else 'passaram'} a errar"
        if r["melhorou"]:
            t += f". {r['melhorou']} {'passou' if r['melhorou'] == 1 else 'passaram'} a acertar"
    return t + "."


def aviso_pendente() -> str | None:
    """A piora ainda não contada ao Senhor. Marca como contada."""
    r = resumo()
    if not r["ultima"]:
        return None
    with _banco() as c:
        nova = c.execute("UPDATE rodadas SET avisada = 1 WHERE id = ? AND avisada = 0", (r["ultima"]["id"],)).rowcount
    return texto(r) if nova and r["piorou"] else None


# ── Quando ───────────────────────────────────────────────────────────────────

def _parado_na_mesa() -> float | None:
    """Segundos sem teclado nem mouse (GNOME). None = não dá para saber."""
    import shutil
    import subprocess
    if not shutil.which("gdbus"):
        return None
    try:
        r = subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor", "--object-path",
                            "/org/gnome/Mutter/IdleMonitor/Core", "--method", "org.gnome.Mutter.IdleMonitor.GetIdletime"],
                           capture_output=True, text=True, timeout=4)
        m = re.search(r"(\d+),\)", r.stdout)
        return int(m[1]) / 1000 if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def _gpu_ocupada() -> bool:
    import shutil
    import subprocess
    if not shutil.which("nvidia-smi"):
        return False
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5)
        return any(int(x) > 30 for x in re.findall(r"\d+", r.stdout))
    except (OSError, subprocess.SubprocessError):
        return False


def ultima_conversa() -> float:
    from services import caderno
    if not caderno.ligado():
        return 0
    c = caderno._conn()
    try:
        return c.execute("SELECT MAX(ts) FROM experiencias").fetchone()[0] or 0
    finally:
        c.close()


def ocioso() -> bool:
    import psutil
    mesa = _parado_na_mesa()
    return (time.time() - ultima_conversa() > 1800 and (mesa is None or mesa > 600)
            and psutil.cpu_percent(interval=1) < 40 and not _gpu_ocupada())


def na_hora(agora: time.struct_time | None = None) -> bool:
    """Das 4h às 7h (depois da prova fixa das 2h e do treino das 3h), uma vez por semana."""
    r = resumo()
    # 6 dias e meio: a rodada seguinte não escorrega uma noite por começar minutos mais cedo
    return (4 <= (agora or time.localtime()).tm_hour < 7 and r["valendo"] >= MINIMO
            and (not r["ultima"] or time.time() - r["ultima"]["ts"] > 6.5 * 86400))
