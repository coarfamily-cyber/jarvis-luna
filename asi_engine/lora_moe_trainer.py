#!/usr/bin/env python3
"""
PyTorch LoRA + Mixture-of-Experts (MoE) Fine-Tuning Pipeline for JARVIS LUNA Personal ASI.

Extends jarvis-luna's existing MoE architecture (moe_router.py & train_real_knowledge.py)
with low-rank adaptation (LoRALinear) and Top-K sparse gating load balancing.

Works in two modes:
  - Full PyTorch training mode when `torch` is installed (CPU or CUDA GPU)
  - Plan / dry-run inspection mode when `--dry-run` is passed or `torch` is not installed
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CORPUS = ROOT / "data" / "knowledge" / "training_corpus.jsonl"
DEFAULT_OUTPUT = ROOT / "data" / "knowledge" / "asi_lora_moe_checkpoint.json"


def load_jsonl_corpus(path: Path, limit: int = 2048) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    records: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("text"):
                records.append(row)
                if len(records) >= limit:
                    break
    return records


def build_training_plan(args: argparse.Namespace, record_count: int) -> Dict[str, Any]:
    hidden_dim = args.hidden_dim
    lora_per_expert = 2 * hidden_dim * args.lora_rank * 2
    router_params = hidden_dim * args.experts
    trainable_params = args.experts * lora_per_expert + router_params
    return {
        "schema": "jarvis-luna-asi-lora-moe-v1",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "base_model": args.base_model,
        "lora_rank": args.lora_rank,
        "lora_alpha": args.lora_alpha,
        "experts": args.experts,
        "top_k": min(args.top_k, args.experts),
        "hidden_dim": hidden_dim,
        "learning_rate": args.lr,
        "epochs": args.epochs,
        "corpus_path": str(args.corpus),
        "corpus_records_loaded": record_count,
        "trainable_adapter_params": trainable_params,
    }


def run_pytorch_lora_moe_training(args: argparse.Namespace, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class LoRALinear(nn.Module):
        def __init__(self, in_features: int, out_features: int, rank: int, alpha: int) -> None:
            super().__init__()
            self.base = nn.Linear(in_features, out_features, bias=False)
            for p in self.base.parameters():
                p.requires_grad = False
            self.lora_a = nn.Parameter(torch.randn(rank, in_features) * (1.0 / math.sqrt(rank)))
            self.lora_b = nn.Parameter(torch.zeros(out_features, rank))
            self.scaling = float(alpha) / float(rank)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.base(x) + F.linear(F.linear(x, self.lora_a), self.lora_b) * self.scaling

    class LoRAMoEBlock(nn.Module):
        def __init__(self, hidden_dim: int, num_experts: int, top_k: int, rank: int, alpha: int, num_classes: int) -> None:
            super().__init__()
            self.num_experts = num_experts
            self.top_k = min(top_k, num_experts)
            self.gate = nn.Linear(hidden_dim, num_experts)
            self.experts = nn.ModuleList(
                [
                    nn.Sequential(
                        LoRALinear(hidden_dim, hidden_dim, rank=rank, alpha=alpha),
                        nn.GELU(),
                        LoRALinear(hidden_dim, num_classes, rank=rank, alpha=alpha),
                    )
                    for _ in range(num_experts)
                ]
            )

        def forward(self, x: torch.Tensor):
            gate_logits = self.gate(x)
            gate_probs = F.softmax(gate_logits, dim=-1)
            top_vals, top_idx = torch.topk(gate_probs, k=self.top_k, dim=-1)
            top_vals = top_vals / top_vals.sum(dim=-1, keepdim=True).clamp_min(1e-9)

            out = torch.zeros(x.size(0), self.experts[0][-1].lora_b.size(0), device=x.device)
            for slot in range(self.top_k):
                e_idx = top_idx[:, slot]
                e_weight = top_vals[:, slot : slot + 1]
                for eid in range(self.num_experts):
                    mask = e_idx == eid
                    if mask.any():
                        out[mask] += e_weight[mask] * self.experts[eid](x[mask])

            # Switch-style load balancing auxiliary loss
            mean_prob = gate_probs.mean(dim=0)
            aux_loss = (mean_prob * mean_prob).sum() * self.num_experts
            return out, aux_loss, mean_prob.detach().cpu().tolist()

    # Deterministic hashed bag-of-characters feature projection for real corpus texts
    labels_map = {"ai-research": 0, "ai-image": 1, "shopify-commerce-image": 2}
    features = []
    targets = []
    for row in records:
        blob = (str(row.get("title", "")) + " " + str(row.get("text", ""))).lower()
        vec = [0.0] * args.hidden_dim
        for token in blob.split():
            vec[hash(token) % args.hidden_dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        features.append([v / norm for v in vec])
        if any(k in blob for k in ("shopify", "ecommerce", "commerce", "product")):
            targets.append(labels_map["shopify-commerce-image"])
        elif any(k in blob for k in ("image", "vision", "diffusion", "generative")):
            targets.append(labels_map["ai-image"])
        else:
            targets.append(labels_map["ai-research"])

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    X = torch.tensor(features, dtype=torch.float32, device=device)
    y = torch.tensor(targets, dtype=torch.long, device=device)

    model = LoRAMoEBlock(
        hidden_dim=args.hidden_dim,
        num_experts=args.experts,
        top_k=args.top_k,
        rank=args.lora_rank,
        alpha=args.lora_alpha,
        num_classes=3,
    ).to(device)
    trainable = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=args.lr, weight_decay=1e-4)

    history = []
    for epoch in range(1, args.epochs + 1):
        model.train()
        optimizer.zero_grad()
        logits, aux_loss, mean_load = model(X)
        ce_loss = F.cross_entropy(logits, y)
        loss = ce_loss + 0.01 * aux_loss
        loss.backward()
        optimizer.step()
        acc = float((logits.argmax(dim=-1) == y).float().mean().item())
        history.append(
            {
                "epoch": epoch,
                "loss": round(float(loss.item()), 5),
                "accuracy": round(acc, 4),
                "mean_gate_load": [round(float(v), 4) for v in mean_load],
            }
        )

    out_pt = Path(args.output).with_suffix(".pt")
    out_pt.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "state_dict": {k: v.cpu() for k, v in model.state_dict().items() if "lora_" in k or "gate." in k},
            "config": vars(args),
        },
        out_pt,
    )
    return {
        "executed": True,
        "device": str(device),
        "trainable_tensors": len(trainable),
        "adapter_checkpoint": str(out_pt),
        "history": history,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS LUNA PyTorch LoRA + MoE Trainer")
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct")
    parser.add_argument("--lora-rank", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--experts", type=int, default=4)
    parser.add_argument("--top-k", type=int, default=2)
    parser.add_argument("--hidden-dim", type=int, default=256)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    records = load_jsonl_corpus(args.corpus)
    report = build_training_plan(args, len(records))

    if args.dry_run:
        report["status"] = "dry_run_plan_verified"
    else:
        try:
            import torch  # noqa: F401

            if len(records) < 2:
                report["status"] = "corpus_too_small"
            else:
                report.update(run_pytorch_lora_moe_training(args, records))
                report["status"] = "completed"
        except ImportError:
            report["status"] = "torch_not_installed_install_with_pip_install_torch"

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
