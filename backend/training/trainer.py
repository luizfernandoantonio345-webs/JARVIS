"""
Ajuste fino LoRA (docs/v6/ROADMAP.md, item 14).

Treina um adaptador LoRA pequeno sobre um modelo aberto com os pares do
conjunto de treino (training/exportar.py). So a resposta conta na perda: o
modelo aprende a responder, nao a repetir a pergunta.

O modelo base padrao e pequeno (Qwen2.5 0,5B) para caber no PC junto com o
Ollama; JARVIS_TREINO_BASE troca. Usa a GPU quando ha memoria livre,
senao a CPU (mais lento, mesmo resultado).
"""
from __future__ import annotations

import logging
import os
import random
import time
from pathlib import Path

log = logging.getLogger("jarvis.treino")

PADRAO = {
    "base_model": "Qwen/Qwen2.5-0.5B-Instruct",
    "lora_r": 8,
    "lora_alpha": 16,
    "lora_dropout": 0.05,
    "epochs": 2,
    "learning_rate": 5e-5,     # 2e-4 decorou o estilo e piorou na prova (7 -> 4)
    "max_len": 384,
    "seed": 7,
}
# Mesmo tom do modelo local em producao (ai/client.py), em versao curta.
SISTEMA = ("Você é a Sexta-Feira, assistente pessoal do Senhor. Responda em português, seja conciso e direto. "
           "Chame o usuário de 'Senhor'.")
MIN_EXEMPLOS = 10


def config(extra: dict | None = None) -> dict:
    cfg = {**PADRAO, **(extra or {})}
    if os.getenv("JARVIS_TREINO_BASE"):
        cfg["base_model"] = os.environ["JARVIS_TREINO_BASE"]
    return cfg


def mensagens(pergunta: str, resposta: str | None = None) -> list[dict]:
    msgs = [{"role": "system", "content": SISTEMA}, {"role": "user", "content": pergunta}]
    if resposta is not None:
        msgs.append({"role": "assistant", "content": resposta})
    return msgs


def tokenizar(tok, exemplo: dict, max_len: int) -> tuple[list[int], list[int]]:
    """(input_ids, labels): labels = -100 no prompt, so a resposta ensina."""
    prompt = tok.apply_chat_template(mensagens(exemplo["pergunta"]), tokenize=False, add_generation_prompt=True)
    inteiro = tok.apply_chat_template(mensagens(exemplo["pergunta"], exemplo["resposta"]), tokenize=False)
    ids_p = tok(prompt, add_special_tokens=False)["input_ids"]
    ids = tok(inteiro, add_special_tokens=False)["input_ids"][:max_len]
    labels = [-100] * min(len(ids_p), len(ids)) + ids[len(ids_p):]
    return ids, labels[:len(ids)]


def dispositivo(min_livre_mb: int = 2500) -> str:
    try:
        import torch
        if torch.cuda.is_available():
            livre, _ = torch.cuda.mem_get_info()
            if livre / 2**20 >= min_livre_mb:
                return "cuda"
    except Exception:
        pass
    return "cpu"


def carregar(base: str, adaptador: str | Path | None = None, device: str | None = None):
    """(modelo, tokenizer). Com adaptador, aplica o LoRA salvo."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    device = device or dispositivo()
    tok = AutoTokenizer.from_pretrained(base)
    dtype = torch.bfloat16 if device == "cuda" else torch.float32
    modelo = AutoModelForCausalLM.from_pretrained(base, dtype=dtype).to(device)
    if adaptador:
        from peft import PeftModel
        modelo = PeftModel.from_pretrained(modelo, str(adaptador)).to(device)
    modelo.eval()
    return modelo, tok


def perda(modelo, tok, exemplos: list[dict], max_len: int = PADRAO["max_len"]) -> float:
    """Perda media so nas respostas (menor = o modelo conhece melhor essas respostas)."""
    import torch
    if not exemplos:
        return float("nan")
    total, n = 0.0, 0
    with torch.no_grad():
        for e in exemplos:
            ids, labels = tokenizar(tok, e, max_len)
            if all(l == -100 for l in labels):
                continue
            out = modelo(input_ids=torch.tensor([ids], device=modelo.device),
                         labels=torch.tensor([labels], device=modelo.device))
            total += float(out.loss)
            n += 1
    return total / n if n else float("nan")


def gerar(modelo, tok, pergunta: str, max_novos: int = 160) -> str:
    import torch
    texto = tok.apply_chat_template(mensagens(pergunta), tokenize=False, add_generation_prompt=True)
    ids = tok(texto, return_tensors="pt").to(modelo.device)
    with torch.no_grad():
        out = modelo.generate(**ids, max_new_tokens=max_novos, do_sample=False,
                              pad_token_id=tok.pad_token_id or tok.eos_token_id)
    return tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True).strip()


def treinar(treino: list[dict], saida: str | Path, cfg: dict | None = None, modelo=None, tok=None) -> dict:
    """Treina o LoRA e salva o adaptador em `saida`. Devolve {ok, motivo|perdas, segundos}."""
    cfg = config(cfg)
    if len(treino) < cfg.get("min_exemplos", MIN_EXEMPLOS):
        return {"ok": False, "motivo": f"poucos exemplos ({len(treino)}); o minimo e {MIN_EXEMPLOS}"}
    import torch
    from peft import LoraConfig, get_peft_model
    t0 = time.time()
    random.seed(cfg["seed"])
    torch.manual_seed(cfg["seed"])
    if modelo is None or tok is None:
        modelo, tok = carregar(cfg["base_model"])
    modelo = get_peft_model(modelo, LoraConfig(
        r=cfg["lora_r"], lora_alpha=cfg["lora_alpha"], lora_dropout=cfg["lora_dropout"],
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], task_type="CAUSAL_LM"))
    modelo.train()
    opt = torch.optim.AdamW([p for p in modelo.parameters() if p.requires_grad], lr=cfg["learning_rate"], weight_decay=0.0)
    lotes = [tokenizar(tok, e, cfg["max_len"]) for e in treino]
    perdas = []
    for epoca in range(cfg["epochs"]):
        random.shuffle(lotes)
        soma = 0.0
        for ids, labels in lotes:
            out = modelo(input_ids=torch.tensor([ids], device=modelo.device),
                         labels=torch.tensor([labels], device=modelo.device))
            out.loss.backward()
            torch.nn.utils.clip_grad_norm_(modelo.parameters(), 1.0)
            opt.step()
            opt.zero_grad()
            soma += float(out.loss)
        perdas.append(round(soma / len(lotes), 4))
        log.info("[TREINO] epoca %d/%d perda %.4f", epoca + 1, cfg["epochs"], perdas[-1])
    modelo.eval()
    Path(saida).mkdir(parents=True, exist_ok=True)
    modelo.save_pretrained(str(saida))
    tok.save_pretrained(str(saida))
    return {"ok": True, "perdas": perdas, "segundos": round(time.time() - t0, 1), "modelo": modelo, "tok": tok,
            "config": dict(cfg)}
