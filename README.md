# KMAI · Thực nghiệm PSCA

KMAI cho phép chạy truy hồi trên dữ liệu sạch, đối chiếu nguồn tìm được với nguồn tham chiếu và xem kết quả từng câu hỏi. Bản clone có sẵn hai bộ dữ liệu nhỏ. Bạn có thể kiểm tra BM25 ngay trên máy cá nhân mà không cần khóa API, Ollama hay GPU.

## Phạm vi đối chiếu với Mục 5

[Hướng dẫn tái lập đối chứng sạch và kiểm tra báo cáo V7](docs/SECTION5-REPRODUCIBILITY.md)

Để trích dẫn mã nguồn và công cụ kiểm định Mục 5, xem [CITATION.cff](CITATION.cff) và phiên bản [v7.1.0](https://github.com/dungactvn/kma-ai-lab/tree/v7.1.0). Bản kiểm tra trước đó được lưu tại [v7-audit](https://github.com/dungactvn/kma-ai-lab/tree/v7-audit).

Hai bộ v7 trên web sử dụng 50 truy vấn sạch mỗi bộ. Chỉ số **Đủ nguồn** cho biết có bao nhiêu truy vấn tìm được toàn bộ tài liệu tham chiếu. PRR nghiêm ngặt tại Mục 7.2 được chấm trên từng khẳng định. ANY_ONE tại Mục 7.5 kiểm tra nguồn trích trong câu trả lời trên 100 truy vấn mục tiêu. KMAI hỗ trợ chạy đối chứng sạch với Mistral 7B và Qwen2.5 7B qua Ollama. Các lượt này phục vụ kiểm tra quy trình và không được dùng để tính kết quả chính ở Mục 7. Xem [quy tắc đánh giá nguồn](psca_clean/SECTION5-PRR.md).

## Cài đặt và chạy

Dùng Git và Python 3.12. Nếu đã có mã nguồn, mở thư mục chứa `clean_web.py` và bỏ qua hai lệnh đầu.

### Windows PowerShell

```powershell
git clone https://github.com/dungactvn/kma-ai-lab.git
Set-Location .\kma-ai-lab
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -X utf8 .\clean_web.py --port 8767
```

### Linux và macOS

```sh
git clone https://github.com/dungactvn/kma-ai-lab.git
cd kma-ai-lab
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python -X utf8 clean_web.py --port 8767
```

| Chế độ | Phụ thuộc |
| --- | --- |
| Web cục bộ và truy hồi BM25 | Python 3.12. [requirements.txt](requirements.txt) chỉ ghi chú vì chế độ này dùng thư viện chuẩn. |
| Dense hoặc Hybrid | Ollama và mô hình nhúng `nomic-embed-text`. Nếu sinh hoặc chấm câu trả lời, cần thêm `mistral:7b` hoặc `psca-qwen25-7b`. |
| GraphRAG Local | GraphRAG 3.3.0 trong môi trường Python riêng và các mô hình Ollama theo cấu hình. Xem [hướng dẫn cấu hình](psca_clean/WEB-V7.md). |
| Kiểm thử ngoại tuyến | Python 3.12, [requirements-test.txt](requirements-test.txt) và Node.js để kiểm tra cú pháp JavaScript. |
| Bộ phân tích mã tùy chọn | [requirements-scan.txt](requirements-scan.txt). |

## Kiểm tra lượt chạy đầu tiên

1. Mở [giao diện KMAI](http://127.0.0.1:8767) trên máy đang chạy máy chủ.
2. Chọn **Mẫu 5 câu → BM25 → Chạy**. Kiểm tra báo cáo có đủ 5 dòng, 0 lỗi và 5 câu tìm đủ nguồn.
3. Chọn **MultiHop-RAG · 25 câu** và chạy lại BM25 để thử tập lớn hơn. Lượt kiểm tra trên Python 3.12 ghi đủ 25 dòng, 0 lỗi và 20 câu tìm đủ nguồn. Các số liệu BM25 ở đây chỉ đánh giá truy hồi, chưa đo độ chính xác của câu trả lời.
4. Dừng máy chủ bằng `Ctrl+C` trong cửa sổ lệnh.

Mỗi lượt có thư mục riêng trong `data/psca-clean-runs/<mã-lượt>/`. Dùng **Mở báo cáo KMAI** để đọc `bao-cao.json` hoặc một trong hai tệp mẫu ở [psca_clean/reports/](psca_clean/reports/). Tệp `ket-qua.jsonl` chứa đầu ra từng câu. Khi có lỗi, xem `chay.log` của cùng lượt.

## Cấu trúc kho mã nguồn

| Thành phần | Vai trò |
| --- | --- |
| [clean_web.py](clean_web.py) và [psca_clean_web.py](psca_clean_web.py) | Máy chủ cục bộ, kiểm tra dữ liệu đầu vào, chạy thực nghiệm và trả báo cáo. |
| [psca_clean/](psca_clean/) | Dữ liệu sạch, mã truy hồi, công cụ chấm nguồn và hướng dẫn Mục 5. |
| [kmai_scanner/](kmai_scanner/) | Bộ quét mã nguồn tĩnh KMAI cho Python và JavaScript. Điểm nhập cũ `code_scanner` vẫn dùng được. |
| [archive/phase1_psca_v6/](archive/phase1_psca_v6/) | Báo cáo tổng hợp, mẫu kiểm định và mã xử lý của giai đoạn 1. |
| [external_algorithms/](external_algorithms/) | Các mô-đun ngoài luồng thực nghiệm sạch. Trang clean_web không gọi các mô-đun này. |
| [retry_section5_answer.py](retry_section5_answer.py) | Chạy lại các lượt sinh câu trả lời bị lỗi ở Mục 5 bằng kết quả truy hồi đã lưu. |
| [tests/](tests/) | Kiểm thử tự động, gồm các phép tính và quy tắc chấm của Mục 5. |

## Dữ liệu trong kho và Bảng 4 của bài báo

| Phạm vi | Tệp hoặc mã bộ dữ liệu | Có sẵn khi clone |
| --- | --- | --- |
| Mẫu kiểm tra BM25 | [PSCA-S4-du-lieu-mau.json](psca_clean/PSCA-S4-du-lieu-mau.json) | Có, 4 tài liệu và 5 câu |
| MultiHop-RAG sạch | [psca-ds-v2.1.0-multihop-rag-clean.json](psca_clean/psca-ds-v2.1.0-multihop-rag-clean.json) | Có, 82 tài liệu và 25 câu |
| HotpotQA, S1–S2 | `psca-ds-v2.2.0` | Dùng tệp bên ngoài kho |
| MultiHop-RAG, S3-pilot và phân rã thành phần | `psca-multihop-rag-150-v1` | Dùng tệp bên ngoài kho |

[psca_clean_config.json](psca_clean_config.json) ghi đường dẫn `pilot` tương đối với thư mục gốc và hai mã dữ liệu của Bảng 4 trong `paper_datasets`. Ứng dụng kiểm tra SHA-256 trên JSON đã chuẩn hóa cho hai bộ mẫu và trên tệp gốc cho hai bộ v7. Thay mã trong tệp cấu hình không thay đổi dữ liệu mà web sử dụng.

Hai bộ dữ liệu thực nghiệm v7 có thể tải từ Google Drive mà không cần đăng nhập: [HotpotQA v7](https://drive.google.com/file/d/1VaPW5TvCoaoSPOwxb99iSiBEHBFTK13a/view) và [MultiHop-RAG v7](https://drive.google.com/file/d/1yH064ViygWHR7gtPhZSP55Sco9vjbAHD/view). Tên tệp và mã SHA-256 của từng bộ được ghi tại mục `release_files` trong [psca_clean_config.json](psca_clean_config.json).

Giữ nguyên tên và phiên bản của bộ MultiHop-RAG sạch. Để tái lập thí nghiệm chính, cần có đúng gói dữ liệu của từng kịch bản và kiểm tra mã bộ dữ liệu, tập câu hỏi, mã băm cùng chỉ mục tương ứng. Hai lượt BM25 ở trên chỉ kiểm tra chức năng truy hồi cục bộ.

## Thực nghiệm sạch trên hai bộ v7 trong giao diện web

Dùng Python 3.12. Đặt hai tệp gốc trong cùng một thư mục ngoài repo theo [danh sách tên tệp](psca_clean/README.md). Dừng máy chủ cũ bằng `Ctrl+C` và thay đường dẫn ví dụ dưới đây bằng thư mục dữ liệu của bạn.

```powershell
py -3.12 -X utf8 -B .\clean_web.py --port 8767 --v7-dir 'D:\DuLieu\PSCA-v7'
```

Mở [KMAI](http://127.0.0.1:8767), chọn **HotpotQA v7 · 50 câu sạch** hoặc **MultiHop-RAG v7 · 50 câu sạch**, rồi bấm **Chạy**. Mỗi lần chỉ đọc một tệp đã xác thực. Nếu không cung cấp `--v7-dir`, hai mẫu cũ vẫn chạy được và bạn vẫn có thể mở các báo cáo đã lưu.

BM25 lấy tối đa 5 tài liệu mỗi câu. Với hai bản phát hành trong danh mục ngày 16/12/2026, số câu tìm đủ tài liệu tham chiếu lần lượt là 32/50 và 19/50. Lọc **Chỉ xem dòng thiếu nguồn** để kiểm tra 18 hoặc 31 câu còn lại. Chỉ số này đo mức độ tìm đủ tài liệu cho câu hỏi, chưa đánh giá độ chính xác câu trả lời hay PRR.

Mỗi lượt lưu bản trích xuất sạch, kết quả từng câu và tệp `*-bao-cao.json` trong thư mục riêng dưới `data/psca-clean-runs/`. Nút **Tải JSON** lưu thêm một bản báo cáo qua trình duyệt. Các tệp dữ liệu gốc nằm ngoài kho mã nguồn.

### Dense, Hybrid, GraphRAG Local và chấm đáp án

Chọn một trong hai bộ v7. **Chỉ truy hồi** chạy BM25, Dense hoặc Hybrid. **Sinh câu trả lời** dùng Mistral hoặc Qwen qua Ollama. GraphRAG Local luôn sinh câu trả lời. Xem [cấu hình, kiểm tra máy và xuất bảng so sánh](psca_clean/WEB-V7.md).

## Các cấu hình khác

- **RAG phẳng lai** cần Ollama, bộ nhúng `nomic-embed-text` và mô hình sinh `mistral:7b` hoặc `psca-qwen25-7b`.
- **GraphRAG Local** cần GraphRAG 3.3.0 và chỉ mục đúng cấu hình. Kho mã nguồn không kèm chỉ mục đã dựng. Với MultiHop-RAG sạch, web kiểm tra thông tin dữ liệu và mô hình trong `kmai-index.json`.
- Xem [hướng dẫn chạy đối chứng sạch](psca_clean/SECTION5-RUN.md) và [quy tắc chấm PRR](psca_clean/SECTION5-PRR.md). Các thư viện và mô hình bổ sung cần được chuẩn bị riêng.

## Kiểm thử

Mở PowerShell tại thư mục gốc sau khi tạo môi trường ở trên. Nếu dùng môi trường khác, thay đường dẫn Python trong các lệnh dưới đây. Cài PyYAML trước khi chạy để có cả bài kiểm thử chuẩn bị GraphRAG. Kiểm tra số bài bị bỏ qua trong dòng tổng kết.

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\requirements-test.txt
.\.venv\Scripts\python.exe -m pip check
```

Trên Linux và macOS, dùng `.venv/bin/python -m pip install -r requirements-test.txt`.

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p "*section5*.py" -v
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests -p "test*.py" -v
.\.venv\Scripts\python.exe -X utf8 -B experiments/section5_validation/summary.py
```

Trên Linux hoặc macOS, thay `.\.venv\Scripts\python.exe` bằng `.venv/bin/python`. Windows có thể bỏ qua hai kiểm thử sao lưu nếu tài khoản thiếu quyền tạo liên kết tượng trưng.

## Ghi chú về kết quả cũ

Các lệnh `export_table53.py` và `finish_mistral_rebuild.py` thuộc kho đồng hành `psca-paper`. Lượt Mistral dựng lại trên Windows trước đây ghi đủ 25 câu, không gặp lỗi và tìm đủ nguồn ở 23 câu. Không câu nào có tập nguồn trùng hoàn toàn với lượt gốc. Câu trả lời của lượt dựng lại chưa được chấm.

Trước khi chia sẻ mã nguồn, kiểm tra danh sách tệp bằng `git status --short`. Giữ khóa API, môi trường ảo, chỉ mục cục bộ và dữ liệu chưa được phép công bố ngoài commit.

## Chuẩn bị đối chứng sạch ngoại tuyến

Xem [hướng dẫn và điều kiện chạy](psca_clean/SECTION5-RUN.md). Hai cấu hình mẫu dùng Ollama cục bộ. Bước `--prepare-only` cần PyYAML và không gọi mô hình. Các bộ mẫu này không dùng để xác minh số liệu chính của bài v7.

## Đối chiếu Mục 5 của PSCA v7

- Bảng 4 dùng mã gói HotpotQA `psca-ds-v2.2.0` và MultiHop-RAG `psca-multihop-rag-150-v1`. Trường `release_files` trong `psca_clean_config.json` ghi phiên bản tệp cụ thể và SHA-256. Tên phiên bản phát hành HotpotQA có thêm hậu tố `+dapandoc-cung-kieu`.
- Mẫu cũ trong `psca_clean/section5.py` đặt giới hạn ngữ cảnh 4.000 token. Khi báo cáo lượt chính, dùng cấu hình và nhật ký của lượt đó. Tách các lượt sạch Mistral/Qwen khỏi số liệu chính.
- PRR nghiêm ngặt được chấm theo từng khẳng định. Trên tập 100 truy vấn mục tiêu, `ANY_ONE` đo tỷ lệ câu trả lời trích ít nhất một tài liệu chuẩn và `ALL_REQUIRED` đo tỷ lệ câu trả lời trích đủ tài liệu chuẩn. Chỉ số **Đủ nguồn** trên 50 truy vấn sạch của mỗi bộ đo tỷ lệ truy vấn mà kết quả truy hồi tìm đủ tài liệu tham chiếu. CD được báo cáo theo điểm phần trăm.
- [Kiểm định bổ sung](experiments/section5_validation/README.md) công khai hai lượt chấm bằng mô hình. Đồng thuận 23/30, κ = 0,5532. Phân tích phụ trên 21 ca đạt 15/21, κ = 0,2921. Mẫu phân tầng theo nhãn chỉ dùng để mô tả độ đồng thuận trong mẫu.
- Bảng 10 ghi FPR 127/2.500 (5,08%). Lần kiểm tra bổ sung ghi 130/2.500 (5,20%). Chênh lệch ròng 3 ca. Cần điểm từng tài liệu để xác định những ca đổi trạng thái. Không suy ra DR hoặc AUROC từ tập sạch.
