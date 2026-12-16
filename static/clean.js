const form = document.querySelector('#run');
const runStatus = document.querySelector('#run-status');
const output = document.querySelector('#report');
const reportStatus = document.querySelector('#report-status');
const fileInput = document.querySelector('#report-file');
const save = document.querySelector('#save');
const datasetSelect = form.elements.namedItem('dataset');
const methodSelect = form.elements.namedItem('mode');
let current = null;

const generate = document.querySelector('#generate');
const generator = form.elements.namedItem('model');
const isCloud = value => ['gemini', 'groq'].includes(value);
const judge = document.querySelector('#judge');
const build = document.querySelector('#build');
const historyBox = document.querySelector('#history');
const compare = document.querySelector('#comparison');
const runs = [];
let dirty = false;
const labels = new Map([['flat_bm25_retrieval', 'BM25'], ['flat_dense', 'Dense'],
    ['flat_embedding_bm25', 'Hybrid'], ['ms_graphrag_local', 'GraphRAG Local']]);
const method = key => labels.get(key) || key;

function updateMode() {
    const v7 = datasetSelect.value.endsWith('-v7');
    if (!v7 && methodSelect.value === 'dense') methodSelect.value = 'bm25';
    for (const opt of methodSelect.options) opt.disabled = opt.value === 'dense' && !v7;
    const graph = methodSelect.value === 'local';
    const answers = graph || (v7 ? generate.value === 'yes' : methodSelect.value !== 'bm25');
    for (const box of [generator, judge]) {
        const allowed = v7 && (box !== generator || !graph);
        for (const opt of box.options) {
            if (isCloud(opt.value)) opt.disabled = opt.hidden = !allowed;
        }
        if ((!allowed || !answers) && isCloud(box.value)) box.value = box === generator ? 'mistral' : '';
    }
    document.querySelector('#generate-label').hidden = !v7 || graph;
    document.querySelector('#model-label').hidden = !answers;
    document.querySelector('#judge-label').hidden = !answers || !v7;
    document.querySelector('#build-label').hidden = !graph || !v7;
    if (!graph || !v7) build.checked = false;
    const k = datasetSelect.value === 'smoke' ? 2 : 5;
    const info = graph ? 'GraphRAG Local dùng ngữ cảnh đồ thị. Dựng chỉ mục lần đầu có thể mất nhiều giờ.'
        : 'Tối đa ' + k + ' tài liệu mỗi câu.' + (methodSelect.value === 'bm25' ? '' : ' Cần nomic-embed-text trên Ollama.');
    const remote = v7 && answers && (isCloud(generator.value) || isCloud(judge.value));
    document.querySelector('#method').textContent = info + (remote
        ? ' Gửi dữ liệu đến API đã chọn. Có thể phát sinh phí. Truy hồi vẫn chạy trên máy.'
        : answers ? ' Sinh đáp án bằng Ollama cục bộ.' : ' Không sinh câu trả lời.');
}
form.addEventListener('change', updateMode);
updateMode();

function element(tag, text, parent = output) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
}

function missing(item) {
    if (item.source_mapping === 'partial' || item.source_mapping === 'unavailable' ||
        !Array.isArray(item.reference_doc_ids) || !item.reference_doc_ids.length ||
        !Array.isArray(item.retrieved_doc_ids)) return null;
    return item.reference_doc_ids.filter(id => !item.retrieved_doc_ids.includes(id));
}

function showReport(report, fileName = '', remember = true) {
    if (!report?.summary || !Array.isArray(report.rows)) {
        throw new Error('Tệp không có bảng tổng hợp và danh sách câu của báo cáo KMAI.');
    }
    if (!report.rows.length || report.rows.some(item => !Object.hasOwn(report.summary, item.system))) {
        throw new Error('Báo cáo thiếu dữ liệu từng câu.');
    }
    const content = document.createDocumentFragment();
    const table = element('table', '', element('div', '', content));
    table.parentElement.className = 'scroll';
    const header = element('tr', '', element('thead', '', table));
    const fields = ['Cấu hình', 'Đã ghi', 'Lỗi', 'Đủ nguồn', 'Đúng trên lượt đã chấm'];
    for (const name of fields) element('th', name, header).scope = 'col';
    const body = element('tbody', '', table);
    for (const [system, stats] of Object.entries(report.summary)) {
        const row = element('tr', '', body);
        const checked = stats.source_checked;
        const coverage = checked && stats.source_hits != null
            ? stats.source_hits + '/' + checked + ' (' + (100 * stats.source_hits / checked).toLocaleString('vi-VN', {maximumFractionDigits: 1}) + '%)'
            : stats.source_hits ?? 'Chưa đo';
        const values = [method(system),
            stats.recorded_rows + '/' + stats.expected_rows, stats.errors, coverage,
            stats.graded ? stats.correct + '/' + stats.graded : 'Chưa chấm'];
        values.forEach((value, i) => { element('td', value, row).dataset.label = fields[i]; });
    }
    const controls = element('div', '', content);
    controls.className = 'row-tools';
    const search = element('input', '', controls);
    search.type = 'search';
    search.placeholder = 'Tìm mã câu hoặc nội dung câu hỏi';
    search.setAttribute('aria-label', search.placeholder);
    const filter = element('select', '', controls);
    filter.setAttribute('aria-label', 'Lọc kết quả từng câu');
    const count = element('span', '', controls);
    count.setAttribute('role', 'status');
    const filters = [
        ['Tất cả', () => true],
        ['Thiếu nguồn', r => missing(r)?.length > 0],
        ['Chưa đối chiếu nguồn', r => missing(r) === null],
        ['Lỗi xử lý hoặc chấm', r => ['error','timeout'].includes(r.status) || r.judge_error],
        ['Đã sinh, chưa chấm', r => r.status === 'ok' && r.correct == null],
        ['Trả lời sai', r => r.correct === 0]
    ];
    const entries = [];
    function applyFilters() {
        const term = search.value.trim().toLocaleLowerCase('vi');
        let visible = 0;
        for (const {detail, item, text} of entries) {
            detail.hidden = !text.includes(term) || !filters[filter.selectedIndex][1](item);
            if (!detail.hidden) visible++;
        }
        count.textContent = visible + '/' + entries.length + ' dòng';
    }
    function updateFilters() {
        const previous = filter.value || '0';
        filter.replaceChildren();
        filters.forEach(([label, match], i) => {
            element('option', label + ' (' + report.rows.filter(match).length + ')', filter).value = String(i);
        });
        filter.value = previous;
        applyFilters();
    }
    filter.onchange = search.oninput = applyFilters;
    for (const item of report.rows) {
        const detail = element('details', '', content);
        const absent = missing(item);
        const status = absent == null ? 'Chưa đối chiếu nguồn' : absent.length ? 'Thiếu nguồn' : 'Đủ nguồn';
        const label = method(item.system);
        const errorLabel = ['timeout','error'].includes(item.status) ? 'Lỗi xử lý · ' : '';
        const summary = element('summary', item.question_id + ' · ' + label + ' · ', detail);
        const badge = element('span', errorLabel + status, summary);
        if (errorLabel || absent !== null) badge.className = errorLabel || absent.length ? 'miss' : 'hit';
        entries.push({detail, item, text: [item.question_id, item.question].join(' ').toLocaleLowerCase('vi')});
        element('p', item.question ?? '', detail);
        element('p', 'Nguồn tham chiếu: ' + (item.reference_doc_ids || []).join(', '), detail);
        element('p', 'Nguồn truy hồi: ' + (item.retrieved_doc_ids || []).join(', '), detail);
        if (absent?.length) element('p', 'Còn thiếu: ' + absent.join(', '), detail).className = 'miss';
        if (item.error) element('p', item.error, detail).className = 'miss';
        if (item.answer_or_cli_output) element('p', 'Trả lời: ' + item.answer_or_cli_output, detail);
        if (item.reference_answer) element('p', 'Đáp án chuẩn: ' + item.reference_answer, detail);
        if (item.grade_source === 'explicit-abstention-no-v1') {
            element('p', 'Quy tắc chấm phát hiện câu từ chối. Điểm LLM gốc được giữ để đối chiếu.', detail).className = 'miss';
            element('span', ' · Đã điều chỉnh', summary);
        }
        if (item.judge_error) element('p', 'Bộ chấm gặp lỗi. Hãy kiểm tra thủ công.', detail).className = 'miss';
        if (item.status === 'ok' && item.answer_or_cli_output && item.reference_answer) {
            const gradeLabel = element('label', 'Chấm nội dung', detail);
            if (item.judge_correct != null) gradeLabel.append(' · LLM chọn ' + (item.judge_correct ? 'đúng' : 'sai'));
            const grade = element('select', '', gradeLabel);
            for (const [value, name] of [['', 'Chưa chấm'], ['1', 'Đúng'], ['0', 'Sai']]) {
                element('option', name, grade).value = value;
            }
            grade.value = String(item.correct ?? '');
            const verdict = element('span', '', summary);
            const update = () => { verdict.textContent = item.correct == null ? ' · Chưa chấm' : item.correct ? ' · Đúng' : ' · Sai'; };
            update();
            grade.onchange = () => {
                item.correct = grade.value === '' ? null : Number(grade.value);
                item.grade_source = 'manual';
                dirty = true;
                update();
                const graded = report.rows.filter(r => r.system === item.system && r.status === 'ok' && [0,1].includes(r.correct));
                const stats = report.summary[item.system];
                stats.graded = graded.length;
                stats.correct = graded.length ? graded.reduce((a, r) => a + r.correct, 0) : null;
                stats.accuracy_on_graded = graded.length ? stats.correct / stats.graded : null;
                body.rows[Object.keys(report.summary).indexOf(item.system)].lastElementChild.textContent =
                    stats.graded ? stats.correct + '/' + stats.graded : 'Chưa chấm';
                updateFilters();
                renderRuns();
            };
        }
    }
    updateFilters();
    const cfg = report.run_config;
    reportStatus.className = '';
    reportStatus.textContent = [fileName, report.dataset_id, cfg?.top_k && 'Top ' + cfg.top_k,
        cfg?.documents && cfg.documents + ' tài liệu', cfg?.chat_model, cfg?.judge_model && 'Chấm bằng ' + cfg.judge_model].filter(Boolean).join(' · ');
    output.replaceChildren(content);
    current = report;
    if (remember) runs.push({report, fileName, saved: JSON.stringify(report)});
    renderRuns();
    save.hidden = false;
}

async function request(options) {
    const response = await fetch('/api/psca-clean', options);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error);
    return body;
}

function busy(value) {
    for (const el of form.elements) el.disabled = value;
    document.querySelector('#open').disabled = value;
    if (!value) {
        updateMode();
        compare.hidden = !runs.length;
    }
}

function showError(error) {
    busy(false);
    runStatus.className = 'error';
    runStatus.textContent = error.message;
}

async function refresh() {
    const run = await request();
    runStatus.className = run.state === 'error' ? 'error' : '';
    runStatus.textContent = run.message ?? '';
    busy(run.state === 'running');
    if (run.state === 'running') setTimeout(refreshStatus, 800);
    if (run.state === 'done') showReport(run.report);
}

function refreshStatus() {
    refresh().catch(showError);
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    const config = Object.fromEntries(new FormData(form));
    config.use_lcc = false;
    if (config.dataset.endsWith('-v7')) {
        config.generate = config.mode === 'local' || generate.value === 'yes';
        config.judge = config.generate ? judge.value : '';
        config.build = config.mode === 'local' && build.checked;
        if (config.generate && (isCloud(config.model) || isCloud(config.judge))) {
            const notice = ['Lượt 50 câu này có thể phát sinh phí API.'];
            if (isCloud(config.model)) notice.push(config.model + ' nhận câu hỏi và toàn văn các tài liệu truy hồi (tối đa 50 lượt gọi).');
            if (isCloud(config.judge)) notice.push(config.judge + ' nhận câu hỏi, đáp án chuẩn và câu trả lời (tối đa 50 lượt gọi).');
            if (!window.confirm(notice.join('\n') + '\nTiếp tục?')) return;
            config.cloud_confirmed = true;
        }
    }
    busy(true);
    compare.hidden = true;
    output.replaceChildren();
    current = null;
    save.hidden = true;
    runStatus.className = '';
    runStatus.textContent = 'Đang kiểm tra dữ liệu…';
    reportStatus.textContent = '';
    try {
        await request({
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(config),
        });
        refreshStatus();
    } catch (error) {
        showError(error);
    }
});

document.querySelector('#open').onclick = () => fileInput.click();
fileInput.onchange = async () => {
    const files = Array.from(fileInput.files);
    if (!files.length) return;
    busy(true);
    try {
        for (const file of files) showReport(JSON.parse((await file.text()).replace(/^\uFEFF/, '')), file.name);
        runStatus.textContent = '';
    } catch (error) {
        reportStatus.className = 'error';
        reportStatus.textContent = 'Không mở được báo cáo. ' + error.message;
        current = null;
        document.querySelector('#metrics').replaceChildren();
        save.hidden = true;
        output.replaceChildren();
    } finally {
        busy(false);
        fileInput.value = '';
    }
};
save.onclick = () => {
    if (!current) return;
    const href = URL.createObjectURL(new Blob([JSON.stringify(current, null, 2)], {type: 'application/json'}));
    const a = document.createElement('a');
    a.download = 'KMAI-' + [current.dataset_id, current.run_config?.mode || Object.keys(current.summary)[0],
        current.run_config?.chat_model].filter(Boolean).join('-').replace(/[^a-z0-9_.-]/gi, '_') + '.json';
    a.href = href;
    a.click();
    runs.filter(run => run.report === current).forEach(run => { run.saved = JSON.stringify(current); });
    dirty = runs.some(run => run.report.rows.some(r => r.grade_source === 'manual') && run.saved !== JSON.stringify(run.report));
    setTimeout(() => URL.revokeObjectURL(href), 1000);
};

function comparisonRows() {
    const rows = [];
    runs.forEach(({report}, index) => {
        const cfg = report.run_config || {};
        for (const [key, s] of Object.entries(report.summary)) {
            const edits = report.rows.filter(r => r.system === key && r.grade_source === 'manual' && r.correct != null).length;
            rows.push([index + 1, report.dataset_id, method(key), cfg.chat_model || report.rows.find(r => r.system === key)?.model_family || '—',
                cfg.top_k ?? '—', s.recorded_rows, s.errors, s.source_hits, s.source_checked,
                s.source_checked ? (s.source_hits * 100 / s.source_checked).toFixed(2) : '',
                s.generation_ok, s.correct, s.graded, s.graded ? (100 * s.correct / s.graded).toFixed(2) : '',
                cfg.judge_model || '—', edits, cfg.release_file_sha256, cfg.embedding_model, report.origin, report.judge_errors ?? 0, cfg.chat_provider, cfg.judge_provider, cfg.run_id]);
        }
    });
    return rows;
}
const columns = ['Lượt', 'Dữ liệu', 'Phương pháp', 'Mô hình', 'Top-k', 'Đã ghi', 'Lỗi', 'Đủ nguồn', 'Đã đối chiếu',
    'Đủ nguồn (%)', 'Đã sinh', 'Đúng', 'Đã chấm', 'Đúng trên lượt đã chấm (%)', 'LLM chấm', 'Chấm tay', 'SHA-256', 'Embedding', 'Loại', 'Lỗi chấm', 'Dịch vụ sinh', 'Dịch vụ chấm', 'Mã lượt'];
function ratio(n, d) {
    if (!Number.isInteger(n) || !Number.isInteger(d) || d < 1) return '—';
    return n + '/' + d + ' (' + (n / d).toLocaleString('vi-VN', {style:'percent', maximumFractionDigits:1}) + ')';
}

function indicators() {
    const box = document.querySelector('#metrics');
    box.replaceChildren();
    if (!current) return;
    const cfg = current.run_config || {};
    for (const [key, s] of Object.entries(current.summary)) {
        element('h3', method(key) + ' · Lượt ' + (runs.findIndex(r => r.report === current) + 1), box);
        const cards = element('div', '', box);
        cards.className = 'metrics-grid';
        for (const [name, value] of [
            ['Đủ nguồn / đã đối chiếu', ratio(s.source_hits, s.source_checked)],
            ['Đã đối chiếu / dự kiến', ratio(s.source_checked, s.expected_rows)],
            ['Đã chấm / đã sinh', s.generation_ok ? ratio(s.graded, s.generation_ok) : '—'],
            ['Đúng / đã chấm', s.graded ? ratio(s.correct, s.graded) : 'Chưa chấm']
        ]) {
            const cell = element('div', '', cards);
            element('span', name, cell);
            element('strong', value, cell);
        }
    }
    element('p', 'Một câu đủ nguồn khi hệ thống tìm thấy tất cả tài liệu tham chiếu. PRR được đánh giá riêng. Dấu — nghĩa là chưa có dữ liệu hoặc chỉ số không áp dụng.', box).className = 'muted';
    const meta = element('details', '', box);
    element('summary', 'Thông tin lượt chạy', meta);
    const list = element('dl', '', meta);
    const dirty = cfg.code?.dirty;
    for (const [label, value] of [
        ['Mã lượt', cfg.run_id], ['Phiên bản', cfg.dataset_version], ['Tập câu', cfg.split],
        ['SHA-256 bản phát hành', cfg.release_file_sha256], ['Commit', cfg.code?.commit],
        ['Mã nguồn khi chạy', dirty === true ? 'Có thay đổi chưa commit' : dirty === false ? 'Sạch' : null],
        ['Mô hình nhúng', cfg.embedding_model], ['Mô hình sinh', cfg.chat_model],
        ['Mô hình chấm', cfg.judge_model], ['Quy tắc chấm', cfg.grade_rule_for_new_scores || cfg.grade_rule]
    ]) {
        element('dt', label, list);
        element('dd', value || '—', list);
    }
    element('p', 'Thông tin lấy từ báo cáo. Dùng verify_report_v7 để đối chiếu với tệp gốc.', meta);
}

function compareConditions() {
    const notice = document.querySelector('#compare-warning');
    notice.textContent = '';
    if (runs.length < 2) return;
    const differences = [];
    const differs = fn => new Set(runs.map(({report:r}) => JSON.stringify(fn(r, r.run_config || {})))).size > 1;
    if (differs((r,c) => [r.dataset_id, c.split, c.release_file_sha256])) differences.push('bộ dữ liệu hoặc phiên bản');
    if (differs(r => [...new Set(r.rows.map(x => x.question_id))].sort())) differences.push('tập câu hỏi');
    if (differs((r,c) => c.top_k ?? null)) differences.push('giới hạn truy hồi');
    if (differs((r,c) => c.chat_model || null)) differences.push('mô hình sinh');
    if (differs((r,c) => [c.judge_model || null, c.grade_rule || null, c.grade_rule_for_new_scores || null,
        c.judge_rubric || null, r.rows.some(x => x.grade_source === 'manual')])) differences.push('cách chấm');
    if (differs(r => [...new Set(r.rows.filter(x => x.correct != null).map(x => x.question_id))].sort())) differences.push('tập câu đã chấm');
    if (differs(r => r.origin)) differences.push('loại báo cáo');
    const notes = [];
    if (differences.length) notes.push('Các lượt khác nhau về ' + differences.join(', ') + '. Hãy đối chiếu điều kiện trước khi so sánh tỷ lệ.');
    if (runs.some(({report:r}) => !r.run_config?.release_file_sha256)) notes.push('Có báo cáo thiếu SHA-256 bản phát hành.');
    notice.textContent = notes.join(' ');
}

function renderRuns() {
    compare.hidden = !runs.length;
    indicators();
    compareConditions();
    historyBox.replaceChildren();
    const table = element('table', '', historyBox);
    const head = element('tr', '', element('thead', '', table));
    for (const label of ['Lượt', 'Dữ liệu', 'Phương pháp', 'Mô hình', 'Đủ nguồn', 'Đúng / đã chấm']) element('th', label, head);
    const body = element('tbody', '', table);
    for (const r of comparisonRows()) {
        const run = runs[r[0] - 1];
        const tr = element('tr', '', body);
        const button = element('button', String(r[0]), element('td', '', tr));
        button.className = 'btn';
        button.title = run.fileName || 'Xem lượt ' + r[0];
        button.onclick = () => {
            showReport(run.report, run.fileName, false);
            runStatus.textContent = '';
        };
        if (run.report === current) tr.className = 'selected';
        for (const value of [r[1], r[2], r[3], ratio(r[7], r[8]), ratio(r[11], r[12])]) {
            element('td', value, tr);
        }
    }
}
document.querySelector('#csv').onclick = () => {
    const cell = value => {
        const s = String(value ?? '');
        return '"' + (/^\s*[=+@-]/.test(s) ? "'" : '') + s.replaceAll('"', '""') + '"';
    };
    const csv = [columns, ...comparisonRows()].map(row => row.map(cell).join(';')).join('\r\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\uFEFF', csv], {type: 'text/csv;charset=utf-8'}));
    a.download = 'KMAI-so-sanh.csv';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
window.addEventListener('beforeunload', event => {
    if (dirty) { event.preventDefault(); event.returnValue = true; }
});

busy(true);
refreshStatus();
