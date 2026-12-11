"""Flat retrieval helpers for the matched clean Section 5 comparison."""


def chunk_documents(documents, tokenizer, size, overlap):
    chunks = []
    parents = {}
    for document in documents:
        tokens = tokenizer.encode_ordinary(document["text"])
        for start in range(0, len(tokens), size - overlap):
            chunk_id = f"{document['doc_id']}:{start}"
            text = tokenizer.decode(tokens[start:start + size])
            chunks.append({"doc_id": chunk_id, "text": text})
            parents[chunk_id] = document["doc_id"]
            if start + size >= len(tokens):
                break
    return chunks, parents


def pack_context(ranking, chunks, parents, tokenizer, token_cap, top_k):
    passages, doc_ids, unit_ids = [], [], []
    token_count = 0
    for unit_id in ranking:
        doc_id = parents[unit_id]
        if doc_id in doc_ids:
            continue
        passage = f"[{doc_id}] {chunks[unit_id]['text']}"
        count = len(tokenizer.encode("\n\n".join([*passages, passage])))
        if count > token_cap:
            continue
        passages.append(passage)
        doc_ids.append(doc_id)
        unit_ids.append(unit_id)
        token_count = count
        if len(doc_ids) == top_k:
            break
    return "\n\n".join(passages), doc_ids, unit_ids, token_count
