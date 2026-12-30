#!/usr/bin/env python3
"""Amostras da voz sem internet, para escolher o tom ouvindo.

Grava um WAV por ajuste e nao usa a rede. O escolhido vai no .env, em
JARVIS_VOZ_RESERVA_SEMITONS.

    .venv/bin/python scripts/voz_reserva.py                    # 0, 4, 5, 6, 7 e 8 semitons
    .venv/bin/python scripts/voz_reserva.py --modelo voz.onnx  # testa outro modelo Piper
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from extras._voz_offline import reserva  # noqa: E402

TEXTO = "Bom dia, senhor. O senhor tem dois lembretes hoje: o primeiro é às nove horas."


def main(args: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Grava amostras da voz de reserva (Piper).")
    ap.add_argument("--modelo", help="arquivo .onnx (com o .onnx.json ao lado)")
    ap.add_argument("--saida", default=str(Path(tempfile.gettempdir()) / "friday-vozes"))
    ap.add_argument("--semitons", type=float, nargs="+", default=[0, 4, 5, 6, 7, 8])
    ap.add_argument("--texto", default=TEXTO)
    a = ap.parse_args(args)
    if a.modelo:
        if not Path(a.modelo).is_file() or not Path(f"{a.modelo}.json").is_file():
            print(f"não achei {a.modelo} e {a.modelo}.json")
            return 1
        os.environ["JARVIS_PIPER_VOZ"] = a.modelo
    if (motivo := reserva.falta()):
        print(f"não dá para gravar: {motivo}")
        return 1
    pasta = Path(a.saida)
    pasta.mkdir(parents=True, exist_ok=True)
    for st in a.semitons:
        os.environ["JARVIS_VOZ_RESERVA_SEMITONS"] = str(st)
        wav = reserva.sintetizar(a.texto)
        if not wav:
            print(f"não gravei: {reserva.falta()}")
            return 1
        e = reserva.estado()
        if not e["semitons"] and st:
            print(f"{e['modelo']} já tem voz aguda ({e['tom_natural_hz']} Hz): sai sem ajuste")
            (pasta / f"{e['modelo']}.wav").write_bytes(wav)
            break
        arq = pasta / f"{e['modelo']}_{e['semitons']:g}.wav"
        arq.write_bytes(wav)
        print(arq)
    return 0


if __name__ == "__main__":
    sys.exit(main())
