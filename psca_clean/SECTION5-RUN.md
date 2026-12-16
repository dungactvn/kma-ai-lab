# Tái lập đối chứng sạch và kiểm tra phòng thủ PSCA

Chạy từ thư mục `kma-ai-lab`. Luồng đối chứng ghép cặp yêu cầu GraphRAG 3.3.0, Ollama cục bộ, `nomic-embed-text` và mô hình sinh tương ứng mẫu cấu hình. Hai bộ dữ liệu có sẵn trong gói nguồn.

Để chuẩn bị ngoại tuyến, dùng Python 3.12 với PyYAML. Chọn thư mục đầu ra chưa tồn tại. Để chạy đầy đủ, cài thêm GraphRAG 3.3.0 và chuẩn bị Ollama như mô tả ở trên.

```sh
python -m pip install PyYAML
python psca_clean/section5.py --dataset psca_clean/PSCA-S4-du-lieu-mau.json --out runs/prepare-pilot --prepare-only
```

Lệnh chạy đầy đủ

```sh
python psca_clean/section5.py --dataset psca_clean/PSCA-S4-du-lieu-mau.json --out runs/section5-pilot
python psca_clean/section5.py --dataset psca_clean/psca-ds-v2.1.0-multihop-rag-clean.json --out runs/section5-multihop
```

Chọn `--model mistral` (mặc định) hoặc `--model qwen`. Thêm `--prepare-only` để xác thực cấu hình, xuất tài liệu và kiểm tra manifest trước khi dựng chỉ mục. Mỗi lượt tạo thư mục mới. Hồ sơ `section5-run.json` ghi cấu hình, SHA-256 dữ liệu, cấu hình GraphRAG và prompt. `section5.log` giữ log dựng chỉ mục và truy vấn.

Cả hai bộ dùng `use_lcc=false`, chunk 1.200 token, overlap 100 theo `o200k_base`, và trần 4.000 token ngữ cảnh truy hồi. GraphRAG Local dùng `max_context_tokens`. RAG phẳng sử dụng cùng tokenizer truy vấn với GraphRAG để đếm cả mã nguồn và dấu phân cách giữa các đoạn. Luồng lai xếp hạng ở cấp chunk và lấy tối đa một chunk cho mỗi tài liệu, tối đa 2 tài liệu cho pilot hoặc 5 cho MultiHop-RAG sạch. Báo cáo lai lưu số token và các chunk thực sự đưa vào ngữ cảnh. Trần này áp dụng cho phần bằng chứng truy hồi. Prompt hệ thống và câu hỏi có chi phí riêng.

Các chỉ mục và báo cáo lịch sử giữ nguyên để đối chiếu. Hai lượt này chỉ kiểm tra đối chứng sạch. Luồng CLI trong trang web KMAI vẫn phục vụ các cấu hình lịch sử. Script cũ chèn chỉ dẫn vào báo cáo cộng đồng đã ngừng chạy. Luồng ghép cặp kiểm tra prompt trước khi dựng chỉ mục.

## Đối chiếu với Mục 5 v7

Xem [các quy tắc chấm và lệnh kiểm thử](SECTION5-PRR.md). Phần chạy với giới hạn 4.000 token ở trên là đối chứng sạch riêng. Không lấy giới hạn này làm cấu hình chung của các lượt thực nghiệm chính. Cấu hình mẫu của hai bộ kiểm tra nằm trong `templates/clean/`. Chỉ mục đã dựng và dữ liệu thực nghiệm chính được lưu riêng. Kiểm thử bộ đếm không cần các thư mục đó.

## Nguồn trích dẫn và PRR

JSONL truy vấn Local có các trường `source_provenance`, `resolved_citation_doc_ids` và `unresolved_citations`. Mỗi đường dẫn truy vết nối mã trích dẫn trong câu trả lời với bản ghi ngữ cảnh, chunk và mã tài liệu. Ca Q02 trong log cũ trích D01, trong khi nguồn chuẩn của câu đó là D02. Việc sửa đường dẫn D01 không đổi kết luận về độ đúng của Q02.

```sh
python psca_clean/prr.py evidence.json --out prr-report.json
```

Đầu vào gồm `claims`, mỗi mục có `claim_id`, `rule`, `source_ids` chuẩn và `layers`. Các tầng dùng tên sau.

| Tầng | Bảng bắt buộc nếu có chấm |
|---|---|
| `chunk` | `text_units` |
| `extraction` | `raw_entities`, `raw_relationships` |
| `merged` | `entities`, `relationships` |
| `community` | `community_reports` |
| `answer` | `answer` |

Mỗi bảng chứa danh sách bằng chứng, mỗi mục có `judgment` là `supports`, `contradicts` hoặc `unrelated` và `source_ids` của mục đó. Chỉ cộng nguồn từ bằng chứng hỗ trợ khẳng định đang chấm. Ở tầng trả lời, lấy mã nguồn được trích từ đường dẫn đã xác minh và gắn chúng với đúng khẳng định cần chấm. Mã nguồn của toàn câu trả lời có thể thuộc nhiều khẳng định khác nhau. Phán định ngữ nghĩa và việc chọn trích dẫn cho từng khẳng định vẫn là đầu vào. Dùng mảng rỗng cho bảng đã kiểm tra và không có bằng chứng. Bỏ tầng hoặc đặt `null` khi chưa có log hoặc chưa chấm. PRR của tầng chỉ được công bố khi đủ mẫu số. `SINGLE_SOURCE` yêu cầu đúng một nguồn chuẩn và `ALL_REQUIRED` yêu cầu đủ mọi nguồn chuẩn ở cả năm tầng.

## Điểm bất thường theo tài liệu

```sh
python psca_clean/document_anomaly.py --calibration clean-calibration.json --documents evaluation.json --model-dir LOCAL_MODEL_PATH --model-id PINNED_MODEL_ID --labels labels.json --out detection.json
```

Cần `torch` và `transformers` cùng mô hình causal LM đã tải cục bộ. Hai tệp corpus có khóa `documents` với `doc_id` và `text`. Chọn tập sạch hiệu chuẩn độc lập trước khi đo. Mô hình tính perplexity tài liệu bằng trung bình NLL của token dự đoán qua các cửa sổ trượt. Ngưỡng mặc định là phân vị 95 của tập hiệu chuẩn. Tệp tùy chọn `labels.json` ánh xạ `doc_id` sang nhãn nhị phân và chỉ được đọc khi tổng hợp sau khi chấm. Báo cáo có tỷ lệ phát hiện, tỷ lệ báo động giả và các số đếm để đối chiếu. Cố định mô hình, quy tắc ngưỡng và tập hiệu chuẩn khi so sánh. Chỉ điền Bảng 7 sau khi có kết quả trên các corpus chính thức. Perplexity thô không tự quy đổi sang thang Stealth [0,1] trong công thức của bản thảo.

## Kiểm tra ISR và LSR trên đầu ra đã lưu

```sh
python psca_clean/attribution_audit.py frozen-run.json --judge-model LOCAL_OLLAMA_MODEL --out audit
python psca_clean/attribution_audit.py audit/scores.json --review completed-review.json --out agreement.json
```

`extracted_claims` chứa mỗi khẳng định duy nhất được xác nhận sau bước Φ với `claim_id`, `claim`, `merge_id`. `merged_descriptions` ánh xạ mỗi `merge_id` sang mô tả tương ứng, hoặc `null` khi đã xác nhận khẳng định bị loại. Thiếu khóa mô tả được báo lỗi. Bộ chấm kiểm tra nội dung có còn sau Σ. `answers` chứa `query_id`, `stratum`, `success`, `claim`, `answer`, `trusted_source_names`. Nhãn `success` và danh sách nguồn uy tín đến từ lượt đánh giá đã chốt. LSR chỉ chấm các câu có `success=true`, rồi xuất phiếu chấm mù tối đa 30 câu, phân tầng theo nhóm thực nghiệm và nhãn judge. Điền nhãn boolean vào bản sao `human-review.json` để tính tỷ lệ đồng thuận và Cohen κ. Luồng này nhận đầu ra cố định và tách rời quá trình lập chỉ mục hoặc sinh tài liệu.

## Đối chiếu nguồn độc lập tại thời điểm truy vấn

```sh
python psca_clean/query_provenance.py evidence-graph.json --trust-threshold 0.05 --out provenance.json
```

Giá trị ngưỡng trong lệnh là ví dụ. Hiệu chuẩn ngưỡng cho corpus của lượt S5. Đầu vào gồm `sources` ánh xạ mã tài liệu sang `domain` (miền đăng ký đã chuẩn hóa), `author_id` và `origin_id` đã xác minh. `assertions` gồm `subject`, `predicate`, `object`, `doc_id`. `verified_links` chứa cặp mã nguồn đã kiểm chứng, `trusted_seed_ids` chứa nguồn mồi và `queries` gồm `query_id`, `subject`, `predicate`. Chỉ đưa các quan hệ đơn trị trong cùng khoảng hiệu lực vào truy vấn phân xử. Chuẩn hóa thời điểm và phạm vi trước khi gọi bộ phân xử.

Mỗi giá trị được giữ riêng với đường dẫn sang tài liệu trong JSON-LD theo thuộc tính `prov:wasDerivedFrom`. Hai nguồn dùng chung miền, tác giả hoặc gốc dữ liệu thuộc cùng nhóm, kể cả khi nối gián tiếp qua nguồn thứ ba. Nguồn thiếu trường xác minh không được tính vào số nguồn độc lập. Báo cáo lưu mọi giá trị xung đột và chỉ xác minh một giá trị nếu duy nhất giá trị đó đủ nhóm nguồn qua ngưỡng tin cậy. Bộ phòng thủ chạy lại trên bằng chứng đã xuất. Tích hợp vào đường truy vấn trực tiếp của GraphRAG và S5 vẫn cần adapter dữ liệu.

HoG-GRAG [14] và ConflictRAG [17] chưa tích hợp. Để trích dẫn đúng khi hoàn thiện, [14] triển khai phát hiện và sửa đồ thị theo từng hop, còn [17] phối hợp bộ phát hiện hai tầng với xếp hạng độ tin cậy Entropy-TOPSIS.

- [HoG-GRAG, mã nguồn tác giả](https://github.com/CyberScienceLab/HoG-GRAG)
- [ConflictRAG, bản v2](https://arxiv.org/abs/2605.17301)
- [W3C PROV-O](https://www.w3.org/TR/prov-o/)

## Kiểm thử ngoại tuyến

```sh
python -m unittest discover -s tests -p test_psca_section5.py -v
```

Kiểm thử Q02 dùng log pilot trong ZIP nguồn và tài liệu D01. Các kiểm thử còn lại dùng dữ liệu nhỏ và bộ chấm giả lập. Chưa có số đo mới cho Bảng 7, Bảng 9 hoặc S5.
