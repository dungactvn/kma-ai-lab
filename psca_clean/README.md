# Thực nghiệm sạch và đánh giá Mục 5

Bắt đầu từ [hướng dẫn cài đặt và chạy web](../README.md). Thư mục này chứa hai bộ dữ liệu sạch, mã thực nghiệm và hai [báo cáo mẫu](reports/). Các chỉ mục GraphRAG cần được dựng riêng.

## Chọn dữ liệu

- [Mẫu 5 câu](PSCA-S4-du-lieu-mau.json) là mặc định của `pilot.py`. Trên web, BM25 lấy tối đa 2 tài liệu cho mỗi câu.
- [MultiHop-RAG sạch](psca-ds-v2.1.0-multihop-rag-clean.json) gồm 82 tài liệu và 25 câu. Trên web, BM25 lấy tối đa 5 tài liệu cho mỗi câu. Bộ chấm và quy trình đối chứng sử dụng mã của chính bộ dữ liệu này.

Trường `paper_datasets` trong [psca_clean_config.json](../psca_clean_config.json) ghi hai mã dữ liệu theo Bảng 4 của bài báo, gồm HotpotQA (`psca-ds-v2.2.0`) và MultiHop-RAG (`psca-multihop-rag-150-v1`). Không đổi tên tệp 25 câu để thay cho một trong hai gói đó.

## Chạy và đọc kết quả

- [SECTION5-RUN.md](SECTION5-RUN.md) mô tả cách chuẩn bị dữ liệu, kiểm tra cấu hình và chạy đối chứng. Chạy các lệnh từ thư mục gốc của kho.
- [SECTION5-PRR.md](SECTION5-PRR.md) mô tả phạm vi chấm, nguồn tham chiếu và cách tính PRR.
- Báo cáo web mới nằm trong `data/psca-clean-runs/<mã-lượt>/` tính từ thư mục gốc. Giữ báo cáo và nhật ký của từng lượt cùng nhau để có thể kiểm tra lại.

## Môi trường tùy chọn

BM25 chỉ cần Python. RAG phẳng lai dùng Ollama và `nomic-embed-text`. Các cấu hình đồ thị đã dùng GraphRAG 3.3.0, LightRAG 1.5.8 và HippoRAG 2.0.0a5 (commit `1438aba`). Tên mô hình Qwen trong Ollama là `psca-qwen25-7b`. Riêng HippoRAG với Mistral dùng `psca-mistral-7b`.

Xem hàm `interpreter()` trong [psca_clean_web.py](../psca_clean_web.py) để xác định môi trường Python cho từng cấu hình trước khi chạy. Các môi trường đồ thị độc lập với môi trường tối thiểu dùng để thử BM25.
