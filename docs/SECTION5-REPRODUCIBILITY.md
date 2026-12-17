# Mục 5 · Tái lập đối chứng sạch V7

Quy trình này kiểm tra hai bản dữ liệu gốc, chạy BM25 Top 5 trên 50 câu sạch của mỗi bộ và đối soát từng câu. Chỉ cần CPU, Python 3.12 và hai tệp JSON gốc cho lượt BM25. Các bước 1–4 không gọi mô hình hoặc dịch vụ bên ngoài sau khi đã cài thư viện.

| Nội dung bài báo | Bằng chứng có thể kiểm tra |
| --- | --- |
| 5.1 · Cấu hình | Phiên bản dữ liệu, phương pháp truy hồi, giới hạn tài liệu và cấu hình mô hình trong `run_config` |
| 5.2 · Độ đo | Mẫu số đối chiếu nguồn và chấm đáp án, cách phân biệt với PRR ở phần 5 dưới đây |
| 5.3 · Lưu vết | Phiên bản mã nguồn, thời gian, tệp kết quả gốc, SHA-256 và phiếu chấm nếu có |

Lượt sạch không xác nhận các kết quả trên 100 truy vấn mục tiêu hay các bảng thực nghiệm chính ở Mục 7. Các bộ mẫu 5 và 25 câu trong kho có phạm vi riêng theo [SECTION5-RUN.md](../psca_clean/SECTION5-RUN.md).

## 1. Chuẩn bị trên Windows

Mở PowerShell tại thư mục chứa `clean_web.py`. Thay đường dẫn dữ liệu bằng thư mục chứa hai JSON. Nếu đã có môi trường Python 3.12, đặt `$Py` trỏ tới tệp `python.exe` của môi trường đó và bỏ qua lệnh tạo môi trường.

```powershell
py -3.12 -m venv .venv
$Py = '.\.venv\Scripts\python.exe'
$DataDir = 'D:\DuLieu\PSCA-v7'
& $Py --version
& $Py -m pip install -r requirements-test.txt
& $Py -m pip check
git rev-parse HEAD
git status --short
& $Py -X utf8 -B -m unittest discover -s tests -p '*section5*.py'
```

Nếu một lệnh thất bại, xử lý lỗi trước khi tiếp tục. Kiểm tra cả số bài bị bỏ qua. Thiếu PyYAML có thể khiến bài chuẩn bị GraphRAG bị bỏ qua. Ghi lại commit và các bản vá nếu có thay đổi chưa commit. Khi thiếu Git, trường commit có thể trống.

## 2. Xác minh đầu vào

Đặt hai tệp ngoài kho mã nguồn. Tên tệp, phiên bản đầy đủ và SHA-256 nằm trong [psca_clean_config.json](../psca_clean_config.json). HotpotQA có tên rút gọn trong Bảng 4 là `psca-ds-v2.2.0`, tương ứng bản `psca-ds-v2.2.0+dapandoc-cung-kieu`. MultiHop-RAG dùng `psca-multihop-rag-150-v1`.

```powershell
& $Py -X utf8 -B -m psca_clean.check_clean_v7 "$DataDir" --verify-only
$LASTEXITCODE
```

Cần hai dòng SHA-256 OK và mã thoát 0. Nếu sai, kiểm tra lại tệp phát hành gốc. Việc lưu lại JSON với định dạng khác có thể làm đổi SHA-256.

## 3. Chạy BM25

```powershell
& $Py -X utf8 -B -m psca_clean.check_clean_v7 "$DataDir"
$LASTEXITCODE
```

Lệnh tạo thư mục riêng dưới `data/psca-clean-runs/`. Sao chép đường dẫn từ dòng “Thư mục kết quả” cho bước 4. Với hai bản phát hành trên, đối chiếu kết quả với bảng dưới đây.

| Bộ | Tài liệu | Câu đã đối chiếu | Đủ nguồn | Thiếu nguồn | Lỗi |
| --- | ---: | ---: | ---: | ---: | ---: |
| HotpotQA | 5.000 | 50 | 32/50 (64%) | 18 | 0 |
| MultiHop-RAG | 609 | 50 | 19/50 (38%) | 31 | 0 |

Mỗi bộ tạo bốn tệp theo hậu tố. `-clean.json` lưu dữ liệu sạch, `-ket-qua.jsonl` lưu kết quả từng câu, `-bao-cao.json` dùng để mở trên web và `-trace.json` lưu dấu kiểm của ba tệp kia.

## 4. Đối soát một lượt cụ thể

Có thể dùng lại lượt BM25 đã tạo từ bản vá 2.3. Thay `MA_LUOT` bằng mã thư mục của lượt cần kiểm tra.

```powershell
$RunDir = '.\data\psca-clean-runs\MA_LUOT'
& $Py -X utf8 -B -m psca_clean.v7_trace "$RunDir\hotpotqa-trace.json" "$RunDir\multihop_rag-trace.json"
& $Py -X utf8 -B -m psca_clean.verify_report_v7 "$DataDir" "$RunDir\hotpotqa-trace.json" "$RunDir\multihop_rag-trace.json"
$LASTEXITCODE
```

Lệnh đầu kiểm tra tệp theo trace. Lệnh sau kiểm tra thêm dữ liệu gốc, mã câu, tài liệu truy hồi, kết quả từng câu, điểm CSV nếu có và bảng tổng hợp. “KHỚP” phản ánh tính nhất quán của các tệp. Xem riêng số lỗi và số câu đã chấm. Dấu kiểm không xác thực người tạo tệp hay tính đúng đắn ngữ nghĩa của câu trả lời. Giữ nguyên báo cáo gốc khi lưu bản chỉnh điểm. Với lượt chạy tiếp, cần giữ cả báo cáo cha để đối chiếu lịch sử.

## 5. Đọc báo cáo trên giao diện

```powershell
& $Py -X utf8 -B .\clean_web.py --port 8767 --v7-dir "$DataDir"
```

Mở [KMAI](http://127.0.0.1:8767), chọn **Mở báo cáo KMAI** rồi chọn hai tệp kết thúc bằng `-bao-cao.json`. Cảnh báo khác bộ dữ liệu là phù hợp khi mở cả hai. Để so sánh các phương pháp, chọn cùng bộ, phiên bản và tập câu. Khi so sánh độ chính xác, kiểm tra thêm mô hình, cách chấm và tập câu đã chấm.

- **Đủ nguồn** tính số câu tìm đủ tài liệu tham chiếu trên số câu đã đối chiếu. Câu chưa ánh xạ đủ nguồn được theo dõi riêng.
- **Đúng / đã chấm** chỉ tính trên câu có điểm. BM25 chỉ truy hồi nên “Chưa chấm” là kết quả dự kiến.
- **PRR nghiêm ngặt ở Mục 7.2** kiểm tra nội dung và nguồn theo từng khẳng định. Ở Mục 7.5, **ANY_ONE** tính tỷ lệ câu trả lời trích ít nhất một tài liệu chuẩn và **ALL_REQUIRED** tính tỷ lệ câu trả lời trích đủ tất cả tài liệu chuẩn. Hai tỷ lệ dùng cùng mẫu số là 100 truy vấn mục tiêu. Xem [quy tắc và ví dụ](../psca_clean/SECTION5-PRR.md).

## 6. Đối chứng bổ sung với mô hình cục bộ

Xem [WEB-V7.md](../psca_clean/WEB-V7.md) để kiểm tra Ollama và môi trường GraphRAG trước khi chạy. Dense và Hybrid sử dụng `nomic-embed-text`. Hybrid hợp nhất thứ hạng cấp tài liệu bằng RRF với hằng số 60. GraphRAG Local 3.3.0 dùng đoạn 1.200 token, chồng lấn 100, `o200k_base`, `community_level = 2`, `use_lcc = false` và ngân sách ngữ cảnh mặc định. Không áp dụng trần Top 5 của nhánh phẳng cho Local.

Ghi riêng tên mô hình, phiên bản Ollama, GPU, VRAM, thời gian chạy và mọi thay đổi cấu hình khi công bố lượt bổ sung. Lưu cả thông tin chỉ mục cho GraphRAG. Không suy ra kết quả mô hình thật từ bài kiểm thử dùng mô hình giả lập. Không đóng gói khóa API, `.env` hoặc dữ liệu chưa được phép chia sẻ.

## 7. Dữ liệu đầu vào và minh chứng của bài báo

| Hạng mục | Phạm vi tái lập |
| --- | --- |
| HotpotQA v7 và MultiHop-RAG v7 | Hai tệp gốc trên Drive được dẫn trong [README](../README.md). Tên tệp và SHA-256 của cả hai đã được đối chiếu với danh mục hồ sơ hội đồng. Khi tải về, kiểm tra lại theo mục 2 của tài liệu này. |
| Kiểm định LSR | Có thể tính lại độ đồng thuận và hệ số Cohen’s κ trên 30 cặp nhãn đã ẩn danh từ [gói kiểm định Mục 5](../experiments/section5_validation/). |
| Hình 1 | Chưa xác nhận được bộ phiếu chấm công khai và các số đếm `P`, `N`, `u` theo từng hệ và từng tầng. Cần các minh chứng này để tính lại PRR, độ phủ và khoảng cận. |
| Bảng 8–14 | Hồ sơ hội đồng lưu đầu ra truy vấn, kết quả chấm và phiếu đối soát cho nhiều lượt thực nghiệm. Danh mục đối chiếu tệp với từng bảng và phạm vi công bố vẫn đang được xác nhận. Bản phát hành trên GitHub chưa kèm đầy đủ các minh chứng này. |
| `scores.csv` | Bản phát hành chưa kèm điểm perplexity theo từng tài liệu. Cần tệp điểm gốc để tính lại ngưỡng và đối chiếu các trường hợp đổi trạng thái. |
