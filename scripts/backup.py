"""Backup da Sexta-Feira: historico, memoria e configuracoes.

    .venv/bin/python scripts/backup.py            faz o backup de hoje
    .venv/bin/python scripts/backup.py --listar   mostra os backups

Destino: ~/.local/share/jarvis/backups/jarvis-AAAA-MM-DD.tar.gz (so voce le).
Guarda os ultimos 14. Bancos SQLite sao copiados pela API de backup do proprio
SQLite: copia consistente mesmo com a Sexta-Feira gravando no arquivo.
Roda todo dia pelo timer jarvis-backup (scripts/instalar_servico.sh).
Restaurar: tar -xzf <arquivo> -C ~/projetos/JARVIS   (com a Sexta-Feira parada)
"""
import datetime
import os
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DESTINO = Path.home() / ".local/share/jarvis/backups"
MANTER = 14

BANCOS = ["memory.db", "data/jarvis_memory.db",
          *sorted(p.relative_to(RAIZ).as_posix() for pasta in ("backend/data", "backend/data/extras")
                  for p in (RAIZ / pasta).glob("*.db"))]      # um banco novo entra sozinho
ARQUIVOS = [".env", "backend/data/jarvis_memory.json"]


def fazer() -> Path:
    DESTINO.mkdir(parents=True, exist_ok=True)
    os.chmod(DESTINO, 0o700)
    hoje = datetime.date.today().isoformat()
    final = DESTINO / f"jarvis-{hoje}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for rel in BANCOS:
            orig = RAIZ / rel
            if not orig.exists():
                continue
            copia = tmp / rel
            copia.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(f"file:{orig}?mode=ro", uri=True) as src, sqlite3.connect(copia) as dst:
                src.backup(dst)
        parcial = final.with_suffix(".parcial")
        with tarfile.open(parcial, "w:gz") as tar:
            for rel in BANCOS:
                if (tmp / rel).exists():
                    tar.add(tmp / rel, arcname=rel)
            for rel in ARQUIVOS:
                if (RAIZ / rel).exists():
                    tar.add(RAIZ / rel, arcname=rel)
        os.chmod(parcial, 0o600)
        parcial.replace(final)
    for velho in sorted(DESTINO.glob("jarvis-*.tar.gz"))[:-MANTER]:
        velho.unlink()
    return final


if __name__ == "__main__":
    if "--listar" in sys.argv:
        for f in sorted(DESTINO.glob("jarvis-*.tar.gz")):
            print(f"{f.name}  {f.stat().st_size / 1e6:.1f} MB")
        sys.exit(0)
    f = fazer()
    print(f"backup: {f} ({f.stat().st_size / 1e6:.1f} MB)")
