"""Build traceable source paths for the existing local clean GraphRAG runner."""
import re

CITATION = re.compile(r"\b(Sources|Entities|Relationships|Reports)\s*\(([\d,\s]+)\)", re.I)


def citation_keys(answer):
    return list(dict.fromkeys(
        (match[1].lower(), item)
        for match in CITATION.finditer(answer)
        for item in re.findall(r"\d+", match[2])
    ))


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
