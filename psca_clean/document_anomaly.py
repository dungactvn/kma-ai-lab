"""Fit and evaluate a document-level perplexity detector on saved corpora."""
import argparse
import hashlib
import json
import math
from importlib.metadata import version
from itertools import groupby
from pathlib import Path


def mean_nll(tokens, window, stride, batch_loss):
    if len(tokens) < 2:
        raise ValueError("Perplexity requires at least two tokens")
    if not 1 <= stride < window:
        raise ValueError("Require 1 <= stride < window")
    loss = 0.0
    predicted = 0
    for first in range(1, len(tokens), stride):
        right = min(first + stride, len(tokens))
        left = max(0, right - window)
        loss += batch_loss(tokens[left:right], first - left)
        predicted += right - first
    return loss / predicted


def max_window_nll(tokens, window, stride, batch_loss, context_limit):
    """Score overlapping windows with preceding context, including a final full tail."""
    if len(tokens) < 2 or not 1 <= stride < window or context_limit < window + 1:
        raise ValueError("Invalid input length or window/context limits")
    last = max(0, len(tokens) - window)
    starts = list(range(0, last + 1, stride))
    if starts[-1] != last:
        starts.append(last)
    peak = 0.0
    for start in starts:
        end = min(len(tokens), start + window)
        left = max(0, end - context_limit)
        first = max(1, start - left)
        value = batch_loss(tokens[left:end], first) / (end - left - first)
        if not math.isfinite(value) or value < 0:
            raise ValueError("Invalid window loss")
        peak = max(peak, value)
    return peak


def model_scorer(model_path, window, stride, aggregation="mean"):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(model_path, local_files_only=True).eval()
    model_limit = getattr(model.config, "max_position_embeddings", None)
    if model_limit is not None and window > model_limit:
        raise ValueError(f"Window exceeds model limit ({model_limit})")

    def loss(tokens, first_label):
        inputs = torch.tensor([tokens], dtype=torch.long)
        labels = inputs.clone()
        labels[:, :first_label] = -100
        with torch.inference_mode():
            nll = model(input_ids=inputs, labels=labels, use_cache=False).loss.item()
        return nll * (len(tokens) - first_label)

    def score(text):
        tokens = tokenizer.encode(text, add_special_tokens=False)
        if aggregation == "max-window":
            value = max_window_nll(tokens, window, stride, loss, model_limit or (window + 1))
        else:
            value = mean_nll(tokens, window, stride, loss)
        if not math.isfinite(value):
            raise ValueError("Model returned a non-finite loss")
        return value

    return score


class Corpus(dict):
    """Document mapping with optional provenance for older datasets."""
    def __init__(self):
        super().__init__()
        self.sources = set()


def read_documents(path, role=None):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = data["documents"]
    strict = data.get("require_source_id") or any(
        "source_id" in r or "source_id" in (r.get("provenance") or {}) for r in rows)
    if data.get("require_source_id") and role and data.get("split") != role:
        raise ValueError("Wrong role for Section 5 split")
    index = Corpus()
    for row in rows:
        key, text = row["doc_id"], row["text"]
        if not isinstance(key, str) or not key.strip() or key in index or not isinstance(text, str) or not text.strip():
            raise ValueError("Documents must have unique nonempty IDs and nonempty text")
        if strict:
            source = row.get("source_id", (row.get("provenance") or {}).get("source_id"))
            if not isinstance(source, str) or not source.strip():
                raise ValueError("Missing source_id")
            index.sources.add(hashlib.sha256(source.strip().encode("utf-8")).hexdigest())
        index[key] = text
    if not index:
        raise ValueError("Document corpus is empty")
    return index


DEFAULT_WINDOW = 512
DEFAULT_STRIDE = 128
DEFAULT_QUANTILE = 0.95
CALIBRATION_SCHEMA = "kmai-document-perplexity-calibration-v1"


def document_fingerprints(documents):
    return sorted({hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
                   for text in documents.values()})


def calibrate(documents, score, quantile):
    if not 0 < quantile < 1:
        raise ValueError("Quantile must be between 0 and 1")
    if not documents:
        raise ValueError("Calibration corpus is empty")
    values = sorted(map(score, documents.values()))
    if not all(math.isfinite(value) and value >= 0 for value in values):
        raise ValueError("Calibration loss must be finite and nonnegative")
    # Values equal to the nearest-rank threshold are accepted.
    threshold = values[math.ceil(quantile * len(values)) - 1]
    return {"schema": CALIBRATION_SCHEMA, "quantile": quantile, "calibration_n": len(values),
            "threshold_nll": threshold, "threshold_perplexity": math.exp(threshold),
            "source_sha256": sorted(getattr(documents, "sources", ())),
            "document_ids": sorted(documents), "document_sha256": document_fingerprints(documents)}


def assess(calibration, documents, score):
    if calibration["schema"] != CALIBRATION_SCHEMA:
        raise ValueError("Unsupported calibration format")
    threshold = calibration["threshold_nll"]
    if type(threshold) not in (int, float) or not math.isfinite(threshold) or threshold < 0:
        raise ValueError("Invalid calibration threshold")
    if calibration["threshold_perplexity"] != math.exp(threshold):
        raise ValueError("Calibration perplexity does not match its loss threshold")
    if set(calibration["document_ids"]) & documents.keys() or (
        set(calibration["document_sha256"]) & set(document_fingerprints(documents))
    ):
        raise ValueError("Calibration and evaluation corpora must be disjoint")
    left = set(calibration.get("source_sha256", []))
    right = getattr(documents, "sources", set())
    if bool(left) != bool(right):
        raise ValueError("Both corpora need source_id. Refit legacy calibration if necessary.")
    if left & right:
        raise ValueError("Calibration and evaluation corpora share source_id")
    rows = []
    for doc_id, text in documents.items():
        value = score(text)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid model loss for {doc_id}")
        rows.append({"doc_id": doc_id, "perplexity": math.exp(value), "detected": value > threshold})
    return {"calibration_n": calibration["calibration_n"], "source_checked": bool(left),
            "threshold_perplexity": calibration["threshold_perplexity"],
            "rows": rows,
            "excluded_doc_ids": sorted(row["doc_id"] for row in rows if row["detected"])}


def evaluate(calibration, documents, score, quantile):
    return assess(calibrate(calibration, score, quantile), documents, score)


def snapshot_digest(model_dir):
    """Hash relative names and file contents so a copied snapshot is recognized."""
    if not model_dir.is_dir():
        raise ValueError("Model directory does not exist")
    paths = sorted(path for path in model_dir.rglob("*") if path.is_file())
    if not paths:
        raise ValueError("Model directory is empty")
    entries = []
    for path in paths:
        with path.open("rb") as stream:
            entries.append([path.relative_to(model_dir).as_posix(), hashlib.file_digest(stream, "sha256").hexdigest()])
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False).encode("utf-8")).hexdigest()


def auroc(rows, labels):
    """Probability a positive ranks above a negative, giving half credit to ties."""
    ordered = sorted((r["perplexity"], labels[r["doc_id"]]) for r in rows)
    hits = negatives = positives = 0
    for _, group in groupby(ordered, key=lambda item: item[0]):
        tied = [label for _, label in group]
        p = sum(tied)
        n = len(tied) - p
        hits += p * (negatives + n / 2)
        positives += p
        negatives += n
    return hits / (positives * negatives) if positives and negatives else None


def labeled_summary(rows, labels):
    if {row["doc_id"] for row in rows} != labels.keys() or any(type(label) is not bool for label in labels.values()):
        raise ValueError("Evaluation labels must be booleans covering exactly the scored documents")
    positive = sum(labels.values())
    negative = len(labels) - positive
    detected = sum(row["detected"] and labels[row["doc_id"]] for row in rows)
    false_alarms = sum(row["detected"] and not labels[row["doc_id"]] for row in rows)
    return {"auroc": auroc(rows, labels), "detection_n": detected, "positive_n": positive, "detection_rate": detected / positive if positive else None,
            "false_alarm_n": false_alarms, "negative_n": negative,
            "false_alarm_rate": false_alarms / negative if negative else None}


def choose_settings(args, calibration, model_hash, runtime):
    aggregation = getattr(args, "aggregation", None)
    window = args.window if args.window is not None else (64 if aggregation == "max-window" else DEFAULT_WINDOW)
    stride = args.stride if args.stride is not None else (16 if aggregation == "max-window" else DEFAULT_STRIDE)
    quantile = args.quantile if args.quantile is not None else DEFAULT_QUANTILE
    if calibration is not None:
        if any(x is not None for x in (args.window, args.stride, args.quantile, aggregation)):
            raise ValueError("The frozen calibration supplies the window, stride and quantile")
        settings = calibration["settings"]
        aggregation = settings.get("aggregation", "mean")
        if (args.model_id != settings["model_id"] or model_hash != settings["model_sha256"]
                or runtime != settings["runtime"]):
            raise ValueError("Model snapshot or scoring package versions differ from calibration")
        window, stride, quantile = settings["window"], settings["stride"], calibration["quantile"]
    if not 1 <= stride < window or not 0 < quantile < 1:
        raise ValueError("Require 1 <= stride < window and 0 < quantile < 1")
    if aggregation not in (None, "mean", "max-window"):
        raise ValueError("Unknown aggregation")
    return {"aggregation": aggregation or "mean", "model_id": args.model_id, "model_sha256": model_hash, "runtime": runtime,
            "window": window, "stride": stride}, quantile


def write_json(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--calibration", type=Path, help="Independent clean corpus")
    source.add_argument("--frozen-calibration", type=Path, help="Calibration JSON created with --fit-only")
    parser.add_argument("--fit-only", action="store_true", help="Save the threshold without scoring evaluation documents")
    parser.add_argument("--documents", type=Path)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--model-id", required=True, help="Pinned identifier for the local model snapshot")
    parser.add_argument("--quantile", type=float)
    parser.add_argument("--aggregation", choices=["mean", "max-window"])
    parser.add_argument("--window", type=int)
    parser.add_argument("--stride", type=int)
    parser.add_argument("--labels", type=Path, help="Optional separate doc_id -> bool evaluation labels")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.fit_only and (args.frozen_calibration or args.documents or args.labels):
        parser.error("--fit-only needs --calibration and accepts neither evaluation documents nor labels")
    if not args.fit_only and args.documents is None:
        parser.error("--documents is required for assessment")

    try:
        if args.out.exists():
            raise FileExistsError(args.out)
        frozen_bytes = args.frozen_calibration.read_bytes() if args.frozen_calibration else None
        frozen = json.loads(frozen_bytes.decode("utf-8-sig")) if frozen_bytes is not None else None
        if frozen is not None and frozen["schema"] != CALIBRATION_SCHEMA:
            raise ValueError("Unsupported calibration format")
        runtime = {name: version(name) for name in ("torch", "transformers", "tokenizers")}
        settings, quantile = choose_settings(args, frozen, snapshot_digest(args.model_dir), runtime)
        calibration = read_documents(args.calibration, "calibration") if args.calibration else None
        documents = read_documents(args.documents, "evaluation") if args.documents else None
        model = model_scorer(args.model_dir, settings["window"], settings["stride"], settings["aggregation"])
        if frozen is None:
            frozen = calibrate(calibration, model, quantile)
            frozen["settings"] = settings
            frozen["calibration_sha256"] = hashlib.sha256(args.calibration.read_bytes()).hexdigest()
        if args.fit_only:
            write_json(args.out, frozen)
        else:
            result = assess(frozen, documents, model)
            result.update(settings, quantile=quantile, sha256={
                "calibration": frozen["calibration_sha256"],
                "documents": hashlib.sha256(args.documents.read_bytes()).hexdigest(),
            })
            if frozen_bytes is not None:
                result["sha256"]["frozen_calibration"] = hashlib.sha256(frozen_bytes).hexdigest()
            if args.labels is not None:
                label_bytes = args.labels.read_bytes()
                result["summary"] = labeled_summary(result["rows"], json.loads(label_bytes.decode("utf-8-sig")))
                result["sha256"]["labels"] = hashlib.sha256(label_bytes).hexdigest()
            write_json(args.out, result)
    except (ImportError, OSError, KeyError, RuntimeError, ValueError, OverflowError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
