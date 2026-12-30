"""Tudo que ela sabe do Senhor, num formato so: listar, corrigir e apagar.

id do item: "fato:<id>", "nota:<arquivo>:<hash>", "linha:<tabela>:<chave>", "arquivo:<hash>".
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from actions import save_memory as sm
from extras._memoria_editavel import bancos as b
from extras._memoria_editavel.bancos import TABELAS, Alvo

CATEGORIAS = {"fatos": "Fatos", "notas": "Notas", "ensinado": "Ensinado", "conversas": "Conversas",
              "preferencias": "Preferências", "contatos": "Contatos", "arquivos": "Arquivos"}
LIMITE = 200
DESFAZ_S = 600
PAUSA_S = 1800                                   # silencio que separa uma conversa da outra
OCULTO = '{"resultado": "(apagado a pedido do senhor)"}'
_trava = threading.RLock()


class NaoDa(ValueError):
    """Pedido que nao da para cumprir; a mensagem explica."""


def _h(x: str) -> str:
    return hashlib.sha1(x.encode()).hexdigest()[:12]


def _item(id: str, categoria: str, texto: str, data: float = 0, origem: str = "", detalhe: str = "", editavel: bool = False) -> dict:
    return {"id": id, "categoria": categoria, "texto": texto[:2000], "detalhe": detalhe[:300], "data": data,
            "origem": origem, "editavel": editavel}


# ── Listar ───────────────────────────────────────────────────────────────────

def _data_local(x: str) -> float:
    try:
        return datetime.fromisoformat(x).timestamp()
    except ValueError:
        return 0.0


def _fatos() -> list[dict]:
    return [_item(f"fato:{f['id']}", "fatos", f["valor"], _data_local(f["data"]), f["origem"],
                  "" if f["categoria"] == "notes" else f"{f['categoria']}: {f['chave']}", True) for f in reversed(sm.fatos())]


_LINHA_NOTA = re.compile(r"^(\s*[-*+]\s*(?:\[[ xX]\]\s*)?(?:\d\d/\d\d/\d{4}: )?)(.+)$")


def _arquivos_nota() -> list[Path]:
    from services import base_pessoal as bp
    d = bp.pasta_notas()
    return sorted(d.glob("*.md")) if d.is_dir() else []


def _notas() -> list[dict]:
    saida = []
    for p in _arquivos_nota():
        for li in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if (m := _LINHA_NOTA.match(li)):
                saida.append(_item(f"nota:{p.stem}:{_h(li)}", "notas", m.group(2), p.stat().st_mtime, "nota", p.stem, True))
    return saida


def _das_tabelas(categoria: str, limite: int) -> list[dict]:
    saida, vistas = [], set()
    for t in TABELAS.values():
        if t.categoria != categoria or t.nome in ("session_messages", "failures"):     # copias da conversa
            continue
        for r in b.linhas(t, "ativo = 1" if t.ativo else "1", limite=limite):
            um, *dois = (str(r[c] or "") for c in t.textos)
            if categoria == "conversas":
                if (k := (r[t.sessao], um.strip())) in vistas:
                    continue
                vistas.add(k)
            origem = r["origem"] if "origem" in r.keys() and t.categoria == "ensinado" else ""
            # nos editaveis o texto e o que muda; o resto e contexto
            texto, detalhe = (dois[0], um) if t.editar and dois else (um, dois[0] if dois else "")
            saida.append(_item(f"linha:{t.nome}:{r[t.pk]}", categoria, texto, b.epoch(r[t.ts]) if t.ts else 0, origem, detalhe, bool(t.editar)))
    return sorted(saida, key=lambda x: -x["data"])


def _indice() -> list[tuple[str, str, float]]:
    """(caminho, nome, data) do que esta no indice, sem as notas (que tem categoria propria)."""
    from services import base_pessoal as bp
    if not bp._db().is_file():
        return []
    notas = {str(p.resolve()) for p in _arquivos_nota()}
    with bp._conn() as c:
        return [r for r in c.execute("SELECT caminho, nome, mtime FROM arquivos WHERE caminho IN (SELECT caminho FROM trechos) "
                                     "ORDER BY mtime DESC") if r[0] not in notas]


def _arquivos() -> list[dict]:
    return [_item(f"arquivo:{_h(c)}", "arquivos", nome, data, "índice", str(Path(c).parent)) for c, nome, data in _indice()]


def listar(categoria: str, busca: str = "", limite: int = LIMITE) -> tuple[list[dict], int]:
    """(itens, total)."""
    todos = {"fatos": _fatos, "notas": _notas, "arquivos": _arquivos}.get(categoria, lambda: _das_tabelas(categoria, -1))()
    if busca.strip():
        q = sm.normal(busca)
        todos = [x for x in todos if q in sm.normal(f"{x['texto']} {x['detalhe']}")]
    return todos[:limite] if limite >= 0 else todos, len(todos)


def tudo() -> dict:
    return {c: listar(c, limite=-1)[0] for c in CATEGORIAS}


# ── Desfazer (so fato ou item unico, em memoria) ─────────────────────────────

_voltas: dict[str, tuple[float, Callable[[], None]]] = {}


def _guardar_volta(voltar: Callable[[], None]) -> str:
    """Vale para o botao da tela e para o "desfaz" falado."""
    from services import pilha_desfazer as pilha
    agora = time.time()
    token = _h(f"{agora}{id(voltar)}")
    for k in [k for k, (ts, _) in _voltas.items() if agora - ts > DESFAZ_S]:
        _voltas.pop(k)

    def devolver_item() -> None:
        ts, f = _voltas.pop(token, (0, None))
        if f is None or time.time() - ts > DESFAZ_S:
            raise RuntimeError("isso já voltou ou passou dos 10 minutos em que dava para desfazer")
        f()
    _voltas[token] = (agora, voltar)
    pilha.guardar({"tipo": "ferramentas", "dados": [devolver_item]}).assuntos = ["fato da memória"]
    return token


def desfazer(token: str) -> bool:
    ts, f = _voltas.pop(token, (0, None))
    if f is None or time.time() - ts > DESFAZ_S:
        return False
    f()
    return True


# ── Notas ────────────────────────────────────────────────────────────────────

def _gravar_nota(p: Path, texto: str | None) -> None:
    if texto is None:
        p.unlink(missing_ok=True)
    else:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(texto, encoding="utf-8")
        os.replace(tmp, p)
    _tirar_do_indice([str(p.resolve())], esquecer=True)


def _mudar_nota(p: Path, trocar: Callable[[str], str | None]) -> Callable[[], None]:
    """`trocar(linha)` -> linha nova ou None (sai). Nota que fica so com o titulo some."""
    antes = p.read_text(encoding="utf-8", errors="replace")
    novas = [n for li in antes.splitlines() if (n := trocar(li)) is not None]
    depois = "\n".join(novas) + "\n" if any(x.strip() and not x.startswith("#") for x in novas) else None
    _gravar_nota(p, depois)

    def voltar() -> None:
        if (p.read_text(encoding="utf-8") if p.exists() else None) != depois:
            raise RuntimeError("a nota mudou depois")
        _gravar_nota(p, antes)
    return voltar


def _achar_nota(id: str) -> tuple[Path, str]:
    _, stem, h = id.split(":", 2)
    p = next((x for x in _arquivos_nota() if x.stem == stem), None)
    li = next((x for x in p.read_text(encoding="utf-8", errors="replace").splitlines() if _h(x) == h), None) if p else None
    if li is None:
        raise NaoDa("Essa nota já mudou ou não existe mais, senhor.")
    return p, li


# ── Indice da base pessoal ───────────────────────────────────────────────────

def _limpar_fts(c) -> None:
    c.execute("INSERT INTO trechos(trechos) VALUES('optimize')")


def _tirar_do_indice(caminhos: list[str], esquecer: bool = False) -> None:
    """`esquecer`: le o arquivo de novo na proxima varredura (nota). Sem ele, so volta se o arquivo mudar."""
    from services import base_pessoal as bp
    if not bp._db().is_file():
        return
    with bp._conn() as c:
        c.execute("PRAGMA secure_delete=ON")
        for x in caminhos:
            c.execute("DELETE FROM trechos WHERE caminho=?", (x,))
            if esquecer:
                c.execute("DELETE FROM arquivos WHERE caminho=?", (x,))
        _limpar_fts(c)
    b.compactar(bp._db())


def _trechos_do_indice(alvo: Alvo) -> list[tuple[int, str]]:
    from services import base_pessoal as bp
    if not bp._db().is_file():
        return []
    notas = {str(p.resolve()) for p in _arquivos_nota()}
    with bp._conn() as c:
        return [(i, cam) for i, texto, nome, cam in c.execute("SELECT rowid, texto, nome, caminho FROM trechos")
                if cam not in notas and alvo.casa(f"{nome} {texto}")]


# ── Apagar ───────────────────────────────────────────────────────────────────

def limpar_ram(alvo: Alvo | None = None) -> None:
    """O historico em memoria devolveria ao modelo o que saiu do disco."""
    from services import memory_service as ms, session_store as ss
    for s in list(ss._sessions):
        if ms.privada(s):                        # so existe na memoria: tira o assunto, nao a conversa
            ss._sessions[s] = [m for m in ss._sessions[s] if not (alvo and alvo.casa(m["content"]))]
        else:
            ss._sessions.pop(s, None)
    for nome, m in list(sys.modules.items()):
        if nome.startswith("extras._referencias") and hasattr(m, "_sessoes"):
            m._sessoes.clear()


def _tirar_linhas(por_tabela: dict[str, list], alvo: Alvo | None = None) -> Callable[[], None]:
    """Apaga, compacta e devolve como voltar."""
    por_tabela = {n: rs for n, rs in por_tabela.items() if rs}
    for n, rs in por_tabela.items():
        b.apagar(TABELAS[n], rs)
    for caminho in {TABELAS[n].banco() for n in por_tabela}:
        b.compactar(caminho)
    limpar_ram(alvo)

    def voltar() -> None:
        for n, rs in por_tabela.items():
            b.devolver(TABELAS[n], rs)
        limpar_ram()
    return voltar


def _copias(alvo: Alvo) -> dict[str, list]:
    """Onde a conversa repetiu o fato. Com uma palavra so, pegaria assunto demais."""
    if len(alvo.palavras) < 2:
        return {}
    return {n: b.que_casam(t, alvo) for n, t in TABELAS.items() if t.categoria in ("conversas", "acoes")}


def _da_troca(t, r) -> dict[str, list]:
    """A mesma pergunta e resposta nas outras copias da conversa."""
    sessao, (um, *dois) = r[t.sessao], [str(r[c] or "").strip() for c in t.textos]
    textos = [x for x in (um, *dois) if x]
    saida = {}
    for n, o in TABELAS.items():
        if o.categoria == "conversas" and o.nome != "failures":
            q = ",".join("?" * len(textos)) if o.nome in ("session_messages", "memories") else "?"
            args = textos if o.nome in ("session_messages", "memories") else [um]
            saida[n] = b.linhas(o, f"{o.sessao}=? AND trim({o.textos[0]}) IN ({q})", (sessao, *args))
    return saida


def apagar_fatos(ids: list[str]) -> tuple[str, int]:
    """-> (token do desfazer, copias apagadas em conversas)."""
    with _trava:
        saem = [f for f in sm.fatos() if f["id"] in ids]
        if not saem:
            raise NaoDa("Não tenho mais esse fato, senhor.")
        guardados: list[tuple[str, str, object]] = []
        sm.alterar(lambda m: guardados.extend((f["categoria"], f["chave"], m[f["categoria"]].pop(f["chave"])) for f in saem))
        linhas: dict[str, dict] = {}
        for f in saem:
            alvo = Alvo(f["valor"])
            for n, rs in _copias(alvo).items():
                linhas.setdefault(n, {}).update({r[TABELAS[n].pk]: r for r in rs})
            if len(alvo.palavras) > 1:
                b.limpar_arquivos(alvo)
        por = {n: list(d.values()) for n, d in linhas.items()}
        volta_linhas = _tirar_linhas(por)

        def voltar() -> None:
            def por_de_volta(m: dict) -> None:
                for cat, k, d in guardados:
                    m.setdefault(cat, {})[k] = d
            sm.alterar(por_de_volta)
            volta_linhas()
        return _guardar_volta(voltar), sum(len(v) for n, v in por.items() if TABELAS[n].categoria == "conversas")


def apagar_item(id: str) -> tuple[str, str]:
    """-> (frase, token do desfazer)."""
    tipo, _, resto = id.partition(":")
    with _trava:
        if tipo == "fato":
            token, n = apagar_fatos([resto])
            return "Apagado, senhor." + _sobre_copias(n), token
        if tipo == "nota":
            p, li = _achar_nota(id)
            return "Linha apagada da nota, senhor.", _guardar_volta(_mudar_nota(p, lambda x: None if x == li else x))
        if tipo == "arquivo":
            caminho = next((c for c, _, _ in _indice() if _h(c) == resto), None)
            if not caminho:
                raise NaoDa("Esse arquivo já não está no índice, senhor.")
            _tirar_do_indice([caminho])
            return "Tirei do índice, senhor. O arquivo continua no PC; se ele mudar, eu leio de novo.", ""
        nome, _, pk = resto.partition(":")
        t = TABELAS.get(nome) if tipo == "linha" else None
        rows = b.linhas(t, f"{t.pk}=?", (pk,)) if t else []
        if not rows:
            raise NaoDa("Esse item não existe mais, senhor.")
        if t.categoria == "conversas":
            por = _da_troca(t, rows[0]) if t.sessao else {nome: rows}
        else:                                    # as versoes antigas (ativo=0) guardam o mesmo texto
            por = {nome: b.linhas(t, f"{t.irmas}=?", (rows[0][t.irmas],)) if t.irmas else rows}
        return "Apagado, senhor.", _guardar_volta(_tirar_linhas(por))


def _sobre_copias(n: int) -> str:
    return f" Também saiu de {n} trecho{'s' if n > 1 else ''} de conversa." if n else ""


# ── Apagar por assunto (sem volta) ───────────────────────────────────────────

def prever(alvo: Alvo) -> dict[str, list[str]]:
    """categoria -> exemplos do que sairia."""
    saida: dict[str, list[str]] = {}
    for f in _fatos_do(alvo):
        saida.setdefault("fatos", []).append(f["valor"])
    for p in _arquivos_nota():
        for li in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if li.strip() and (alvo.casa(p.stem) or alvo.casa(li)):
                saida.setdefault("notas", []).append(f"{p.stem}: {li.lstrip('#-*+ ')}")
    for n, t in TABELAS.items():
        for r in b.que_casam(t, alvo):
            saida.setdefault(t.categoria, []).append(str(r[t.textos[0]] or ""))
    for cam in dict.fromkeys(c for _, c in _trechos_do_indice(alvo)):
        saida.setdefault("arquivos", []).append(Path(cam).name)
    return saida


def _fatos_do(alvo: Alvo) -> list[dict]:
    return [f for f in sm.fatos() if alvo.casa(f["valor"] if f["categoria"] == "notes" else f"{f['categoria']} {f['chave']} {f['valor']}")]


def apagar_assunto(alvo: Alvo) -> dict[str, int]:
    """Apaga de todas as fontes. -> quantos por categoria."""
    from services import base_pessoal as bp
    with _trava:
        n: dict[str, int] = {}

        def fatos(m: dict) -> None:
            for f in _fatos_do(alvo):
                m[f["categoria"]].pop(f["chave"], None)
                n["fatos"] = n.get("fatos", 0) + 1
        if _fatos_do(alvo):
            sm.alterar(fatos)
        mexeu = False
        for p in _arquivos_nota():
            texto = p.read_text(encoding="utf-8", errors="replace")
            todo = alvo.casa(p.stem)
            quantas = sum(bool(li.strip()) and (todo or alvo.casa(li)) for li in texto.splitlines())
            if quantas:
                _mudar_nota(p, lambda li: None if todo or alvo.casa(li) else li)
                n["notas"] = n.get("notas", 0) + quantas
                mexeu = True
        por = {nome: b.que_casam(t, alvo) for nome, t in TABELAS.items()}
        _tirar_linhas(por, alvo)
        for nome, rs in por.items():
            if rs:
                n[TABELAS[nome].categoria] = n.get(TABELAS[nome].categoria, 0) + len(rs)
        if (trechos := _trechos_do_indice(alvo)):
            with bp._conn() as c:
                c.execute("PRAGMA secure_delete=ON")
                c.executemany("DELETE FROM trechos WHERE rowid=?", [(i,) for i, _ in trechos])
                _limpar_fts(c)
            b.compactar(bp._db())
            n["arquivos"] = len({c for _, c in trechos})
        b.limpar_arquivos(alvo)
        _voltas.clear()                          # o "desfaz" de antes traria o assunto de volta
        if mexeu:
            bp._reindexar()
        return n


# ── Conversa inteira ─────────────────────────────────────────────────────────

def _de_conversa() -> list:
    return [t for t in TABELAS.values() if t.categoria == "conversas"]


def ultima_conversa(sessao: str) -> tuple[str, float, float, int] | None:
    """(sessao, inicio, fim, mensagens): volta ate a primeira pausa longa."""
    def tempos(onde: str, args: tuple) -> list[tuple[float, str]]:
        return sorted(((b.epoch(r[t.ts]), r[t.sessao]) for t in _de_conversa() for r in b.linhas(t, onde.format(t.sessao), args)), reverse=True)
    ts = tempos("{}=?", (sessao,))
    if not ts:
        ultimos = tempos("1", ())
        if not ultimos:
            return None
        sessao = ultimos[0][1]
        ts = tempos("{}=?", (sessao,))
    fim = ini = ts[0][0]
    for x, _ in ts:
        if ini - x > PAUSA_S:
            break
        ini = x
    n = max(len(_no_intervalo(TABELAS[t], sessao, ini, fim)) for t in ("memory", "experiencias"))
    return sessao, ini, fim, n


def _no_intervalo(t, sessao: str, ini: float, fim: float) -> list:
    # created_at guarda segundos inteiros; o caderno, fracao
    return [r for r in b.linhas(t, f"{t.sessao}=?", (sessao,)) if int(ini) <= b.epoch(r[t.ts]) < int(fim) + 1]


def apagar_conversa(sessao: str, ini: float, fim: float, vacuum: bool = True) -> int:
    with _trava:
        por = {t.nome: _no_intervalo(t, sessao, ini, fim) for t in _de_conversa()}
        for n, rs in por.items():
            b.apagar(TABELAS[n], rs)
        _calar_acoes(ini, fim)
        for caminho in {t.banco() for t in _de_conversa()} | {TABELAS["v6_action_log"].banco()}:
            b.compactar(caminho, vacuum)
        b.limpar_logs(ini - 1, fim + 1)
        return max(len(por["memory"]), len(por["experiencias"]))


def _calar_acoes(ini: float, fim: float) -> None:
    """O historico continua dizendo QUE houve uma acao, sem o texto dela."""
    t = TABELAS["v6_action_log"]
    if b.linhas(t, "area='friday' AND ts BETWEEN ? AND ?", (ini - 1, fim + 1), 1):
        with b.abrir(t.banco()) as c:
            c.execute("UPDATE v6_action_log SET detail=? WHERE area='friday' AND ts BETWEEN ? AND ?", (OCULTO, ini - 1, fim + 1))


def apagar_pergunta(sessao: str, pergunta: str) -> None:
    """O proprio "esquece que ..." cita o que foi apagado e nao pode ficar no caderno."""
    t = TABELAS["experiencias"]
    rs = [r for r in b.linhas(t, "sessao=?", (sessao,), 5) if r["pergunta"].endswith(pergunta.strip())]
    if rs:
        b.apagar(t, rs)
        b.compactar(t.banco(), False)


# ── Corrigir ─────────────────────────────────────────────────────────────────

def editar(id: str, novo: str) -> str:
    """-> frase. O valor antigo tambem sai do arquivo."""
    from services import conhecimento
    novo = re.sub(r"\s+", " ", novo).strip()
    if len(novo) < 2:
        raise NaoDa("Escreva o texto novo, senhor.")
    if conhecimento._e_segredo("", novo):
        raise NaoDa("Não guardo senhas nem dados de cartão, senhor. Use um gerenciador de senhas.")
    tipo, _, resto = id.partition(":")
    with _trava:
        if tipo == "fato":
            f = next((x for x in sm.fatos() if x["id"] == resto), None)
            if not f:
                raise NaoDa("Não tenho mais esse fato, senhor.")
            sm.alterar(lambda m: m[f["categoria"]].__setitem__(f["chave"], {
                "value": novo[:300], "saved_at": datetime.now().isoformat(), "origem": "corrigido pelo senhor"}))
        elif tipo == "nota":
            p, li = _achar_nota(id)
            pre = _LINHA_NOTA.match(li).group(1)
            _mudar_nota(p, lambda x: pre + novo[:400] if x == li else x)
            from services import base_pessoal
            base_pessoal._reindexar()
        else:
            nome, _, pk = resto.partition(":")
            t = TABELAS.get(nome) if tipo == "linha" else None
            rows = b.linhas(t, f"{t.pk}=?", (pk,)) if t and t.editar else []
            if not rows:
                raise NaoDa("Esse item não dá para editar, senhor.")
            _editar_linha(t, rows[0], novo[:1500])
    return "Corrigido, senhor."


def _editar_linha(t, r, novo: str) -> None:
    sets, args = f"{t.editar}=?", [novo]
    if "embedding" in r.keys():                  # senao a busca por sentido acharia o texto antigo
        from services import memory_service as ms
        sets, args = sets + ", embedding=?", [novo, ms._vec_to_blob(ms._embed(f"{r[t.textos[0]]}: {novo}"))]
    with b.abrir(t.banco()) as c:
        c.execute(f"UPDATE {t.nome} SET {sets} WHERE {t.pk}=?", (*args, r[t.pk]))
        if t.nome == "habilidades" and b._existe(c, "correcoes_prova"):
            c.execute("DELETE FROM correcoes_prova WHERE id=?", (r[t.pk],))      # a prova da noite aprende a rota nova
        if t.irmas:
            c.execute(f"DELETE FROM {t.nome} WHERE {t.irmas}=? AND ativo=0", (r[t.irmas],))
    b.compactar(t.banco())
