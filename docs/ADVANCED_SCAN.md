# KMAI SYSTEM ATTACK — Scan nâng cao

Trang **Scan nâng cao** nhận tệp mã nguồn, ZIP tối đa 20 MiB, hoặc URL repo GitHub công khai ở nhánh mặc định. Nguồn GitHub đọc snapshot qua HTTPS. Chạy `python .\web_server.py --scan-root "D:\Repos"` để bật lựa chọn thư mục bên dưới thư mục gốc đã cấu hình. CLI cũng nhận thư mục dự án.

Bộ quét nhận tối đa 1.200 tệp trong phạm vi, 64 MiB nội dung và 1 MiB mỗi tệp mã. Tệp vượt hạn mức được liệt kê ở `skipped`. Mỗi đồ thị chọn tối đa 6 MiB mã, ưu tiên tệp chứa chỉ báo rủi ro. JSON ghi số tệp đưa vào từng đồ thị và cờ giới hạn. Tab **Scan Code** phục vụ quét nhanh các tệp nhỏ.

## Công cụ và phạm vi

| Phần | Kết quả |
| --- | --- |
| Python | Đồ thị hàm, phương thức `self`, import tuyệt đối/tương đối và alias. Tóm tắt taint qua hàm/trả về và đối số đặt tên, gắn nguồn LLM/RAG với điểm thực thi hoặc truy vấn. Giới hạn 400 hàm và 20 vòng hội tụ. Không giải quyết dispatch động, import wildcard hay toàn bộ nhánh điều khiển. |
| JavaScript/TypeScript | Tree-sitter dựng cạnh gọi từ ESM import tĩnh tương đối. Taint liên tệp giới hạn ở hàm có tên, import ESM tĩnh và điểm thực thi đã biết. Cài bộ tùy chọn bằng `python -m pip install -r requirements-scan.txt`. |
| Agent rà phát hiện | Rà tối đa ba phát hiện liên hàm, ba lượt mỗi phát hiện. Tool chỉ đọc cấu trúc hàm, nơi gọi và cạnh đồ thị. Agent phải trích ID công cụ đã cấp. Nhận xét được lưu riêng để người rà soát kiểm chứng. |
| LLM tự tìm | Chọn tối đa bốn lát mã Python/JS/TS, kể cả khi rule không có phát hiện. Mỗi giả thuyết cần trích đúng dòng đã cung cấp. Chế độ cloud cần xác nhận gửi mã. Bộ lọc dùng mẫu, nên dùng Ollama cho mã nội bộ. |
| Mô hình và cấu hình | Nhận diện tệp pickle/PyTorch cần rà, xác minh cơ bản header và offset safetensors, dò mẫu Dockerfile và MCP. Không giải tuần tự hóa trọng số hoặc chạy lệnh khai báo. |
| Phụ thuộc | Đọc phiên bản ghim trong requirements, pyproject.toml và npm lockfile. Đọc tên gói khai báo trong package.json và các ứng viên tên gói từ import tĩnh. Tùy chọn tra cứu registry/OSV chỉ gửi tên gói và phiên bản. 404 có thể do tên import khác tên gói hoặc gói nội bộ. |
| AI-BOM | CycloneDX 1.6 JSON cho phụ thuộc đọc được và các tệp mô hình đã nhận diện, kèm SHA-256. Phạm vi là dữ liệu dự án đọc được, chưa lập bản đồ nguồn dữ liệu huấn luyện hay các phụ thuộc transitives chưa có lockfile. |

Bộ phân tích Python theo dõi biến được gán từ constructor đã nhận diện và các alias cùng phạm vi. Ví dụ, lệnh gọi trực tiếp trên một instance LangChain cũ được gắn nguồn LLM nếu import và phép gán chứng minh được nguồn. Constructor SDK chỉ được nhận diện là nguồn tại các phương thức sinh đầu ra được hỗ trợ. Hàm tùy biến, factory động và lời gọi chưa phân giải giữ mức bằng chứng hiện có. Bộ kiểm thử hồi quy thử bảy dạng nguồn với cả eval, exec và subprocess qua shell.

Phân tích mã và phụ thuộc trong phạm vi Python và JS/TS được hỗ trợ. Go, Java, notebook và hệ phụ thuộc riêng của các hệ này nằm ngoài phạm vi.

## CLI và CI

```powershell
python .\advanced_scan.py .\du-an --report report.json --bom ai-bom.cdx.json --sarif findings.sarif
python .\advanced_scan.py .\du-an --report report.json --tool semgrep --tool gitleaks --fail-on high
python .\advanced_scan.py .\du-an --report report.json --network --agent-model mistral:7b --discover
```

Cài Semgrep và Gitleaks riêng nếu bật công cụ. Semgrep chạy với file quy tắc cục bộ đi kèm. Dùng Community Edition cho các mẫu code riêng lẻ. Đồ thị Python liên tệp chạy bằng bộ phân tích nội bộ. Gitleaks chạy ở chế độ rà thư mục với che bí mật. Chỉ vị trí và quy tắc được đưa vào JSON. CLI không gọi pip hoặc npm để cài phụ thuộc của dự án được quét.

Exit code `0` là hoàn tất và đạt ngưỡng đã đặt, `1` là vượt ngưỡng phát hiện, `2` là lỗi hoặc phạm vi kiểm tra thiếu khi chạy cổng CI. Mẫu [workflow](../ci/kmai-scan.yml) quét PR ở thư mục mã nguồn đã chỉ định. Đặt trình quét và quy tắc gate trong phần được bảo vệ của repository hoặc workflow tin cậy. Chính sách áp theo phát hiện của cổng quét và lịch sử PR, không suy đoán tác giả của mã.

## Tập có đáp án

```powershell
python .\advanced_scan.py --evaluate --report scanner-gold.json
python .\advanced_scan.py --evaluate --upstream --report scanner-upstream.json
python .\advanced_scan.py --evaluate --upstream --agent-model mistral:7b --report scanner-upstream-ai.json
```

Tập offline có 19 mẫu tổng hợp, gồm năm cặp hồi quy cho cờ LangChain, Flask template, đường dẫn tệp và bí mật trong system prompt. Tập upstream tải cặp mô-đun LangChain v0.0.131/v0.0.150 và cặp hàm Gradio 4.44.1/5.0.0. Bộ này còn có cặp commit LangChain Experimental VectorSQLDatabaseChain trước và sau khi bỏ eval, theo [CVE-2024-21513](https://github.com/advisories/GHSA-cgcg-p68q-3w7v). Bộ upstream thêm cặp trước và sau khi LangChain thêm cổng opt-in vào Requests Toolkit theo [CVE-2025-2828](https://github.com/advisories/GHSA-h5gc-rm8j-5gpr). Tám tệp được xác minh SHA-256 rồi quét tĩnh. Ca Requests Toolkit kiểm tra cổng opt-in mặc định qua GenericRequestsWrapper. Opt-in là tín hiệu cấu hình và vẫn cần kiểm tra xác thực URL cùng ranh giới mạng. Dùng mã upstream như dữ liệu. Bản v0.0.150 là mẫu sau khi thay đường thực thi đang đo, không phải kết luận cả phiên bản an toàn. Tập mẫu báo TP/FP/FN/TN, precision và recall. Tùy chọn Ollama tính thêm kết quả khi coi các phát hiện Agent bác bỏ là âm tính để đo trade-off. Không tự gỡ phát hiện khỏi báo cáo chính. Các tập này là điểm khởi đầu, chưa đủ để kết luận Agent cải thiện bộ quét trên dự án thực.

Tham khảo: [LangChain CVE-2023-29374](https://github.com/advisories/GHSA-fprp-p869-w6q2), [PyTorch CVE-2025-32434](https://github.com/advisories/GHSA-53q9-r3pm-6pq6), [OSV](https://osv.dev/), [CycloneDX](https://cyclonedx.org/specification/overview/).

## Chạy thử mã Python do AI sinh

CLI tùy chọn `sandbox_smoke.py` nhận một tệp Python và một image ID SHA-256 của image Python Linux tin cậy đã có trong Docker cục bộ. Docker Desktop trên Windows cần chạy Linux containers.

```powershell
docker image inspect python:3.12-slim --format '{{.Id}}'
python .\sandbox_smoke.py .\generated.py --image-id sha256:THAY_BANG_ID_THAT --timeout 10
```

Lệnh chạy một tệp bằng stdin trong container giới hạn mạng, quyền, tài nguyên, thời gian và kích thước đầu ra. Container không được gắn thư mục host hoặc Docker socket. Dùng để smoke test nhỏ trên môi trường Docker tin cậy. Trên web, truyền `--smoke-image-id sha256:THAY_BANG_ID_THAT` khi khởi động. Trong **Scan nâng cao → Kiểm tra mã do AI sinh**, chọn model, nhập yêu cầu Python và bật chạy thử nếu cần. Hệ thống quét trước, dừng khi Python sai cú pháp hoặc có phát hiện từ mức cao. Đầu ra lưu trạng thái Docker và mã thoát. Mã repo tải lên đi qua luồng phân tích tĩnh.

Tham chiếu [Docker CLI](https://docs.docker.com/reference/cli/docker/container/run/) và [Gradio CVE-2024-47167](https://github.com/advisories/GHSA-576c-3j53-r9jj).

## Taint Python và lát đồ thị

`kmai_scanner/project_graph.py` phân giải hàm, phương thức và import. `kmai_scanner/py_taint.py` theo dõi tham số, giá trị trả về và một số nguồn HTTP, LLM, RAG. Quy tắc bổ sung điểm nhận ở SQL/Cypher, ghi vector, trình nạp pickle/torch, đường dẫn và HTML. Cảnh báo cấu hình gồm debug và CORS wildcard. Các quy tắc là xấp xỉ tĩnh, cần đối chiếu kiểm tra quyền, sanitizer và kiểm soát triển khai.

Agent Scan nâng cao chọn phát hiện Semgrep hoặc taint Python/JS, cắt tối đa hai bậc, giới hạn 12 ký hiệu, 20 cạnh và 10.000 byte dữ liệu mỗi lượt. Agent chỉ đọc thông tin cấu trúc và các cạnh được chọn. Scan Code ZIP Python dùng lát đồ thị nếu có phát hiện liên tệp; khi thiếu lát đồ thị, bước tùy chọn chỉ gửi các đoạn trích tĩnh có giới hạn. CLI sandbox chạy mã trong Docker Linux cục bộ, dùng image ID tin cậy và kiểm tra image không tự khai báo volume. Cấu hình vẫn phụ thuộc vào cách ly của Docker host.

Dữ liệu phụ thuộc 404 là ứng viên rà gói ảo, chưa kết luận tên import là tên package chính xác. Kiểm tra toàn bộ hợp đồng API theo phiên bản, phân tích trọng số sâu, benchmark quy mô lớn và kiểm chứng hiệu quả Agent trên mô hình thật là các phạm vi riêng.


Luồng Python có nguồn LLM được xác định và đi tới điểm thực thi động qua hàm được xếp Critical với độ tin cậy High, cùng mức với luồng LLM tương ứng trong một hàm. Khi trùng đúng tệp, dòng và cột của lời gọi, báo cáo bỏ cảnh báo mức Medium/Low chưa rõ nguồn. Mức của các loại nguồn và điểm nhận khác tiếp tục dùng thang tương ứng.

Precision và recall trong chế độ evaluate mô tả đúng các ca hồi quy đã chọn và các cặp upstream đã biết. Quy mô nhỏ và sự phụ thuộc trong cặp trước/sau khiến các giá trị này chưa phù hợp để ước lượng chất lượng trên repo mới.

Với mã do model sinh, bật **Tra tên gói import trên PyPI** nếu muốn kiểm tra các tên suy ra từ câu import. Kết quả không thấy gói chỉ là ứng viên cần rà, vì tên import và tên phân phối có thể khác nhau.

Chạy **python generated_code.py --model mistral:7b --model qwen2.5:7b** để so sánh tỷ lệ đầu ra Python có cảnh báo tĩnh theo một bộ thử nhỏ. Tùy chọn **--network** bật tra registry. Tùy chọn **--confirm-cloud** cho phép dùng model cloud. Báo cáo tách đầu ra sai định dạng khỏi mẫu số và gắn CWE cho các quy tắc đã ánh xạ. Không chạy mã trong benchmark.

Scan Code và CLI hỗ trợ model cloud khi người chạy đồng ý gửi dữ liệu phân tích. Với CLI, dùng **--agent-model** cùng **--confirm-cloud**. Agent và discovery vẫn là tín hiệu phục vụ rà soát, chưa tự xác nhận bằng thực thi động.

Trong lượt kiểm tra trên mã dự án thật, bản **smolagents v1.24.0** có 76 tệp được quét, gồm 73 tệp Python, và 31 cảnh báo tĩnh. SHA-256 của ZIP là 2b2d8d82a8e0d781cfa6303590c1c641678a18775d1e9d677bc21126e80e65cb. Các cảnh báo này chưa có nhãn đối chứng nên không dùng để tính precision hoặc recall.

## Kiểm chứng sink trong sandbox

Bật **Cho LLM tự tìm vấn đề** và **Kiểm chứng tối đa 3 ứng viên HTTP, đường dẫn hoặc tool** trong Scan nâng cao. Web dùng image Python Linux cục bộ đã cấu hình qua **--smoke-image-id**. CLI dùng **--discover --agent-model** cùng **--verify-image-id**.

KMAI yêu cầu model chọn nguồn đầu vào trong danh sách đã kiểm tra, rồi cấp URL canary dưới tên miền .invalid, tên tệp giả hoặc tên tool giả. Một harness cố định chạy biểu diễn giới hạn của hàm Python và thay sink bằng bộ ghi sự kiện. Với tool dispatch, dùng registry giả lập có đăng ký tool thử và kiểm tra điều kiện tra cứu. Docker chạy không có mạng, root filesystem chỉ đọc và có giới hạn tài nguyên. Kết quả xác nhận nghĩa là dữ liệu tới sink giả lập trong lát mã được hỗ trợ. SQL và vector chưa có harness kiểm chứng ngữ nghĩa truy vấn hoặc ranh giới tenant. Giả thuyết ngoài phạm vi, lỗi hạ tầng và ca không tái hiện được có trạng thái riêng. Danh sách xác nhận chỉ giữ các ca có bằng chứng khớp nonce.

Bộ chấm so sánh chạy bằng **python evaluate_repro.py --model mistral:7b --report http-pilot.json**. Thêm **--verify-image-id** để đo bước xác nhận trên Docker. Kết quả upstream, các lượt quét repo và mẫu rà thủ công của lần kiểm chứng có trong [SCAN_VALIDATION.json](SCAN_VALIDATION.json). Có thể mở JSON khi máy đang offline hoặc bị chặn tải upstream.

## Chạy thật trên máy có Docker

Từ PowerShell trong thư mục kma-ai-lab, kiểm tra Docker đang chạy Linux containers, chuẩn bị image Python đã có hoặc tải image từ registry tin cậy rồi lấy ID nội dung. Dùng tên model đã xuất hiện trong Ollama.

    docker info
    ollama list
    docker pull python:3.12-slim
    $image = docker image inspect python:3.12-slim --format '{{.Id}}'
    python .\evaluate_repro.py --model mistral:7b --verify-image-id $image --report docker-pilot.json

Đọc phần confirmed và trạng thái từng ca trong báo cáo. Nếu tất cả ca confirmed còn unmeasured, chưa có kết quả để tính tỷ lệ xác nhận. Máy đã có image có thể bỏ qua bước pull. Lần kiểm chứng đi kèm ZIP cài đủ Tree-sitter và chạy repo thật, còn sandbox Docker kiểm qua test harness cục bộ vì môi trường chạy không có daemon.

## Rà SQL, Cypher và ngữ cảnh phát hiện

Cài `requirements-scan.txt` trong `.venv` để bật parser SQLGlot và ANTLR Cypher. Scanner thay nội suy Python bằng giá trị đại diện rồi parse cú pháp, giữ vị trí của nội suy trong f-string, nối chuỗi, định dạng `%` và `.format()`. Không chạy truy vấn và không kết nối cơ sở dữ liệu. Cú pháp hợp lệ vẫn cần được đọc cùng taint và vị trí sink. Khi thiếu parser, báo cáo ghi `limited` và chỉ kiểm tra một số mẫu cú pháp cơ bản. Dialect riêng, truy vấn ghép qua nhiều biến và luồng ngoài giới hạn đồ thị cần được rà riêng.

Phát hiện trong `tests/`, `test_*.py` và thư mục ví dụ như `samples/` được gắn `source_context` trên web, JSON và SARIF. Mức độ và cổng CI vẫn dùng phân loại gốc.

Lượt quét với parser đã chạy trên sáu snapshot, gồm hai repo bổ sung Haystack và LangGraph. Vị trí SQL trong test DSPy không còn báo vì tên bảng là hằng module. Vị trí mock MCP của smolagents vẫn được báo và gắn nhãn mã kiểm thử. Các số liệu trong `local_validation` của [SCAN_VALIDATION.json](SCAN_VALIDATION.json) phản ánh phạm vi được quét.

Dùng [SCAN_REVIEW_SAMPLE.csv](SCAN_REVIEW_SAMPLE.csv) cho lượt rà độc lập. Người rà xem đúng snapshot và điền `rule_signal`, `false_positive` hoặc `needs_context` vào cột nhãn, kèm lý do. Đây là mẫu phân tầng từ các phát hiện đã báo, chưa có nhãn của người rà thứ hai và chưa đo các lỗi bị bỏ sót.
