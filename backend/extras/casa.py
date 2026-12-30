"""Casa inteligente pelo Home Assistant local (JARVIS_CASA_URL, JARVIS_CASA_TOKEN).

    "acende a luz da sala"  "abajur em 30%"  "deixa a luz do quarto azul"  "ar em 22 graus"
    "aumenta o volume da TV"  "ativa a cena cinema"  "apaga tudo"
    "quais luzes estão acesas?"  "quantos graus está no quarto?"
    "abre o portão"  -> pergunta -> "sim" -> abre

A regra entende a frase sem rede (traduzir) e a parte com rede roda em
responder(). Assim "aumenta o volume da TV" nao chega ao volume do PC.
Fechadura, portao, alarme, gas e forno so saem por um numero de uso unico criado
pela pergunta feita NESTA conversa: rotina, atalho ou modelo nao tem esse numero.
"""
from __future__ import annotations

import asyncio
import re
import secrets
import time
from dataclasses import dataclass

import extras
from services.ferramentas import Resultado, _norm, ferramenta

from ._casa import aparelhos as ap
from ._casa import fala as fl
from ._casa import ha
from ._casa.fala import Ordem, Pedido

NOME = "casa"
PASSO = "Falando com a casa"
# O historico pode ir a um modelo da nuvem; se a porta esta aberta nao precisa ir junto.
HISTORICO = "Cuidei do pedido sobre a casa; o resultado ficou na tela."
FRASE = "cuida da casa"                          # o pedido segue assim: "volume da TV" seria lido como o volume do PC
ESPERA_S = 90
CONFIRMA_S = 120
REPETE_S = 600
_LEITURA = {"acesas", "ligados", "estado", "graus", "listar"}
_PALAVRA = (r"\b(?:luz|luzes|lampadas?|abajur|luminaria|lustre|tv|televisao|ar[- ]condicionado|ventilador|tomadas?|cortinas?|persianas?|portao|"
            r"fechadura|brilho|cena|(?:apag|deslig)\w+ tudo)\b")


@dataclass
class Espera:
    ordem: Ordem
    opcoes: list[ap.Aparelho]
    ate: float


_fila: dict[str, tuple[Pedido, dict[int, list[str]]]] = {}    # pedido e os aparelhos ja escolhidos, por ordem
_ultimo: dict[str, tuple[float, Pedido, dict[int, list[str]]]] = {}
_espera: dict[str, Espera] = {}
_repetida: dict[str, tuple[str, float]] = {}
_ditos: dict[str, tuple[float, str]] = {}
_prontos: dict[str, tuple[float, list, list]] = {}
_protegidos: dict[str, tuple[float, str, list[tuple[Ordem, list[str]]]]] = {}


def _prova(sessao: str) -> bool:
    return (sessao or "").startswith("prova-")


def _entender(frase: str) -> Pedido | None:
    p = fl.entender(frase, ap.vocab() if ha.configurada() else fl.Vocab())
    if p and p.sobra:
        from extras import planejar
        if planejar.cabe(frase):                 # pedido grande: o plano cuida de tudo
            return None
    return p


def sensivel(frase: str) -> bool:
    """Para quem agenda pedidos: este nunca pode rodar sozinho."""
    p = _entender(frase)
    return bool(p and any(o.acao in ("destrancar", "trancar", "armar", "desarmar") or o.alvo & ap._PERIGO
                          or o.acao in ("abrir", "fechar") and "cortina" not in o.alvo for o in p.ordens))


# ── Ganchos ──────────────────────────────────────────────────────────────────

def traduzir(pergunta: str, sessao: str) -> str | None:
    if _prova(sessao) or len(pergunta) > fl.MAX_FRASE or pergunta == FRASE or not ha.configurada():
        return None
    if re.search(_PALAVRA, _norm(pergunta)):
        _ditos[sessao] = (time.time(), pergunta)
    dita = _repetida.get(sessao)
    if dita and dita[0] == pergunta and time.time() - dita[1] < 3 and sessao in _fila:
        return FRASE                             # o WebSocket passa a mesma frase duas vezes
    if (e := _espera.get(sessao)):
        if time.time() > e.ate:
            _espera.pop(sessao, None)
        elif (ids := _escolha(e, pergunta)):
            _espera.pop(sessao, None)
            return _enfileirar(sessao, pergunta, Pedido([e.ordem]), {0: ids})
    p = _entender(pergunta)
    if p and p.ordens:
        _espera.pop(sessao, None)
        return _enfileirar(sessao, pergunta, p, {})
    return None


def _enfileirar(sessao: str, frase: str, p: Pedido, escolhidos: dict) -> str:
    _fila[sessao] = (p, escolhidos)
    _repetida[sessao] = (frase, time.time())
    return FRASE


def _escolha(e: Espera, frase: str) -> list[str]:
    t = _norm(frase).strip(" .!?")
    if len(t) > 60:
        return []
    if re.fullmatch(r"(?:as|os)? ?(?:todas?|todos?|duas|dois|tres|tudo)(?: (?:elas|eles))?", t):
        return [d.id for d in e.opcoes]
    m = re.match(r"(?:o |a )?(?:(primeir)|(segund)|(terceir)|(quart[ao]\b)|(quint)|(ultim))|^([1-9])$", t)
    if m and len(t) < 20 and not (m[4] and any("quarto" in d.palavras for d in e.opcoes)):
        n = int(m[7]) - 1 if m[7] else -1 if m[6] else next(i for i, g in enumerate(m.groups()) if g)
        return [e.opcoes[n].id] if n < len(e.opcoes) else []
    ws = fl.palavras(re.sub(r"^(?:e |eh |quero |so )+", "", t))
    certos = [d for d in e.opcoes if ws and ws <= d.palavras]
    if len(certos) > 1:
        certos = [d for d in certos if d.no_nome == ws]
    return [certos[0].id] if len(certos) == 1 else []


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if pergunta == FRASE:
        return None
    if _espera.pop(sessao, None) and re.fullmatch(r"(?:nao|nenhuma?|cancela|deixa(?: pra la)?|esquece|nada|melhor nao)(?: d[ae]l[ae]s|obrigado)?", _norm(pergunta).strip(" .!")):
        return ("Tudo bem, não mexi em nada.",) * 2
    p = _entender(pergunta)
    if not p:
        return None
    if _prova(sessao):
        return ("A prova só pergunta: não mexo na casa nela.",) * 2
    if not ha.configurada():
        return ha.FALTA, "Ainda não controlo a casa, senhor: falta ligar o Home Assistant. O que fazer está na tela."
    if p.agendar:
        return ("Ainda não deixo a casa agendada, senhor, e não mexi em nada. Posso fazer agora ou marcar um lembrete para esse horário.",) * 2
    return None


def serve(pergunta: str, sessao: str) -> bool:
    if _prova(sessao) or not ha.configurada():
        return False
    return pergunta == FRASE or bool((p := _entender(pergunta)) and p.ordens)


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if pergunta == FRASE:
        feito = _fila.pop(sessao, None)
        velho = _ultimo.get(sessao)
        if not feito and velho and time.time() - velho[0] < REPETE_S:      # "de novo"
            feito = velho[1:]
        if not feito:
            return ("O que devo fazer na casa, senhor?",) * 2
    else:
        p = _entender(pergunta)
        if not p or not p.ordens:
            return None
        feito = (p, {})
    _ultimo[sessao] = (time.time(), *feito)
    try:
        card, fala = _cuidar(*feito, sessao)
    except ha.ErroCasa as e:
        return (str(e),) * 2
    if feito[0].sobra:
        resto = f"Só cuidei da casa; peça em seguida: “{feito[0].sobra}”."
        card, fala = f"{card}\n\n{resto}", f"{fala} {resto}"
    return card, fala


# ── Fazer ────────────────────────────────────────────────────────────────────

def _cuidar(p: Pedido, escolhidos: dict[int, list[str]], sessao: str) -> tuple[str, str]:
    from services import agir
    todos = ap.ler()
    por_id = {d.id: d for d in todos}
    ditas: list[tuple[str, str]] = []
    livres, presos, perguntas = [], [], []
    for n, o in enumerate(p.ordens):
        if o.acao in _LEITURA:
            ditas.append(_ler(o, todos))
            continue
        ds, opcoes = ([por_id[i] for i in escolhidos[n] if i in por_id], []) if n in escolhidos else ap.achar(o, todos)
        if opcoes:
            perguntas.append((o, opcoes))
        elif not ds:
            ditas.append((_nao_achei(o, todos),) * 2)
        else:
            (presos if _precisa_do_sim(o, ds, todos) else livres).append((o, ds))
    if livres:
        o_que = _o_que(livres)
        _prontos[o_que] = (time.time(), livres, todos)
        ditas.append(agir.uma("mexer_na_casa", {"o_que": o_que}, sessao))
    if presos:
        ditas.append(_pedir_o_sim(presos, sessao))
        if perguntas:
            ditas.append((f"O pedido sobre {_dito(perguntas[0][0])} eu não fiz: peça de novo depois.",) * 2)
    elif perguntas:
        ditas.append(_perguntar(*perguntas[0], sessao))
        for o, _ in perguntas[1:]:
            ditas.append((f"O pedido “{o.dito}” eu não fiz: peça de novo depois, com o nome do aparelho.",) * 2)
    return "\n\n".join(c for c, _ in ditas), " ".join(f for _, f in ditas)


def _dito(o: Ordem) -> str:
    return f"“{o.dito}”"


def _o_que(pares: list) -> str:
    return "; ".join(f"{o.acao.replace('_', ' ')} {ap.lista([d.nome for d in ds[:6]])}" for o, ds in pares)[:200]


def _precisa_do_sim(o: Ordem, ds: list[ap.Aparelho], todos: list[ap.Aparelho]) -> bool:
    if any(ap.sensivel(d, todos) for d in ds):
        return True
    # todas as tomadas de uma vez: geladeira e roteador podem estar numa delas
    return o.acao == "desligar" and len(ds) > 1 and any(d.dominio in ("switch", "input_boolean") and not d.luz for d in ds)


_VERBO = {"ligar": "ligar", "desligar": "desligar", "abrir": "abrir", "fechar": "fechar", "trancar": "trancar", "destrancar": "destrancar",
          "armar": "armar", "desarmar": "desarmar", "cena": "ativar a cena"}


def _pedir_o_sim(presos: list, sessao: str) -> tuple[str, str]:
    fora = [ap.chamar(d) for _, ds in presos for d in ds if d.fora]
    presos = [(o, [d for d in ds if not d.fora]) for o, ds in presos]
    presos = [(o, ds) for o, ds in presos if ds]
    if not presos:
        return (f"Não deu, senhor: {ap.lista(fora)} está sem conexão.",) * 2
    pedido = secrets.token_hex(8)
    o_que = " e ".join(f"{_VERBO.get(o.acao, 'mudar')} {ap.lista([d.nome if o.acao == 'cena' else ap.chamar(d) for d in ds])}" for o, ds in presos)
    _protegidos[sessao] = (time.time() + CONFIRMA_S, pedido, [(o, [d.id for d in ds]) for o, ds in presos])
    aviso = f" ({ap.maiuscula(ap.lista(fora))} está sem conexão.)" if fora else ""
    return extras.confirmar(sessao, "casa_protegida", {"o_que": o_que, "pedido": pedido}, f"Posso {o_que}, senhor?{aviso}")


def _perguntar(o: Ordem, opcoes: list[ap.Aparelho], sessao: str) -> tuple[str, str]:
    _espera[sessao] = Espera(o, opcoes, time.time() + ESPERA_S)
    nomes = [d.nome + (f" ({d.comodo})" if d.comodo and not fl.palavras(d.comodo) <= d.no_nome else "") for d in opcoes]
    if len(opcoes) <= 4:
        r = f"Qual, senhor: {' ou '.join([', '.join(nomes[:-1]), nomes[-1]])}?"
        return r, r
    return "Qual delas, senhor?\n" + "\n".join(f"{i}. {n}" for i, n in enumerate(nomes, 1)), \
        f"Achei {len(opcoes)}, senhor. Qual delas? A lista está na tela."


def _nao_achei(o: Ordem, todos: list[ap.Aparelho]) -> str:
    if o.acao.endswith("_tudo"):
        return "Não achei nada para desligar aí, senhor."
    tipo = o.alvo & fl.APARELHOS
    perto = [d.nome for d in todos if d.dominio in ap._DOMINIOS[o.acao] and (not tipo or tipo & d.palavras)][:5]
    return f"Não achei no Home Assistant o aparelho de “{o.dito}”, senhor." + (f" Tenho: {ap.lista(perto)}." if perto else "")


# ── Perguntas ────────────────────────────────────────────────────────────────

def _ler(o: Ordem, todos: list[ap.Aparelho]) -> tuple[str, str]:
    onde = f" ({' '.join(sorted(o.alvo))})" if o.alvo else ""
    if o.acao == "listar":
        ds = [d for d in todos if d.dominio in ap.CONTROLA and d.dominio != "scene"]
        cenas = [d.nome for d in todos if d.dominio == "scene"]
        if not ds:
            return ("O Home Assistant respondeu, senhor, mas não tem aparelhos que eu controle.",) * 2
        linhas = [f"- {d.nome}{f' ({d.comodo})' if d.comodo else ''}: {ap.situacao(d)}" for d in ds[:60]]
        return f"{len(ds)} aparelhos, senhor:\n" + "\n".join(linhas) + (f"\nCenas: {', '.join(cenas[:20])}" if cenas else ""), \
            f"Vejo {len(ds)} aparelhos, senhor. A lista está na tela."
    if o.acao == "graus":
        return (_graus(o, todos),) * 2
    if o.acao in ("acesas", "ligados"):
        ds = [d for d in todos if (d.luz if o.acao == "acesas" else d.dominio in ap.LIGAVEIS) and o.alvo <= d.palavras]
        if not ds:
            return (f"Não achei {'luzes' if o.acao == 'acesas' else 'aparelhos'} no Home Assistant{onde}, senhor.",) * 2
        acesos, fora = [d for d in ds if d.ligado], [d.nome for d in ds if d.fora]
        r = (f"{'Está' if len(acesos) == 1 else 'Estão'} {'aces' if o.acao == 'acesas' else 'ligad'}{'a' if o.acao == 'acesas' else 'o'}"
             f"{'s' if len(acesos) > 1 else ''}, senhor: {ap.lista([d.nome for d in acesos])}." if acesos else
             f"{'Nenhuma luz acesa' if o.acao == 'acesas' else 'Nada ligado'}{onde}, senhor.")
        return (r + (f" Sem conexão: {ap.lista(fora)}." if fora else ""),) * 2
    ds, opcoes = ap.achar(o, todos)
    ds = ds or opcoes
    if not ds:
        return (_nao_achei(o, todos),) * 2
    return ("; ".join(ap.maiuscula(f"{ap.chamar(d)} está {ap.situacao(d)}") for d in ds[:8]) + ", senhor.",) * 2


def _graus(o: Ordem, todos: list[ap.Aparelho]) -> str:
    medidos = []
    for d in todos:
        v = d.estado if d.dominio == "sensor" and d.attrs.get("device_class") == "temperature" else \
            d.attrs.get("current_temperature") if d.dominio == "climate" else None
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if o.alvo <= d.palavras and -30 < v < 60:
            medidos.append((d.dominio != "sensor", d.nome, v))
    if not medidos:
        return f"Não tenho sensor de temperatura {'nesse lugar' if o.alvo else 'na casa'}, senhor."
    medidos = [m for m in sorted(medidos) if m[0] == min(medidos)[0]]
    if len(medidos) == 1:
        return f"{ap.graus(medidos[0][2])}, senhor."
    return "; ".join(f"{n}: {ap.graus(v)}" for _, n, v in medidos[:6]) + ", senhor."


# ── Ferramentas ──────────────────────────────────────────────────────────────

@ferramenta("mexer_na_casa", "Uso interno da regra da casa.", {"o_que": {"type": "string"}}, acao=True, rotulo=PASSO, obrigatorios=("o_que",),
            quando=r"(?!)", nivel="avisa")
def mexer_na_casa(o_que: str) -> Resultado:
    quando, pares, todos = _prontos.pop(o_que, (0, [], []))
    if time.time() - quando > 30:
        return Resultado(False, "Esse pedido já passou, senhor. Não mexi em nada.")
    return _executar(pares, todos)


def _executar(pares: list, todos: list) -> Resultado:
    ok, texto, volta = ap.fazer(pares, todos)
    return Resultado(ok, texto, texto, (lambda: volta()) if volta else None)


@ferramenta("casa_protegida", "Uso interno: fechadura, portão, alarme e gás, depois do sim.",
            {"o_que": {"type": "string"}, "pedido": {"type": "string"}}, acao=True, rotulo=PASSO, obrigatorios=("o_que", "pedido"),
            quando=r"(?!)", confirma=True)
def casa_protegida(o_que: str, pedido: str) -> Resultado:
    achado = next((s for s, (ate, n, _) in _protegidos.items() if secrets.compare_digest(n, pedido) and time.time() <= ate), None)
    if achado is None:
        return Resultado(False, "Essa confirmação não vale mais, senhor. Não mexi em nada; peça de novo.")
    _, _, ordens = _protegidos.pop(achado)       # uso unico
    try:
        todos = ap.ler()
    except ha.ErroCasa as e:
        return Resultado(False, str(e))
    por_id = {d.id: d for d in todos}
    ok, texto, _ = ap.fazer([(o, [por_id[i] for i in ids if i in por_id]) for o, ids in ordens], todos)
    return Resultado(ok, texto)                  # sem desfazer: "desfaz" destrancaria a porta sem o "sim"


@ferramenta("controlar_casa", "Luz, tomada, TV, ar, ventilador, cortina e cenas da casa.",
            {"ordem": {"type": "string", "description": "uma ordem curta: 'acende a luz da sala', 'ar do quarto em 22 graus'"}},
            acao=True, rotulo=PASSO, obrigatorios=("ordem",), disponivel=ha.configurada, quando=_PALAVRA, nivel="avisa")
def controlar_casa(ordem: str) -> Resultado:
    p = _entender(ordem)
    if not p or not p.ordens or p.sobra or any(o.acao in _LEITURA for o in p.ordens):
        return Resultado(False, "Não entendi o que fazer na casa, senhor. Não mexi em nada.")
    # quem chama e o modelo: aparelho e hora saem da frase do Senhor
    ditos = [q for t, q in _ditos.values() if time.time() - t < 180]
    pediu = max(_ditos.values(), default=(0, ""))[1] if ditos else ""
    if not all(o.alvo <= fl.palavras(pediu) or o.acao.endswith("_tudo") and "tudo" in _norm(pediu) for o in p.ordens):
        return Resultado(False, "O senhor não pediu isso na casa. Não mexi em nada.")
    if re.search(rf"{fl._HORA}|\b(?:em|daqui a) \w+ (?:minutos?|horas?|segundos?)\b|\b(?:tod[oa]s? (?:dia|noite|manha)|amanha|quando|sempre)\b", _norm(pediu)):
        return Resultado(False, "Ainda não deixo a casa agendada, senhor. Não mexi em nada.")
    try:
        todos = ap.ler()
        pares = []
        for o in p.ordens:
            ds, opcoes = ap.achar(o, todos)
            if opcoes:
                return Resultado(False, f"Qual, senhor: {ap.lista([d.nome for d in opcoes[:6]])}? Não mexi em nada.")
            if not ds:
                return Resultado(False, _nao_achei(o, todos))
            if _precisa_do_sim(o, ds, todos):
                return Resultado(False, f"Isso eu só faço com o seu sim, senhor. Peça só isto: “{o.dito}”.")
            pares.append((o, ds))
        ok, texto, volta = ap.fazer(pares, todos)
    except ha.ErroCasa as e:
        return Resultado(False, str(e))
    return Resultado(ok, texto, texto, (lambda: volta()) if volta else None)


async def laco() -> None:
    """Os nomes e comodos em dia, para a frase ser entendida sem esperar a rede."""
    while True:
        if ha.configurada():
            try:
                await asyncio.to_thread(ap.ler)
            except ha.ErroCasa:
                pass
        await asyncio.sleep(ha.COMODOS_S)
