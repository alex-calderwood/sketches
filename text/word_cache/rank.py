#!/usr/bin/env python3
"""
Rank the chains in ladder_output.txt by their probability under a small LLM.

Reads the stacked blocks written by ladder.py, scores each chain's
space-joined form ("o no now snow") with distilgpt2.

Streams as it goes: keeps a running top-KEEP, rewrites ranked_output.txt
whenever that set changes, and prints the current chain plus the live
top-SHOW to the console.

Usage:
    python rank.py

Model is loaded lazily; import torch/transformers yourself in the env.
"""

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from ladder import OUTPUT_PATH, render_chain

MODEL_ID = "distilgpt2"
RANKED_PATH = "ranked_output.txt"

KEEP = 100        # how many top chains to always keep in the document
SHOW = 10         # how many to print to console
K_SIGMA = 3.0     # also keep any chain scoring > running_mean + K_SIGMA * running_std

# Scoring mode:
#   "lp"     total sequence log-prob (favors short chains)
#   "meanlp" mean per-token log-prob (length-neutral; favors common words)
#   "slor"   syntactic log-odds ratio: (logP(s) - unigram logP(s)) / len
#            cancels word-frequency bias; best fluency metric for GPT-style LMs
MODE = "slor"

_tok = None
_model = None
_unigram_lp = None  # log P_unigram over the whole vocab (model's prior on token 1)


def _load():
    global _tok, _model, _unigram_lp
    if _model is None:
        _tok = AutoTokenizer.from_pretrained(MODEL_ID)
        _model = AutoModelForCausalLM.from_pretrained(MODEL_ID)
        _model.eval()
        bos = _tok.bos_token_id or _tok.eos_token_id
        with torch.no_grad():
            logits = _model(torch.tensor([[bos]])).logits
        _unigram_lp = torch.log_softmax(logits[0, -1], dim=-1)


def logprob(text: str) -> float:
    """Score `text` under the model according to MODE."""
    _load()
    ids = _tok(text, return_tensors="pt").input_ids
    if ids.shape[1] < 2:
        return 0.0
    with torch.no_grad():
        logits = _model(ids).logits
    logprobs = torch.log_softmax(logits[:, :-1], dim=-1)
    targets = ids[0, 1:]
    token_lp = logprobs[0].gather(-1, targets.unsqueeze(-1)).squeeze(-1)
    total = float(token_lp.sum())
    n = token_lp.shape[0]

    if MODE == "lp":
        return total
    if MODE == "meanlp":
        return total / n
    if MODE == "slor":
        unigram = float(_unigram_lp[targets].sum())
        return (total - unigram) / n
    raise ValueError(f"unknown MODE: {MODE}")


def parse_chains(path: str) -> list[list[str]]:
    """Each blank-line-separated block is a chain; word = text before the tab."""
    chains, block = [], []
    with open(path) as f:
        for line in f:
            s = line.rstrip("\n")
            if s.startswith("==="):
                continue
            if not s.strip():
                if block:
                    chains.append(block)
                    block = []
                continue
            block.append(s.split("\t")[0].strip())
    if block:
        chains.append(block)
    return chains


def render_ranked(
    top: list[tuple[float, list[str]]],
    outliers: list[tuple[float, list[str]]],
    threshold: float,
) -> str:
    def block(score, chain):
        return f"--- {MODE} {score:.3f} ---\n{render_chain(chain, show_origin=False)}\n\n"

    out = f"=== top {len(top)} ===\n\n"
    out += "".join(block(s, c) for s, c in top)
    out += f"=== outliers (> {threshold:.3f}) ===\n\n"
    out += "".join(block(s, c) for s, c in sorted(outliers, key=lambda x: x[0], reverse=True))
    return out


def main() -> None:
    chains = parse_chains(OUTPUT_PATH)
    print(f"scoring {len(chains)} chains with {MODEL_ID}...", flush=True)

    top: list[tuple[float, list[str]]] = []      # sorted, most-probable first
    outliers: list[tuple[float, list[str]]] = []  # anything above the running threshold
    n = 0
    mean = 0.0
    m2 = 0.0  # Welford running sum of squared deviations

    for i, chain in enumerate(reversed(chains), 1):
        score = logprob(" ".join(chain))

        # update running mean/std (Welford) before testing the threshold
        n += 1
        delta = score - mean
        mean += delta / n
        m2 += delta * (score - mean)
        std = (m2 / n) ** 0.5 if n > 1 else 0.0
        threshold = mean + K_SIGMA * std

        in_top = len(top) < KEEP or score > top[-1][0]
        is_outlier = n > 1 and score > threshold
        if in_top:
            top.append((score, chain))
            top.sort(key=lambda x: x[0], reverse=True)
            del top[KEEP:]
        if is_outlier:
            outliers.append((score, chain))
        if in_top or is_outlier:
            with open(RANKED_PATH, "w") as out:
                out.write(render_ranked(top, outliers, threshold))

        print(f"[{i}/{len(chains)}] {MODE} {score:.3f}  {' '.join(chain)}", flush=True)
        print(f"  mean {mean:.2f} std {std:.2f} thr {threshold:.2f} | top:",
              "  ".join(f"{s:.1f} {' '.join(c)}" for s, c in top[:SHOW]), flush=True)


if __name__ == "__main__":
    main()
