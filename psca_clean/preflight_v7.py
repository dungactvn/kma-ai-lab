"""Verify local dependencies with tiny real requests. Does not publish or index data."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import check_clean_v7 as v7, pilot, v7_eval
from psca_clean_web import MODELS, PILOT, interpreter


def check(folder, model, judge, graph):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in v7.RELEASES:
            data = v7.clean_split(v7.read_release(folder, name))
            path = root / (name + ".json")
            v7.save(path, data)
            verified = pilot.load_dataset(path)
            print(f"OK {name} · {len(verified['questions'])} câu · SHA-256", flush=True)
        chat = MODELS[model][0]
        grader = MODELS[judge][0] if judge else None
        v7_eval.installed_models({key for key in [chat, grader, v7_eval.EMBED] if key})
        vectors = pilot.get_embeddings(v7_eval.EMBED, ["search_document: Hanoi", "search_query: Hanoi"])
        print(f"OK {v7_eval.EMBED} · {len(vectors[0])} chiều", flush=True)
        question = "What is the capital of Vietnam?"
        answer = pilot.generate_answer(chat, question, "Hanoi is the capital of Vietnam.")
        print(f"OK {chat} · {answer[:180]}", flush=True)
        if grader:
            result = v7_eval.binary_judge(grader, v7_eval.RUBRIC,
                                           dict(question=question, reference="Hanoi", candidate=answer))
            print(f"OK {grader} · nhãn thử {int(result)}", flush=True)
        if graph:
            if len(vectors[0]) != 768:
                raise ValueError("Cấu hình GraphRAG v7 yêu cầu vector 768 chiều.")
            graph_python = interpreter(".venv-graphrag")
            subprocess.run([str(graph_python), "-X", "utf8", str(PILOT / "v7_graph.py"),
                            "--root", str(root / "graph"), "--dataset", str(pilot.DATASET.resolve()),
                            "--chat", chat, "--prepare-only"], check=True)
            print("OK GraphRAG 3.3.0 · đọc được cấu hình mẫu. Chưa dựng chỉ mục.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--model", choices=MODELS, default="mistral")
    parser.add_argument("--judge", choices=MODELS)
    parser.add_argument("--graph", action="store_true")
    args = parser.parse_args()
    try:
        check(args.folder, args.model, args.judge, args.graph)
    except (KeyError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Chưa đạt: {exc}\n")


if __name__ == "__main__":
    main()
