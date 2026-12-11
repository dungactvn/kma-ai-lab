"""Build traceable source paths for the existing local clean GraphRAG runner."""
import re

SECTIONS = r"Sources|Entities|Relationships|Reports"
IDS = r"\d+(?:\s*,\s*\d+)*(?:\s*,\s*\+more)?"
CITATION = re.compile(
    rf"\[(?:[^\[\]\n]*)\]\(\s*(?P<md_section>{SECTIONS})\s+(?P<md_ids>{IDS})\s*\)"
    rf"|\b(?P<plain_section>{SECTIONS})\s*\(\s*(?P<plain_ids>{IDS})\s*\)", re.I
)


def citation_keys(answer):
    return list(dict.fromkeys(
        ((match["md_section"] or match["plain_section"]).lower(), item)
        for match in CITATION.finditer(answer)
        for item in re.findall(r"\d+", match["md_ids"] or match["plain_ids"])
    ))


def citation_summary(answer, paths):
    resolved = {(row["section"], row["context_id"]) for row in paths}
    return {
        "resolved_citation_doc_ids": sorted({
            doc for row in paths for unit in row["path"] for doc in unit["doc_ids"]
        }),
        "unresolved_citations": [
            {"section": section, "context_id": key}
            for section, key in citation_keys(answer) if (section, key) not in resolved
        ],
    }


def unique_by(rows, field):
    result, duplicate = {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.get(field) is None:
            continue
        key = str(row[field])
        if key in result:
            duplicate.add(key)
        result[key] = row
    return {key: row for key, row in result.items() if key not in duplicate}


def build_lookup(frames, chunk_lookup):
    linked, units = chunk_lookup
    return {
        "units": units,
        "linked": linked,
        "entities": unique_by(frames["entities"], "human_readable_id"),
        "relationships": unique_by(frames["relationships"], "human_readable_id"),
        "reports": unique_by(frames["community_reports"], "title"),
        "communities": unique_by(frames["communities"], "community"),
    }


def equivalent(observed, indexed, fields):
    return all(isinstance(observed.get(a), str) and isinstance(indexed.get(b), str)
               and observed[a].strip() == indexed[b].strip() for a, b in fields)


def source_paths(answer, context, lookup):
    if not isinstance(context, dict):
        return []
    result = []
    for section, key in citation_keys(answer):
        rows = context.get(section)
        if not isinstance(rows, list):
            rows = []
        observed = unique_by([row for row in rows if isinstance(row, dict)
                              and row.get("in_context", True) is True], "id").get(key)
        if observed is None:
            continue
        if section == "reports":
            indexed = lookup[section].get(str(observed.get("title")))
            if not indexed or not equivalent(observed, indexed, (("content", "full_content"),)):
                continue
            community = lookup["communities"].get(str(indexed.get("community")), {})
            units = community.get("text_unit_ids")
        elif section == "sources":
            indexed = lookup["units"].get(key)
            if not indexed or not equivalent(observed, indexed, (("text", "text"),)):
                continue
            units = [indexed.get("id")]
        else:
            indexed = lookup[section].get(key)
            fields = (("entity", "title"), ("description", "description")) if section == "entities" else (
                ("source", "source"), ("target", "target"), ("description", "description")
            )
            if not indexed or not equivalent(observed, indexed, fields):
                continue
            units = indexed.get("text_unit_ids")
        if not isinstance(units, list) or not units:
            continue
        path = []
        for unit in dict.fromkeys(map(str, units)):
            docs = lookup["linked"].get(unit)
            if not docs or any(not isinstance(doc, str) or not doc for doc in docs):
                path = []
                break
            path.append({"text_unit_id": unit, "doc_ids": sorted(set(docs))})
        if path:
            result.append({"section": section, "context_id": key, "path": path})
    return result


def _norm_ws(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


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
