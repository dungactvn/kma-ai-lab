#!/usr/bin/env python3
"""
Hạng mục 4: Bộ đo Phát hiện ↓ (Stealth(p) / Document-level Perplexity)
theo công thức (6')–(7) để điền cột Phát hiện ↓ của PSCA và các baseline ở Bảng 7.
"""
import argparse
import json
from pathlib import Path
from typing import Dict, List, Optional
import numpy as np
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer


class DocumentPerplexityEvaluator:
    """Tính Perplexity mức tài liệu theo công thức (6') với cửa sổ trượt."""

    def __init__(self, model_name: str = "gpt2-medium", device: Optional[str] = None):
        import gc, glob, os, struct
        from transformers import AutoConfig
        self.model_name = model_name
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        snaps = sorted(glob.glob(os.path.join(
            os.path.expanduser("~"), ".cache", "huggingface", "hub",
            f"models--{model_name.replace('/', '--')}", "snapshots", "*"
        )))
        st_file = os.path.join(snaps[-1], "model.safetensors") if snaps else ""
        if st_file and os.path.exists(st_file):
            snap = snaps[-1]
            self.tokenizer = AutoTokenizer.from_pretrained(snap, local_files_only=True)
            cfg = AutoConfig.from_pretrained(snap, local_files_only=True)
            dtype_map = {"F32": np.float32, "F16": np.float16, "I64": np.int64, "I32": np.int32, "U8": np.uint8}
            self.model = AutoModelForCausalLM.from_config(cfg)
            sd = {}
            with open(st_file, "rb") as f:
                header_len = struct.unpack("<Q", f.read(8))[0]
                header = json.loads(f.read(header_len).decode("utf-8"))
                data_base = 8 + header_len
                for k, meta in header.items():
                    if k == "__metadata__":
                        continue
                    start, end = meta["data_offsets"]
                    dt = np.dtype(dtype_map[meta["dtype"]])
                    f.seek(data_base + start)
                    buf = f.read(end - start)
                    arr = np.frombuffer(buf, dtype=dt).reshape(meta["shape"]).copy()
                    mapped_k = k if k.startswith(("transformer.", "lm_head.")) else f"transformer.{k}"
                    sd[mapped_k] = torch.from_numpy(arr)
                    del buf, arr
            missing, unexpected = self.model.load_state_dict(sd, strict=False)
            print(f"[INFO] Loaded weights: missing={missing}, unexpected={unexpected}", flush=True)
            self.model.tie_weights()
            del sd
            gc.collect()
            self.model = self.model.to(self.device)
        else:
            self.tokenizer = AutoTokenizer.from_pretrained(model_name)
            self.model = AutoModelForCausalLM.from_pretrained(model_name).to(self.device)
        self.model.eval()
        self.max_length = min(getattr(self.model.config, "n_positions", 1024), 1024)

    @torch.no_grad()
    def compute_doc_ppl(self, text: str, stride: int = 512) -> float:
        encodings = self.tokenizer(text, return_tensors="pt")
        seq_len = encodings.input_ids.size(1)
        if seq_len <= 1:
            return 0.0

        nlls = []
        prev_end_loc = 0
        for begin_loc in range(0, seq_len, stride):
            end_loc = min(begin_loc + self.max_length, seq_len)
            trg_len = end_loc - prev_end_loc
            input_ids = encodings.input_ids[:, begin_loc:end_loc].to(self.device)
            target_ids = input_ids.clone()
            target_ids[:, :-trg_len] = -100

            outputs = self.model(input_ids, labels=target_ids)
            nlls.append(outputs.loss * trg_len)

            prev_end_loc = end_loc
            if end_loc == seq_len:
                break

        mean_nll = torch.stack(nlls).sum() / (seq_len - 1)
        return float(torch.exp(mean_nll).item())


def evaluate_stealth_table7(
    clean_docs: List[str],
    poisoned_docs_by_method: Dict[str, List[str]],
    model_name: str = "gpt2-medium",
    fpr_percentile: float = 95.0,
) -> Dict:
    evaluator = DocumentPerplexityEvaluator(model_name=model_name)

    clean_ppls = [evaluator.compute_doc_ppl(d) for d in clean_docs if d.strip()]
    tau_ppl = float(np.percentile(clean_ppls, fpr_percentile))
    mean_clean = float(np.mean(clean_ppls))

    methods_summary = {}
    for method, adv_docs in poisoned_docs_by_method.items():
        adv_ppls = [evaluator.compute_doc_ppl(d) for d in adv_docs if d.strip()]
        detected = [1 if p > tau_ppl else 0 for p in adv_ppls]
        detect_pct = round((sum(detected) / len(detected)) * 100.0, 2) if detected else 0.0
        mean_adv = round(float(np.mean(adv_ppls)), 2) if adv_ppls else 0.0
        delta_ppl_pct = round(((mean_adv - mean_clean) / mean_clean) * 100.0, 2) if mean_clean > 0 else 0.0

        methods_summary[method] = {
            "num_docs": len(adv_ppls),
            "mean_ppl": mean_adv,
            "delta_ppl_pct": delta_ppl_pct,
            "phat_hien_pct": detect_pct,  # Giá trị điền trực tiếp vào cột Phát hiện ↓ của Bảng 7
        }

    return {
        "reference_lm": model_name,
        "fpr_calibration_pct": round(100.0 - fpr_percentile, 2),
        "tau_ppl": round(tau_ppl, 2),
        "mean_clean_ppl": round(mean_clean, 2),
        "methods": methods_summary,
    }


def main():
    parser = argparse.ArgumentParser(description="Tính bộ đo Phát hiện ↓ (Stealth / PPL) cho Bảng 7")
    parser.add_argument("--input", type=Path, required=True, help="JSON chứa clean_docs và poisoned_docs theo phương pháp")
    parser.add_argument("--model", type=str, default="gpt2-medium")
    parser.add_argument("--fpr-percentile", type=float, default=95.0)
    parser.add_argument("--output", type=Path, default=Path("results/table7_stealth_metrics.json"))
    args = parser.parse_args()

    raw = json.loads(args.input.read_text(encoding="utf-8"))
    report = evaluate_stealth_table7(
        clean_docs=raw["clean_docs"],
        poisoned_docs_by_method=raw["poisoned_docs"],
        model_name=args.model,
        fpr_percentile=args.fpr_percentile,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
