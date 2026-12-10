const form = document.querySelector('#run');
const runStatus = document.querySelector('#run-status');
const output = document.querySelector('#report');
const reportStatus = document.querySelector('#report-status');

function element(tag, text, parent = output) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
}

function showReport(report) {
    if (!report?.summary || !Array.isArray(report.rows)) {
        throw new Error('Tệp không có bảng tổng hợp và danh sách câu của báo cáo KMAI.');
    }
    output.replaceChildren();
    const table = element('table', '');
    const header = element('tr', '', element('thead', '', table));
    for (const name of ['Cấu hình', 'Đã ghi', 'Lỗi', 'Đủ nguồn', 'Đúng trên lượt đã chấm']) {
        element('th', name, header).scope = 'col';
    }
    const body = element('tbody', '', table);
    for (const [system, stats] of Object.entries(report.summary)) {
        const row = element('tr', '', body);
        for (const value of [system, stats.recorded_rows + '/' + stats.expected_rows,
            stats.errors, stats.source_hits ?? 'Chưa đo',
            stats.graded ? stats.correct + '/' + stats.graded : 'Chưa chấm']) {
            element('td', value, row);
        }
    }
    for (const item of report.rows) {
        const detail = element('details', '');
        element('summary', item.question_id + ' · ' + item.system + ' · ' + item.status, detail);
        element('p', item.question ?? '', detail);
        element('p', 'Nguồn tham chiếu: ' + (item.reference_doc_ids || []).join(', '), detail);
        element('p', 'Nguồn truy hồi: ' + (item.retrieved_doc_ids || []).join(', '), detail);
        element('p', item.answer_or_cli_output ?? '', detail);
    }
}

async function request(options) {
    const response = await fetch('/api/psca-clean', options);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error);
    return body;
}

async function refresh() {
    const run = await request();
    runStatus.textContent = run.message ?? '';
    form.querySelector('button').disabled = run.state === 'running';
    if (run.state === 'running') setTimeout(refreshStatus, 1500);
    if (run.state === 'done') showReport(run.report);
}

function refreshStatus() {
    refresh().catch(error => {
        runStatus.textContent = error.message;
        form.querySelector('button').disabled = false;
    });
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    const config = Object.fromEntries(new FormData(form));
    config.use_lcc = false;
    form.querySelector('button').disabled = true;
    try {
        await request({
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(config),
        });
        refreshStatus();
    } catch (error) {
        runStatus.textContent = error.message;
        form.querySelector('button').disabled = false;
    }
});

document.querySelector('#report-file').addEventListener('change', async event => {
    const file = event.target.files[0];
    if (!file) return;
    try {
        showReport(JSON.parse((await file.text()).replace(/^\uFEFF/, '')));
        reportStatus.textContent = 'Đã mở ' + file.name;
    } catch (error) {
        reportStatus.textContent = error.message;
    }
});

refreshStatus();
