"""
Limpeza de arquivos temporarios com dry-run obrigatorio.

1. plan() varre SO as pastas temporarias conhecidas do sistema atual e monta
   a lista exata de arquivos que seriam apagados. Nada e apagado.
2. A tela mostra o plano; o usuario confirma.
3. execute(plan_id) apaga exatamente os arquivos do plano, revalidando cada um
   (continua dentro da pasta, nao virou link, mesmo tamanho e data). O plano
   vale por 10 minutos e so pode ser usado uma vez.

Regras de seguranca (valem nas duas etapas):
- so arquivos regulares; links simbolicos e sockets ficam;
- sem uso (mtime E atime) ha pelo menos min_age_hours (padrao 24 h): o que
  um programa aberto esta usando agora nao entra;
- no Linux/macOS, so arquivos do proprio usuario;
- nunca sai das pastas da lista (caminho resolvido e conferido);
- a pasta raiz nunca e apagada; subpastas so se ficarem vazias.
"""
from __future__ import annotations

import os
import secrets
import stat
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from features import actionlog

PLAN_TTL_S = 600
MAX_FILES = 50_000
DEFAULT_MIN_AGE_H = 24.0


def temp_roots() -> list[Path]:
    """Pastas temporarias conhecidas que existem neste PC."""
    home = Path.home()
    cands: list[Path] = [Path(tempfile.gettempdir())]
    if sys.platform == "win32":
        for var in ("TEMP", "TMP"):
            if os.environ.get(var):
                cands.append(Path(os.environ[var]))
        local = os.environ.get("LOCALAPPDATA")
        if local:
            cands += [Path(local) / "Temp", Path(local) / "CrashDumps",
                      Path(local) / "Microsoft" / "Windows" / "Explorer" / "ThumbCacheToDelete"]
        windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
        if windir:
            cands.append(Path(windir) / "Temp")  # sem admin, so o que o usuario pode apagar
    elif sys.platform == "darwin":
        cands += [home / "Library" / "Caches" / "com.apple.QuickLook.thumbnailcache"]
    else:
        cands += [Path("/var/tmp"), home / ".cache" / "thumbnails"]
    out: list[Path] = []
    for c in cands:
        try:
            r = c.resolve()
        except OSError:
            continue
        if r.is_dir() and r not in out and r != Path(r.anchor) and r != home.resolve():
            out.append(r)
    return out


def _protected_dirs() -> list[Path]:
    """Pastas dentro do temp que nunca sao tocadas (dados da propria Sexta-Feira)."""
    prot = []
    for var in ("JARVIS_V6_DB", "JARVIS_RECORDINGS_DIR"):
        v = os.environ.get(var)
        if v:
            p = Path(v).expanduser()
            prot.append((p.parent if p.suffix else p).resolve())
    return prot


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _eligible(st: os.stat_result, cutoff: float, uid: int | None) -> bool:
    if not stat.S_ISREG(st.st_mode):
        return False
    if uid is not None and st.st_uid != uid:
        return False
    return max(st.st_mtime, st.st_atime) < cutoff


@dataclass
class Plan:
    id: str
    created: float
    min_age_h: float
    roots: list[Path]
    files: list[tuple[str, int, float]] = field(default_factory=list)  # caminho, tamanho, mtime
    truncated: bool = False
    used: bool = False

    @property
    def total(self) -> int:
        return sum(f[1] for f in self.files)

    def summary(self, top: int = 40) -> dict:
        by_root: dict[str, dict[str, int]] = {}
        for path, size, _ in self.files:
            root = next((str(r) for r in self.roots if _inside(Path(path), r)), "?")
            agg = by_root.setdefault(root, {"count": 0, "bytes": 0})
            agg["count"] += 1
            agg["bytes"] += size
        largest = sorted(self.files, key=lambda f: f[1], reverse=True)[:top]
        return {
            "plan_id": self.id, "dry_run": True, "count": len(self.files), "bytes": self.total,
            "min_age_hours": self.min_age_h, "expires_at": self.created + PLAN_TTL_S,
            "truncated": self.truncated,
            "roots": [{"path": r, **v} for r, v in sorted(by_root.items(), key=lambda kv: -kv[1]["bytes"])],
            "scanned_roots": [str(r) for r in self.roots],
            "largest": [{"path": p, "bytes": s, "mtime": m} for p, s, m in largest],
        }


_plans: dict[str, Plan] = {}
_lock = threading.Lock()


def plan(min_age_hours: float = DEFAULT_MIN_AGE_H, roots: list[Path] | None = None) -> dict:
    """Dry-run: lista o que seria apagado. Nao apaga nada."""
    min_age_hours = max(1.0, float(min_age_hours))
    roots = [Path(r).resolve() for r in (roots if roots is not None else temp_roots())]
    cutoff = time.time() - min_age_hours * 3600
    uid = os.getuid() if hasattr(os, "getuid") else None
    protected = _protected_dirs()
    p = Plan(id=secrets.token_urlsafe(12), created=time.time(), min_age_h=min_age_hours, roots=roots)
    seen: set[str] = set()
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            d = Path(dirpath)
            if any(_inside(d, pr) for pr in protected):
                dirnames[:] = []
                continue
            for name in filenames:
                fp = d / name
                key = str(fp)
                if key in seen:
                    continue
                try:
                    st = os.lstat(fp)
                except OSError:
                    continue
                if _eligible(st, cutoff, uid):
                    seen.add(key)
                    p.files.append((key, st.st_size, st.st_mtime))
                    if len(p.files) >= MAX_FILES:
                        p.truncated = True
                        break
            if p.truncated:
                break
        if p.truncated:
            break
    with _lock:
        now = time.time()
        for k in [k for k, v in _plans.items() if now - v.created > PLAN_TTL_S]:
            del _plans[k]
        _plans[p.id] = p
    s = p.summary()
    actionlog.record("pc", "cleanup.plan", {"count": s["count"], "bytes": s["bytes"],
                                            "roots": s["scanned_roots"]}, dry_run=True)
    return s


class PlanError(ValueError):
    pass


def execute(plan_id: str) -> dict:
    """Apaga exatamente os arquivos do plano, revalidando cada um."""
    with _lock:
        p = _plans.get(plan_id)
        if p is None:
            raise PlanError("plano inexistente ou expirado: rode a simulacao de novo")
        if p.used:
            raise PlanError("este plano ja foi executado")
        if time.time() - p.created > PLAN_TTL_S:
            del _plans[plan_id]
            raise PlanError("plano expirado (10 min): rode a simulacao de novo")
        p.used = True
    uid = os.getuid() if hasattr(os, "getuid") else None
    cutoff = time.time() - p.min_age_h * 3600
    deleted = freed = 0
    skipped: list[dict] = []
    touched_dirs: set[Path] = set()
    for path, size, mtime in p.files:
        fp = Path(path)
        try:
            parent = fp.parent.resolve()
            root = next((r for r in p.roots if _inside(parent, r)), None)
            st = os.lstat(fp)
            if root is None:
                reason = "fora das pastas temporarias"
            elif st.st_size != size or st.st_mtime != mtime:
                reason = "mudou desde a simulacao"
            elif not _eligible(st, cutoff, uid):
                reason = "nao e mais elegivel"
            else:
                reason = ""
            if reason:
                skipped.append({"path": path, "reason": reason})
                continue
            os.remove(fp)
            deleted += 1
            freed += size
            touched_dirs.add(parent)
        except FileNotFoundError:
            continue
        except OSError as exc:  # em uso (Windows), sem permissao...
            skipped.append({"path": path, "reason": exc.strerror or type(exc).__name__})
    removed_dirs = 0
    for d in sorted(touched_dirs, key=lambda x: len(x.parts), reverse=True):
        cur = d
        while cur not in p.roots and any(_inside(cur, r) for r in p.roots):
            try:
                cur.rmdir()  # so remove se estiver vazia
                removed_dirs += 1
            except OSError:
                break
            cur = cur.parent
    result = {"plan_id": plan_id, "dry_run": False, "deleted": deleted, "freed_bytes": freed,
              "removed_dirs": removed_dirs, "skipped": len(skipped), "skipped_sample": skipped[:20]}
    actionlog.record("pc", "cleanup.execute", {k: v for k, v in result.items() if k != "skipped_sample"},
                     dry_run=False, ok=True)
    return result
