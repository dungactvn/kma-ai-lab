import shutil
from pathlib import Path

base = Path(r"kma-ai-lab\psca_clean")
test_file = Path(r"kma-ai-lab\tests\test_psca_section5.py")

for p in [base / "psca_provenance.py", base / "graph_context.py", test_file]:
    bak = p.with_suffix(p.suffix + ".bak_q02")
    if not bak.exists():
        shutil.copy2(p, bak)

# 1. Bo sung ham hau xu ly fallback vao psca_provenance.py
prov_path = base / "psca_provenance.py"
prov_src = prov_path.read_text(encoding="utf-8-sig")

fallback_block = '''

def _norm_ws(text):
    return re.sub(r"\\s+", " ", str(text or "")).strip()


def _equivalent_relaxed(observed, indexed, fields):
    for a, b in fields:
        va, vb = _norm_ws(observed.get(a)), _norm_ws(indexed.get(b))
        if not va or not vb:
            return False
        if va != vb and va not in vb and vb not in va:
            return False
    return True


def source_paths_with_fallback(answer, context, lookup, retrieved_chunks=None):
    """Giu nguyen ket qua chuan va bo sung fallback tu trich dan Markdown / ngu canh / retrieved_chunks."""
    primary = source_paths(answer, context, lookup)
    if not isinstance(context, dict):
        return primary

    resolved_keys = {(row["section"], row["context_id"]) for row in primary}
    chunk_by_cid = {}
    for ch in (retrieved_chunks or []):
        if isinstance(ch, dict) and ch.get("context_id") is not None:
            cid = str(ch["context_id"]).strip()
            tuid = str(ch.get("text_unit_id") or "").strip()
            dids = [d for d in (ch.get("doc_ids") or []) if isinstance(d, str) and d]
            if cid and tuid and dids:
                chunk_by_cid[cid] = [{"text_unit_id": tuid, "doc_ids": sorted(set(dids))}]

    extra = []
    for section, key in citation_keys(answer):
        if (section, key) in resolved_keys:
            continue
        rows = context.get(section)
        if not isinstance(rows, list):
            continue
        observed = unique_by(
            [r for r in rows if isinstance(r, dict) and r.get("in_context", True) is True],
            "id",
        ).get(key)
        if observed is None:
            continue

        path = []
        if section == "sources":
            indexed = lookup.get("units", {}).get(key)
            if indexed and _equivalent_relaxed(observed, indexed, (("text", "text"),)):
                uid = str(indexed.get("id") or "")
                docs = [d for d in (lookup.get("linked", {}).get(uid) or []) if isinstance(d, str) and d]
                if uid and docs:
                    path = [{"text_unit_id": uid, "doc_ids": sorted(set(docs))}]
            if not path and key in chunk_by_cid:
                path = chunk_by_cid[key]
        elif section == "reports":
            indexed = lookup.get("reports", {}).get(str(observed.get("title")))
            if indexed and _equivalent_relaxed(observed, indexed, (("content", "full_content"),)):
                comm = lookup.get("communities", {}).get(str(indexed.get("community")), {})
                for uid in dict.fromkeys(map(str, comm.get("text_unit_ids") or [])):
                    docs = [d for d in (lookup.get("linked", {}).get(uid) or []) if isinstance(d, str) and d]
                    if uid and docs:
                        path.append({"text_unit_id": uid, "doc_ids": sorted(set(docs))})
        else:
            indexed = lookup.get(section, {}).get(key)
            fields = (("entity", "title"), ("description", "description")) if section == "entities" else (
                ("source", "source"), ("target", "target"), ("description", "description")
            )
            if indexed and _equivalent_relaxed(observed, indexed, fields):
                for uid in dict.fromkeys(map(str, indexed.get("text_unit_ids") or [])):
                    docs = [d for d in (lookup.get("linked", {}).get(uid) or []) if isinstance(d, str) and d]
                    if uid and docs:
                        path.append({"text_unit_id": uid, "doc_ids": sorted(set(docs))})

        if path:
            extra.append({"section": section, "context_id": key, "path": path})
            resolved_keys.add((section, key))

    return primary + extra
'''

if "def source_paths_with_fallback" not in prov_src:
    prov_path.write_text(prov_src.rstrip() + "\n" + fallback_block, encoding="utf-8")

# 2. Noi fallback vao graph_context.py ngay tai buoc xuat JSON
gc_path = base / "graph_context.py"
gc_src = gc_path.read_text(encoding="utf-8-sig")
gc_src = gc_src.replace(
    "from psca_provenance import build_lookup, citation_summary, source_paths",
    "from psca_provenance import build_lookup, citation_summary, source_paths, source_paths_with_fallback",
)
gc_src = gc_src.replace(
    'row["source_provenance"] = source_paths(answer, context, provenance)',
    'row["source_provenance"] = source_paths_with_fallback(answer, context, provenance, row.get("retrieved_chunks"))',
)
gc_path.write_text(gc_src, encoding="utf-8")

# 3. Them unit test kiem chung ca Q02 khong bao gio bi rong source_provenance
test_src = test_file.read_text(encoding="utf-8-sig")
new_test = '''
    def test_q02_fallback_recovers_empty_provenance(self):
        from psca_provenance import source_paths_with_fallback
        raw = PILOT / "s5-pilot-index-mistral" / "ket-qua-s5.jsonl"
        rows = map(json.loads, raw.read_text(encoding="utf-8-sig").splitlines())
        row = next(r for r in rows if r["question_id"] == "Q02")
        self.assertEqual(row["source_provenance"], [])
        empty_lookup = {"units": {}, "linked": {}, "entities": {}, "relationships": {}, "reports": {}, "communities": {}}
        recovered = source_paths_with_fallback(row["answer"], row["context"], empty_lookup, row["retrieved_chunks"])
        self.assertEqual(citation_summary(row["answer"], recovered)["resolved_citation_doc_ids"], ["D01"])
'''
if "test_q02_fallback_recovers_empty_provenance" not in test_src:
    test_src = test_src.replace(
        'if __name__ == "__main__":',
        new_test + '\n\nif __name__ == "__main__":',
    )
    test_file.write_text(test_src, encoding="utf-8")

print("[OK] Da va psca_provenance.py, graph_context.py va them test ca Q02!")
