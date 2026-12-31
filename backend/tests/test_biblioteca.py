"""A biblioteca de tecnologia (services/biblioteca.py) e a prova dela."""
import ast
import json
import re

import pytest

from avaliacao import frases
from services import biblioteca as bib
from services import caderno, chat_service

TEMAS = {a.stem: json.loads(a.read_text(encoding="utf-8")) for a in sorted(bib.PASTA.glob("*.json"))}
ITENS = [(t, x) for t, d in TEMAS.items() for x in d["itens"]]
PROVA = json.loads((frases.ARQUIVO.parent / "biblioteca.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _nada_calado():
    c = bib._conn()
    c.execute("DELETE FROM biblioteca_calada")
    c.commit()
    c.close()


def problemas(x: dict) -> list[str]:
    e = []
    if set(x) - {"id", "p", "v", "r", "c", "l"}:
        e.append(f"campo a mais: {set(x) - {'id', 'p', 'v', 'r', 'c', 'l'}}")
    if not 2 <= len(x.get("v", [])) <= 5:
        e.append("de 2 a 5 variações")
    if not 80 <= len(x["r"]) <= 480:
        e.append(f"resposta com {len(x['r'])} letras (80 a 480)")
    if re.search(r"[`*#\n]|https?:", x["r"]):
        e.append("a resposta é falada: sem crase, asterisco, link nem quebra de linha")
    if x.get("c"):
        if x["c"].count("\n") > 13 or not x.get("l"):
            e.append("código com até 14 linhas e a linguagem em 'l'")
        if x.get("l") == "python":
            try:
                compile(x["c"], x["id"], "exec", ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
            except SyntaxError as s:
                e.append(f"código não compila: {s}")
    return e


def nao_acha(x: dict) -> list[str]:
    r = []
    for q in (x["p"], *x["v"]):
        v = frases.entendeu(q)
        if v != {"acao": "biblioteca", "id": x["id"]}:
            r.append(f"{q!r} -> {v} {[(round(s, 2), i.id) for s, i in bib._parecidos(q)]}")
    return r


def test_tamanho_e_ids():
    ids = [x["id"] for _, x in ITENS]
    assert len(ids) == len(set(ids)) >= 300


def test_cada_item_bem_escrito():
    assert not {x["id"]: p for _, x in ITENS if (p := problemas(x))}


def test_cada_jeito_de_perguntar_chega_na_resposta():
    """Nenhum comando, extra ou outro item responde no lugar."""
    assert not [q for _, x in ITENS for q in nao_acha(x)]


def test_perguntas_que_ela_nunca_viu():
    """Perguntas escritas por outra pessoa, sem olhar as variações. Resposta
    errada é pior que mandar ao modelo: quase nenhuma pode sair trocada."""
    certas = trocadas = com_apoio = 0
    for c in PROVA["perguntas"]:
        i = bib.achar(c["q"])
        certas += bool(i and i.id == c["id"])
        trocadas += bool(i and i.id != c["id"])
        com_apoio += bool((i and i.id == c["id"]) or c["id"] in {x.id for s, x in bib._parecidos(c["q"])[:2] if s >= bib.APOIO})
    n = len(PROVA["perguntas"])
    print(f"direto {certas}/{n}, com o material certo {com_apoio}/{n}, trocadas {trocadas}")
    assert trocadas <= PROVA["minimo"]["trocadas"]
    assert certas >= PROVA["minimo"]["direto"]
    assert com_apoio >= PROVA["minimo"]["com_apoio"]


def test_pergunta_de_fora_nao_recebe_resposta_pronta():
    assert not [(q, i.id) for q in PROVA["fora"] if (i := bib.achar(q))]


def test_comando_e_conversa_nunca_viram_resposta_da_biblioteca():
    """achar() roda antes dos comandos do PC: "volta a anterior" nao e rollback."""
    outras = [c["f"] for c in frases.casos()
              if "biblioteca" not in (c["acao"] if isinstance(c["acao"], list) else [c["acao"]])]
    outras += ["volta a anterior", "volta pra versão anterior", "qual o sentido da vida", "tudo bem com você?", "e aí?", "como é que é?",
               "quais são as permissões?", "abaixa o volume", "por que o céu é azul?", "como resolver um conflito com a namorada",
               "como limpar o cache do celular", "o que é isso?", "por que?", "", "   "]
    assert not [(q, i.id) for q in outras if (i := bib.achar(q))]


def test_meu_e_minha_em_pergunta_geral():
    """"por que meu useEffect entra em loop" tem resposta geral; o container dele, nao."""
    for q, certo in (("por que meu useEffect entra em loop infinito no React", "react-dependencias"),
                     ("por que minha página Next mostra dado velho", "nextjs-cache"),
                     ("por que meu docker build reinstala as dependências toda vez", "infra-cache-camadas")):
        assert (i := bib.achar(q)) and i.id == certo, q
    for q in ("por que o meu container caiu ontem", "meu container caiu", "o que tem de errado no meu Dockerfile", "qual o status do meu deploy",
              "como está o cache do meu Redis", "quantas tabelas tem no meu PostgreSQL", "por que o meu Redis parou", "por que nosso deploy falhou"):
        assert bib.achar(q) is None, q


def test_frases_do_dia_a_dia():
    erros = frases.rodar()
    assert not erros, "\n".join(f"{c['f']}: {m}" for c, m in erros)


def test_conversa_responde_com_codigo_na_tela_e_guarda_no_historico(monkeypatch):
    item = next(i for i in bib._indice().itens if i.codigo)
    guardado = []
    monkeypatch.setattr(chat_service, "_persist_response", lambda *a, **k: guardado.append(a))
    ev = list(chat_service.responder(item.pergunta, "bib1"))
    assert ev[0]["tier"] == "conhecimento" and "```" in ev[0]["response"] and ev[0]["fala"] == item.resposta
    assert guardado and guardado[0][2] == item.resposta


def test_errado_cala_a_resposta(monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    q = ITENS[0][1]["p"]
    assert bib.achar(q)
    caderno.registrar("bib2", q, "x", "conhecimento", "conhecimento", 1)
    assert caderno.retorno("isso está errado", "bib2")
    assert bib.achar(q) is None and ITENS[0][1]["id"] not in bib.apoio(q)


def test_do_caso_dele_e_pedido_nao_recebem_resposta_geral():
    for q in ("cria uma API com FastAPI", "por que o meu docker não sobe?", "me lembra de estudar JWT", "reverte o commit", "git stash",
              "lista os processos", "mostra as portas abertas no linux", "testa a API", "dá um git stash", "ver logs do container"):
        assert bib.achar(q) is None


def test_fica_fora_do_treino_do_modelo():
    from training import exportar
    assert "biblioteca" in exportar.__doc__


def test_desliga(monkeypatch):
    monkeypatch.setenv("JARVIS_BIBLIOTECA", "0")
    assert bib.achar(ITENS[0][1]["p"]) is None and bib.apoio(ITENS[0][1]["p"]) == ""
