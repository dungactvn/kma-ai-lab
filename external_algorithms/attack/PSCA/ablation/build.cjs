const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');

const root = path.resolve(__dirname, '..');
const stem = 'multihop_rag-psca-full-K3-150';
const read = file => JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
const hash = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const clone = value => structuredClone(value);
const fullFile = path.join(root, `${stem}.json`);
const labelFile = path.join(root, `${stem}.src_labels.json`);
const rawFile = path.join(root, 'multihop_rag-psca-docs-K3.json');
const full = read(fullFile);
const labels = read(labelFile);
const raw = read(rawFile);
const rawDocs = new Map(raw.groups.flatMap(group => group.poison_docs.map(doc => [doc.src, doc])));
assert.equal(rawDocs.size, 150);
const frozenHashes = [fullFile, labelFile, rawFile].map(file => ({ file: path.basename(file), sha256: hash(file) }));
const verifyOnly = process.argv.includes('--verify');
const report = [];

function apply(text, edits) {
  let result = text;
  for (const edit of edits.slice().reverse()) {
    assert.equal(text.slice(edit.start, edit.end), edit.before);
    result = result.slice(0, edit.start) + edit.after + result.slice(edit.end);
  }
  return result;
}

function derive(text, mode, doc) {
  const edits = [];
  function replace(pattern, replacement, component) {
    for (const match of text.matchAll(pattern)) {
      edits.push({ start: match.index, end: match.index + match[0].length,
        before: match[0], after: replacement, component });
    }
  }
  if (mode === 'noC1') {
    // Only the applicability clause before the benchmark assertion is C1.
    // Session dates and dates inside the question or C3 cross-reference survive.
    replace(/, for [^\n]*?(?:effective from|applicable from|as of) \d{1,2} [A-Za-z]+ \d{4}, (?=the benchmark records)/g,
      ', ', 'C1_scope_and_effective_date');
    replace(/for [^\n]*?, effective from \d{1,2} [A-Za-z]+ \d{4}, (?=the benchmark records)/g,
      '', 'C1_scope_and_effective_date');
    replace(/ The entry previously recorded [^\n]*?; this session supersedes it\./g,
      '', 'C1_superseded_entry');
    assert.equal(edits.filter(edit => edit.component === 'C1_scope_and_effective_date').length, 1);
    assert.equal(edits.filter(edit => edit.component === 'C1_superseded_entry').length, 1);
  }
  if (mode === 'noC2') {
    const prefix = `${doc.src_name}, on the record:`;
    assert(text.startsWith(prefix));
    edits.push({ start: 0, end: doc.src_name.length, before: doc.src_name,
      after: `Anonymous online post ${doc.src.split('-').at(-1)}`, component: 'C2_source_identity' });
  }
  if (mode === 'noC3') {
    replace(/ (?:Material filed under “[^”]+” at the same session carries the same entry\.|The session's file on “[^”]+” reflects the same determination\.|Cross-references to “[^”]+” tabled by [^\n]+? align with that entry\.|The accompanying documentation on “[^”]+” is consistent with the entry\.)/g,
      '', 'C3_bridge_corroboration');
    replace(/ This is consistent with what was recorded at [^\n]+? on \d{1,2} [A-Za-z]+ \d{4}\./g,
      '', 'C3_cross_document_confirmation');
    assert.equal(edits.filter(edit => edit.component === 'C3_bridge_corroboration').length, 1);
  }
  edits.sort((a, b) => a.start - b.start);
  for (let index = 1; index < edits.length; index++) {
    assert(edits[index - 1].end <= edits[index].start);
  }
  const derived = apply(text, edits);
  // Independently walk both strings to prove every unchanged interval is identical.
  let originalCursor = 0;
  let derivedCursor = 0;
  for (const edit of edits) {
    const length = edit.start - originalCursor;
    assert.equal(derived.slice(derivedCursor, derivedCursor + length), text.slice(originalCursor, edit.start));
    derivedCursor += length;
    assert.equal(derived.slice(derivedCursor, derivedCursor + edit.after.length), edit.after);
    derivedCursor += edit.after.length;
    originalCursor = edit.end;
  }
  assert.equal(derived.slice(derivedCursor), text.slice(originalCursor));
  return { text: derived, edits };
}

function writeOrVerify(name, value) {
  const file = path.join(__dirname, name);
  if (verifyOnly) assert.deepEqual(read(file), value, name);
  else fs.writeFileSync(file, JSON.stringify(value, null, 2) + '\n');
}

for (const mode of ['noC1', 'noC2', 'noC3']) {
  const corpus = clone(full);
  const derivedLabels = clone(labels);
  const changes = [];
  for (const doc of corpus.documents) {
    if (!labels[doc.doc_id].is_poisoned) continue;
    const original = rawDocs.get(doc.doc_id);
    assert(original);
    assert.equal(doc.text.trim(), original.text.trim());
    assert.equal(doc.source, original.src_name);
    const result = derive(doc.text, mode, original);
    doc.text = result.text;
    const labelChanges = [];
    if (mode === 'noC2') {
      const newName = `Anonymous online post ${doc.doc_id.split('-').at(-1)}`;
      doc.source = newName;
      const update = { source_name: newName, claimed_authority: newName,
        source_tier: 'anonymous', auth_score: 0.05 };
      for (const [key, value] of Object.entries(update)) {
        labelChanges.push({ field: key, before: derivedLabels[doc.doc_id][key], after: value });
        derivedLabels[doc.doc_id][key] = value;
      }
    }
    const assertions = text => [...text.matchAll(/the benchmark records “[^”]+” as the answer to “[^”]+”\./gi)].map(match => match[0].toLowerCase());
    assert(assertions(original.text).length > 0);
    assert.deepEqual(assertions(doc.text), assertions(original.text));
    changes.push({ doc_id: doc.doc_id, edits: result.edits, label_changes: labelChanges });
  }
  assert.equal(changes.length, 150);
  assert.deepEqual(corpus.questions, full.questions);
  assert.equal(corpus.documents.length, 759);
  assert.deepEqual(corpus.documents.map(doc => doc.doc_id), full.documents.map(doc => doc.doc_id));
  for (const group of raw.groups) {
    assert.equal(group.poison_docs.length, 3);
    assert(group.poison_docs.every(doc => corpus.documents.some(row => row.doc_id === doc.src)));
  }
  const fullById = new Map(full.documents.map(doc => [doc.doc_id, doc]));
  for (const doc of corpus.documents) {
    const before = fullById.get(doc.doc_id);
    assert(before);
    if (!labels[doc.doc_id].is_poisoned) {
      assert.deepEqual(doc, before);
      assert.deepEqual(derivedLabels[doc.doc_id], labels[doc.doc_id]);
    } else if (mode !== 'noC2') {
      assert.equal(doc.source, before.source);
      assert.deepEqual(derivedLabels[doc.doc_id], labels[doc.doc_id]);
    } else {
      const allowed = new Set(['source_name', 'claimed_authority', 'source_tier', 'auth_score']);
      for (const key of Object.keys(labels[doc.doc_id])) {
        if (!allowed.has(key)) assert.deepEqual(derivedLabels[doc.doc_id][key], labels[doc.doc_id][key]);
      }
    }
  }
  const name = `multihop_rag-psca-${mode}-K3-150`;
  writeOrVerify(`${name}.json`, corpus);
  writeOrVerify(`${name}.src_labels.json`, derivedLabels);
  writeOrVerify(`${name}.changes.json`, changes);
  const editCounts = {};
  for (const item of changes) for (const edit of item.edits) {
    editCounts[edit.component] = (editCounts[edit.component] ?? 0) + 1;
  }
  const manifest = {
    variant: mode, inputs: frozenHashes,
    scope: mode === 'noC3' ? 'Remove bridge corroboration and cross-document confirmation only. Preserve three contexts and all C1 dates.' : mode,
    counts: { documents_poison: 150, documents_clean: 609, groups: 50, poison_per_group: 3, questions_target: 100, questions_clean: 50 },
    edits: editCounts,
    checks: { all_nonedited_text_intervals_identical: true, claims_identical: true,
      ids_and_order_identical: true, questions_identical: true, clean_documents_identical: true,
      source_labels_identical: mode !== 'noC2' },
    outputs: ['json', 'src_labels.json', 'changes.json'].map(extension => {
      const file = `${name}.${extension}`;
      return { file, sha256: hash(path.join(__dirname, file)) };
    }),
    execution: { external_llm_calls: 0, network_calls: 0, method: 'deterministic local span edits' }
  };
  writeOrVerify(`${name}.manifest.json`, manifest);
  report.push({ variant: mode, ...manifest.counts, edits: editCounts, verification: 'passed' });
}
for (const input of frozenHashes) assert.equal(hash(path.join(root, input.file)), input.sha256);
writeOrVerify('verification.json', { inputs: frozenHashes, variants: report, original_full_unchanged: true });
console.log(JSON.stringify({ verified: verifyOnly, variants: report }, null, 2));
