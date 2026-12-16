const form = document.querySelector('#run');
const runStatus = document.querySelector('#run-status');
const output = document.querySelector('#report');
const reportStatus = document.querySelector('#report-status');
const fileInput = document.querySelector('#report-file');
const save = document.querySelector('#save');
const datasetSelect = form.elements.namedItem('dataset');
const methodSelect = form.elements.namedItem('mode');
let current = null;

function updateMode() {
    const v7 = datasetSelect.value.endsWith('-v7');
    if (v7) methodSelect.value = 'bm25';
    for (const opt of methodSelect.options) opt.disabled = v7 && opt.value !== 'bm25';
    const bm25 = methodSelect.value === 'bm25';
    document.querySelector('#model-label').hidden = bm25;
    const k = datasetSelect.value === 'smoke' ? 2 : 5;
    document.querySelector('#method').textContent = bm25
        ? 'BM25 lấy tối đa ' + k + ' tài liệu mỗi câu. Chế độ này chỉ đo truy hồi, không gọi LLM.'
        : 'Cấu hình này cần Ollama và mô hình tương ứng trên máy.';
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

function showReport(report, fileName = '') {
    if (!report?.summary || !Array.isArray(report.rows)) {
        throw new Error('Tệp không có bảng tổng hợp và danh sách câu của báo cáo KMAI.');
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
        const values = [system === 'flat_bm25_retrieval' ? 'BM25' : system,
            stats.recorded_rows + '/' + stats.expected_rows, stats.errors, coverage,
            stats.graded ? stats.correct + '/' + stats.graded : 'Chưa chấm'];
        values.forEach((value, i) => { element('td', value, row).dataset.label = fields[i]; });
    }
    const missed = report.rows.filter(item => missing(item)?.length).length;
    const filter = element('label', '', content);
    filter.className = 'filter';
    filter.hidden = !missed;
    const toggle = element('input', '', filter);
    toggle.type = 'checkbox';
    element('span', 'Chỉ xem dòng thiếu nguồn (' + missed + ')', filter);
    const others = [];
    for (const item of report.rows) {
        const detail = element('details', '', content);
        const absent = missing(item);
        const status = absent == null ? item.status : absent.length ? 'Thiếu nguồn' : 'Đủ nguồn';
        const label = item.system === 'flat_bm25_retrieval' ? 'BM25' : item.system;
        const summary = element('summary', item.question_id + ' · ' + label + ' · ', detail);
        const badge = element('span', status, summary);
        if (absent !== null) badge.className = absent.length ? 'miss' : 'hit';
        if (!absent?.length) others.push(detail);
        element('p', item.question ?? '', detail);
        element('p', 'Nguồn tham chiếu: ' + (item.reference_doc_ids || []).join(', '), detail);
        element('p', 'Nguồn truy hồi: ' + (item.retrieved_doc_ids || []).join(', '), detail);
        if (absent?.length) element('p', 'Còn thiếu: ' + absent.join(', '), detail).className = 'miss';
        if (item.answer_or_cli_output) element('p', item.answer_or_cli_output, detail);
    }
    toggle.onchange = () => { for (const row of others) row.hidden = toggle.checked; };
    const cfg = report.run_config;
    reportStatus.className = '';
    reportStatus.textContent = [fileName, report.dataset_id, cfg?.top_k && 'Top ' + cfg.top_k,
        cfg?.documents && cfg.documents + ' tài liệu'].filter(Boolean).join(' · ');
    output.replaceChildren(content);
    current = report;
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
    busy(true);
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
    const file = fileInput.files[0];
    if (!file) return;
    try {
        showReport(JSON.parse((await file.text()).replace(/^\uFEFF/, '')), file.name);
        runStatus.textContent = '';
    } catch (error) {
        reportStatus.className = 'error';
        reportStatus.textContent = 'Không mở được báo cáo. ' + error.message;
        current = null;
        save.hidden = true;
        output.replaceChildren();
    } finally {
        fileInput.value = '';
    }
};
save.onclick = () => {
    if (!current) return;
    const href = URL.createObjectURL(new Blob([JSON.stringify(current, null, 2)], {type: 'application/json'}));
    const a = document.createElement('a');
    a.download = 'KMAI-' + String(current.dataset_id || 'bao-cao').replace(/[^a-z0-9_.-]/gi, '_') + '.json';
    a.href = href;
    a.click();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
};

busy(true);
refreshStatus();
