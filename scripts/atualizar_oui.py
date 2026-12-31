#!/usr/bin/env python3
"""Atualiza a tabela de fabricantes (OUI) da Sexta-Feira.

Baixa o arquivo publico do Wireshark (so leitura de dado publico; NAO envia
nada do dono) e grava em backend/data/oui.txt no formato que services/ti.py le.
E so com isso que "quem esta na minha rede" mostra a marca de cada aparelho.

    .venv/bin/python scripts/atualizar_oui.py
"""
from __future__ import annotations

import re
import sys
import urllib.request
from pathlib import Path

DEST = Path(__file__).resolve().parent.parent / "backend" / "data" / "oui.txt"
FONTES = (
    "https://www.wireshark.org/download/automated/data/manuf",
    "https://raw.githubusercontent.com/wireshark/wireshark/master/manuf",
)


def baixar() -> str:
    for url in FONTES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "jarvis-oui-update"})
            with urllib.request.urlopen(req, timeout=60) as r:   # noqa: S310 (host fixo, publico)
                txt = r.read().decode("utf-8", "replace")
            if len(txt) > 100_000:
                print(f"baixado de {url} ({len(txt):,} bytes)")
                return txt
        except Exception as e:
            print(f"  falhou {url}: {e}")
    sys.exit("sem internet ou fontes fora do ar; tabela nao atualizada")


def converter(src: str) -> list[str]:
    out, vistos = [], set()
    for l in src.splitlines():
        if l.startswith("#") or not l.strip():
            continue
        p = l.split("\t")
        mac = p[0].strip().split("/")[0].replace(":", "").upper()
        if len(mac) < 6 or not re.fullmatch(r"[0-9A-F]+", mac[:6]) or mac[:6] in vistos:
            continue
        nome = (p[2].strip() if len(p) > 2 and p[2].strip()
                else p[1].strip() if len(p) > 1 else "")
        if not nome:
            continue
        vistos.add(mac[:6])
        out.append(f"{mac[:6]} {nome}")
    return out


def main() -> None:
    linhas = converter(baixar())
    if len(linhas) < 10_000:
        sys.exit(f"arquivo suspeito ({len(linhas)} prefixos); nao gravei")
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text("# Fabricantes por OUI (fonte: Wireshark manuf). "
                    "Atualize com scripts/atualizar_oui.py\n" + "\n".join(linhas) + "\n",
                    encoding="utf-8")
    print(f"{len(linhas):,} fabricantes gravados em {DEST}")


if __name__ == "__main__":
    main()
