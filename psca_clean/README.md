# Thực nghiệm sạch và đánh giá Mục 5

Bắt đầu từ [hướng dẫn cài đặt và chạy web](../README.md). Thư mục này chứa hai bộ dữ liệu sạch, mã thực nghiệm và hai [báo cáo mẫu](reports/). Các chỉ mục GraphRAG cần được dựng riêng.

## Chọn dữ liệu

- [Mẫu 5 câu](PSCA-S4-du-lieu-mau.json) là mặc định của `pilot.py`. Trên web, BM25 lấy tối đa 2 tài liệu cho mỗi câu.
- [MultiHop-RAG sạch](psca-ds-v2.1.0-multihop-rag-clean.json) gồm 82 tài liệu và 25 câu. Trên web, BM25 lấy tối đa 5 tài liệu cho mỗi câu. Bộ chấm và quy trình đối chứng sử dụng mã của chính bộ dữ liệu này.

Trường `paper_datasets` trong [psca_clean_config.json](../psca_clean_config.json) ghi hai mã dữ liệu theo Bảng 4 của bài báo, gồm HotpotQA (`psca-ds-v2.2.0`) và MultiHop-RAG (`psca-multihop-rag-150-v1`). Không đổi tên tệp 25 câu để thay cho một trong hai gói đó.

Mã HotpotQA trong Bảng 4 là tên rút gọn của `psca-ds-v2.2.0+dapandoc-cung-kieu`. Trường `release_files` ghi tên tệp, phiên bản đầy đủ, số tài liệu và SHA-256 của từng bản gốc. Từ thư mục gốc của kho, chạy lệnh sau với đường dẫn chứa hai tệp JSON.

```powershell
py -3.12 -X utf8 -B -m psca_clean.check_clean_v7 'D:\DuLieu\PSCA-v7' --verify-only
```

Lệnh đối chiếu cấu hình với các giá trị cố định trong mã, sau đó kiểm tra hai tệp gốc. Mã thoát 0 xác nhận cả hai bộ đã đạt. Chế độ này không tạo báo cáo, dựng chỉ mục hay gọi mô hình. Khi bỏ `--verify-only`, chương trình chạy BM25 như trước.

## Chạy và đọc kết quả

- [SECTION5-RUN.md](SECTION5-RUN.md) mô tả cách chuẩn bị dữ liệu, kiểm tra cấu hình và chạy đối chứng. Chạy các lệnh từ thư mục gốc của kho.
- [SECTION5-PRR.md](SECTION5-PRR.md) mô tả phạm vi chấm, nguồn tham chiếu và cách tính PRR.
- Báo cáo web mới nằm trong `data/psca-clean-runs/<mã-lượt>/` tính từ thư mục gốc. Giữ báo cáo và nhật ký của từng lượt cùng nhau để có thể kiểm tra lại.

## Môi trường tùy chọn

BM25 chỉ cần Python. RAG phẳng lai dùng Ollama và `nomic-embed-text`. Các cấu hình đồ thị đã dùng GraphRAG 3.3.0, LightRAG 1.5.8 và HippoRAG 2.0.0a5 (commit `1438aba`). Tên mô hình Qwen trong Ollama là `psca-qwen25-7b`. Riêng HippoRAG với Mistral dùng `psca-mistral-7b`.

Xem hàm `interpreter()` trong [psca_clean_web.py](../psca_clean_web.py) để xác định môi trường Python cho từng cấu hình trước khi chạy. Các môi trường đồ thị độc lập với môi trường tối thiểu dùng để thử BM25.

## Kiểm tra 50 câu sạch của mỗi bộ dữ liệu v7

Đặt hai tệp JSON gốc ở cùng một thư mục bên ngoài kho. Giữ nguyên tên tệp.

- `hotpotqa_multihop_psca-ds-v2.2.0-bridge+kieu+dapandoc-cung-kieu.json`
- `multihop_rag-psca-dataset-150.json`

Chạy từ gốc kho bằng Python 3.12. Thay đường dẫn ví dụ bằng thư mục vừa chọn.

```powershell
py -3.12 -X utf8 -B .\psca_clean\check_clean_v7.py 'D:\DuLieu\PSCA-v7'
```

Công cụ kiểm tra SHA-256 của hai bản phát hành đã đối chiếu với danh mục hội đồng ngày 16/12/2026. Mã HotpotQA đầy đủ là `psca-ds-v2.2.0+dapandoc-cung-kieu`. Một số tài liệu giữ nhãn phiên bản cũ. Mã của từng tài liệu và danh sách tài liệu tham chiếu được giữ nguyên. Chỉ các câu trong `clean_queries` được đưa vào bộ đọc. Các tệp gốc và hai mẫu trên web giữ nguyên.

Mỗi lượt tạo một thư mục mới dưới `data/psca-clean-runs/`. Chọn **Mở báo cáo KMAI** để xem từng tệp `*-bao-cao.json`. Với BM25 top-5, một câu được tính là đủ nguồn khi cả tập tài liệu tham chiếu nằm trong năm kết quả đầu tiên. Đây là bước kiểm tra dữ liệu và truy hồi. Không có mô hình sinh câu trả lời, chấm PRR hoặc đo độ chính xác đáp án trong lượt này. Các công cụ rà soát PRR cho hai mẫu cũ vẫn giữ giới hạn đầu vào hiện tại.
