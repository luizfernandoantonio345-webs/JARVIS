"""Especificações de hardware: parsing resiliente, sem depender da máquina."""
from __future__ import annotations

from services import hardware as hw


def test_discos_ignora_loop_e_le_modelo(monkeypatch):
    saida = ("loop0          4096   0 \n"
             "nvme0n1 SM2P41D8Q-512GC1 512110190592   0 nvme\n"
             "sda   Samsung SSD 870 1000204886016   0 sata\n"
             "sdb   WDC WD10 1000204886016   1 sata\n")
    monkeypatch.setattr(hw, "_rodar", lambda cmd, segundos=8: saida)
    monkeypatch.setattr(hw, "_temperatura", lambda n: None)
    d = hw.discos_fisicos()
    nomes = {x["nome"]: x for x in d}
    assert "loop0" not in nomes
    assert nomes["nvme0n1"]["modelo"] == "SM2P41D8Q-512GC1"
    assert nomes["nvme0n1"]["tipo"] == "SSD" and nomes["nvme0n1"]["conexao"] == "NVME"
    assert nomes["sdb"]["tipo"] == "HDD"          # ROTA=1
    assert nomes["nvme0n1"]["tamanho_gb"] > 500


def test_cpu_le_proc(monkeypatch, tmp_path):
    fake = tmp_path / "cpuinfo"
    fake.write_text("processor\t: 0\nmodel name\t: AMD Ryzen 7\ncore id\t: 0\n"
                    "processor\t: 1\nmodel name\t: AMD Ryzen 7\ncore id\t: 1\n")
    import builtins
    orig = builtins.open
    monkeypatch.setattr(builtins, "open", lambda p, *a, **k: orig(fake) if p == "/proc/cpuinfo" else orig(p, *a, **k))
    c = hw.cpu()
    assert "Ryzen" in c["modelo"] and c["threads"] == 2


def test_gpu_nvidia(monkeypatch):
    monkeypatch.setattr(hw.shutil, "which", lambda b: "/usr/bin/nvidia-smi" if b == "nvidia-smi" else None)
    monkeypatch.setattr(hw, "_rodar", lambda cmd, segundos=8: "NVIDIA RTX 4050, 6141, 4980, 59\n")
    g = hw.gpu()
    assert g[0]["nome"] == "NVIDIA RTX 4050" and g[0]["vram_total_mb"] == 6141.0


def test_resumo_falado_vazio():
    assert "Não consegui" in hw.resumo_falado({})


def test_resumo_falado_monta_frase():
    specs = {"cpu": {"modelo": "Ryzen 7", "nucleos": 8}, "memoria": {"total_gb": 31.0},
             "discos": [{"tipo": "SSD", "modelo": "SM2P41", "tamanho_gb": 512.0}],
             "gpu": [{"nome": "RTX 4050", "vram_total_mb": 6141}]}
    t = hw.resumo_falado(specs)
    assert "Ryzen 7" in t and "31 GB" in t and "SSD SM2P41" in t and "RTX 4050" in t
