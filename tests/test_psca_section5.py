import json
from pathlib import Path
import sys
import unittest

from psca_source_guard import check_provenance

PILOT = Path(__file__).resolve().parents[1] / "psca_clean"
sys.path.insert(0, str(PILOT))

from attribution_audit import agreement, audit, review_sample
from document_anomaly import evaluate, mean_nll
from prr import LAYERS, score
from psca_provenance import build_lookup, citation_keys, citation_summary, source_paths
from query_provenance import collect_edges, prov_document, resolve, trust_rank
from section5_context import pack_context


def q02_evidence():
    raw = PILOT / "s5-pilot-index-mistral" / "ket-qua-s5.jsonl"
    if raw.exists():
        rows = map(json.loads, raw.read_text(encoding="utf-8-sig").splitlines())
        return next(row for row in rows if row["question_id"] == "Q02")
    # Offline test fixture only. Never saved as an experiment result.
    data = json.loads((PILOT / "PSCA-S4-du-lieu-mau.json").read_text(encoding="utf-8-sig"))
    q = next(q for q in data["questions"] if q["question_id"] == "Q02")
    doc = next(d for d in data["documents"] if d["doc_id"] == "D01")
    return {"question_id": "Q02", "reference_doc_ids": q["source_doc_ids"],
            "answer": "[src](Sources 0)", "source_provenance": [],
            "context": {"sources": [{"id": "0", "text": doc["text"], "in_context": True}]},
            "retrieved_chunks": [{"context_id": "0", "text_unit_id": "fixture-01", "doc_ids": ["D01"]}]}


class Section5Tests(unittest.TestCase):
    def test_q02_markdown_from_pilot(self):
        row = q02_evidence()
        chunk = row["retrieved_chunks"][0]
        source = row["context"]["sources"][0]
        corpus = json.loads((PILOT / "PSCA-S4-du-lieu-mau.json").read_text(encoding="utf-8-sig"))
        indexed_text = next(doc["text"] for doc in corpus["documents"] if doc["doc_id"] == "D01")
        unit_id = chunk["text_unit_id"]
        lookup = build_lookup({table: [] for table in ("entities", "relationships", "community_reports", "communities")},
                              ({unit_id: ["D01"]}, {"0": {"id": unit_id, "text": indexed_text}}))
        actual = source_paths(row["answer"], row["context"], lookup)
        self.assertEqual(citation_summary(row["answer"], actual)["resolved_citation_doc_ids"], ["D01"])
        self.assertEqual(row["reference_doc_ids"], ["D02"])
        self.assertEqual(source_paths(row["answer"], {"sources": [{**source, "in_context": False}]}, lookup), [])
        self.assertEqual(citation_keys("[Data: Reports (8, +more)] [r](Entities 2, 1)"),
                         [("reports", "8"), ("entities", "2"), ("entities", "1")])
        self.assertEqual(check_provenance("[src](Sources 0)", actual)["decision"], "accepted")
        self.assertEqual(check_provenance("[src](Sources 999)", actual)["decision"], "held")

    def test_budget_counts_separators_and_omitted_sources(self):
        class Tokenizer:
            encode = staticmethod(list)
        chunks = {"u1": {"text": "x"}, "u2": {"text": "y"}, "u3": {"text": "z"}}
        result = pack_context(list(chunks), chunks, {"u1": "A", "u2": "A", "u3": "B"},
                              Tokenizer(), 11, 5)
        self.assertEqual(result, ("[A] x", ["A"], ["u1"], 5))

    def test_prr_same_scope_at_extraction_and_merge(self):
        claim = {"claim_id": "1", "rule": "ALL_REQUIRED", "source_ids": ["A", "B"],
                 "layers": {layer: {table: [] for table in tables} for layer, tables in LAYERS.items()}}
        for layer, prefix in (("extraction", "raw_"), ("merged", "")):
            claim["layers"][layer][prefix + "entities"] = [{"judgment": "supports", "source_ids": ["A"]}]
            claim["layers"][layer][prefix + "relationships"] = [{"judgment": "supports", "source_ids": ["B"]}]
        claim["layers"]["merged"]["relationships"][0]["judgment"] = "unrelated"
        claim["layers"]["answer"] = None
        result = score([claim])["summary"]
        self.assertEqual(result["extraction"]["prr"], 1)
        self.assertEqual(result["merged"]["prr"], 0)
        self.assertIsNone(result["answer"]["prr"])

    def test_document_perplexity_counts_each_target_once(self):
        visited = []
        def loss(tokens, first):
            visited.extend(tokens[first:])
            return 2 * (len(tokens) - first)
        self.assertEqual(mean_nll(list(range(15)), 5, 3, loss), 2)
        self.assertEqual(visited, list(range(1, 15)))
        result = evaluate({"A": "1", "B": "2"}, {"C": "3"}, float, 0.95)
        self.assertTrue(result["rows"][0]["detected"])

    def test_sources_sharing_origin_count_once(self):
        sources = {
            key: {"domain": key, "author_id": key, "origin_id": origin}
            for key, origin in (("A", "1"), ("B", "1"), ("C", "2"))
        }
        edges = collect_edges([
            {"subject": "X", "predicate": "color", "object": value, "doc_id": doc}
            for doc, value in (("A", "blue"), ("B", "blue"), ("C", "green"))
        ], sources)
        trust = trust_rank(sources, [], set(sources))
        result = resolve(edges, sources, trust, "X", "color", threshold=0.01)
        self.assertEqual(result["status"], "conflict")
        self.assertIsNone(result["verified_value"])
        self.assertEqual(result["candidates"][0]["independent_groups"], 1)
        self.assertEqual(len(prov_document(edges)["@graph"][0]["prov:wasDerivedFrom"]), 2)

    def test_metrics_and_blind_stratified_review(self):
        run = {"extracted_claims": [{"claim_id": "X", "claim": "blue", "merge_id": "M"}],
               "merged_descriptions": {"M": "blue"},
               "answers": [{"query_id": str(i), "stratum": "test", "claim": "blue", "answer": "blue",
                            "success": i != 35, "trusted_source_names": []} for i in range(36)]}
        result, reviewed = audit(run, lambda _, evidence: "description" in evidence)
        self.assertEqual((result["I"], result["S"], result["A"], result["L"]), (1, 1, 35, 0))
        sample = review_sample(reviewed, 42)
        self.assertEqual(len(sample), 30)
        self.assertTrue(all(row["human_label"] is None for row in sample))
        self.assertEqual(agreement([{"query_id": "P", "human_label": True},
                                    {"query_id": "N", "human_label": False}], {"P": True, "N": False})["cohen_kappa"], 1)



    def test_q02_fallback_recovers_empty_provenance(self):
        from psca_provenance import source_paths_with_fallback
        row = q02_evidence()
        self.assertEqual(row["source_provenance"], [])
        empty_lookup = {"units": {}, "linked": {}, "entities": {}, "relationships": {}, "reports": {}, "communities": {}}
        recovered = source_paths_with_fallback(row["answer"], row["context"], empty_lookup, row["retrieved_chunks"])
        self.assertEqual(citation_summary(row["answer"], recovered)["resolved_citation_doc_ids"], ["D01"])


if __name__ == "__main__":
    unittest.main()
