"""Proposta, cobranca e planilha: so com o que o Senhor informou."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from .banco import Freela
from .datas import br, hoje
from .dinheiro import brl


def _branco(o_que: str) -> str:
    return f"**[preencher: {o_que}]**"


def _dono() -> str:
    from services.command_agent import _nome_do_dono
    return _nome_do_dono().strip()


def quando(f: Freela, p) -> str:
    if p.marco == "data":
        return f"em {br(p.vence)}"
    return "na entrega"


def parcelas_ditas(f: Freela) -> list[str]:
    return [f"{brl(p.valor)} {quando(f, p)}" for p in f.parcelas]


def proposta(f: Freela) -> tuple[str, list[str]]:
    """(markdown, o que ficou em branco)."""
    faltas: list[str] = []

    def ou(valor: str, o_que: str) -> str:
        if not valor:
            faltas.append(o_que)
        return valor or _branco(o_que)

    itens = [x.strip() for x in re.split(r"[;,\n]| e (?=\w+$)", f.escopo) if x.strip()]
    escopo = "\n".join(f"- {x[:1].upper() + x[1:]}" for x in itens)
    combinado = not any(p.marco == "indefinido" for p in f.parcelas)
    pagto = "\n".join(f"- {x}" for x in parcelas_ditas(f)) if combinado else ""
    projeto = ou(f.projeto, "nome do projeto")
    return (
        f"# Proposta: {projeto}\n\n"
        f"**Cliente:** {f.cliente}  \n**Data:** {br(hoje())}  \n**Responsável:** {ou(_dono(), 'seu nome')}  \n"
        f"**Contato:** {ou('', 'telefone ou e-mail')}\n\n"
        f"## Escopo\n\n{ou(escopo, 'o que está incluído')}\n\n**Não está incluído:** {ou('', 'o que fica de fora')}\n\n"
        f"## Prazo\n\n{('Entrega em ' + br(f.entrega) + '.') if f.entrega else ou('', 'data de entrega')}\n\n"
        f"## Valor\n\n{brl(f.valor)}\n\n"
        f"## Condições\n\n**Pagamento:**\n\n{ou(pagto, 'como e quando será pago')}\n\n"
        f"**Meio de pagamento:** {ou('', 'Pix, transferência...')}\n\n"
        f"**Revisões incluídas:** {ou('', 'quantas')}\n\n**Validade da proposta:** {ou('', 'até quando vale')}\n"), faltas


def gravar_novo(pasta: Path, nome: str, conteudo: str, bom: str = "utf-8") -> Path:
    """Nunca por cima de um arquivo que o Senhor pode ter editado."""
    pasta.mkdir(parents=True, exist_ok=True)
    nome = re.sub(r"[^\w \-]+", " ", nome)
    nome = re.sub(r"\s+", " ", nome).strip()[:100]
    ext = ".csv" if bom == "utf-8-sig" else ".md"
    for n in range(1, 1000):
        p = pasta / (f"{nome}{f' ({n})' if n > 1 else ''}{ext}")
        try:
            with open(p, "x", encoding=bom, newline="") as a:
                a.write(conteudo)
            return p
        except FileExistsError:
            continue
    raise OSError("já há cópias demais desse arquivo")


def cobranca(f: Freela) -> tuple[str, str]:
    """(gentil, firme), com valor e data do que esta em aberto."""
    nome = f.cliente.split()[0] if len(f.cliente.split()) < 4 else f.cliente
    projeto = f"do projeto “{f.projeto}”" if f.projeto else "do projeto"
    venc = f.vencidas()
    if venc:
        valor, data = sum(v for _, v, _ in venc), min(d for *_, d in venc)
        dias = (hoje() - data).days
        prazo = f"que venceu em {br(data)}" if len(venc) == 1 else f"em aberto desde {br(data)}"
        firme = (f"consta em aberto o pagamento de {brl(valor)} {projeto}, {prazo} (há {dias} dia{'s' if dias > 1 else ''}). "
                 "Peço que faça o pagamento ou me diga em que data ele será feito.")
    else:
        _, valor, data = f.em_aberto()[0]
        prazo = "" if not data else "que vence hoje" if data == hoje() else f"com vencimento em {br(data)}"
        firme = (f"o pagamento de {brl(valor)} {projeto} " + (f"{prazo.replace('com vencimento', 'vence').replace('que ', '')}. Conto com ele na data combinada."
                 if data else "está em aberto. Peço que me diga em que data ele será feito."))
        prazo = prazo or "que está em aberto"
    fim = f"\n{_dono()}" if _dono() else ""
    return (f"Olá, {nome}, tudo bem? Passando para lembrar do pagamento de {brl(valor)} {projeto}, {prazo}. "
            f"Se já tiver pago, pode desconsiderar. Qualquer dúvida, é só me chamar. Obrigado!{fim}",
            f"Olá, {nome}. {firme[:1].upper() + firme[1:]} Fico no aguardo. Obrigado.{fim}")


def _celula(x: str) -> str:
    return "'" + x if x[:1] in "=+-@\t\r" and x else x      # planilha nao executa o que veio de texto


def planilha(fs: list[Freela]) -> str:
    s = io.StringIO()
    w = csv.writer(s, delimiter=";", lineterminator="\r\n")
    w.writerow(["cliente", "projeto", "situacao", "valor", "recebido", "a_receber", "criado", "entrega", "terminado", "parcelas", "pagamentos"])
    num = lambda c: f"{c // 100},{c % 100:02d}"
    for f in fs:
        w.writerow([_celula(f.cliente), _celula(f.projeto), f.estado, num(f.valor), num(f.pago), num(0 if f.estado == "cancelado" else f.saldo), br(f.criado),
                    br(f.entrega) if f.entrega else "", br(f.terminado) if f.terminado else "",
                    " | ".join(parcelas_ditas(f)), " | ".join(f"{num(v)} em {br(d)}" for _, v, d in f.pagos)])
    return s.getvalue()
