# KMAI · Thực nghiệm sạch

Ứng dụng web cục bộ đi kèm bài báo PSCA. Ứng dụng chạy truy hồi trên dữ liệu sạch và hiển thị nguồn tham chiếu, nguồn truy hồi và câu trả lời theo từng câu hỏi. Bộ mẫu 5 câu được lưu trong repo.

## Chạy từ bản clone

Trên Windows, mở PowerShell tại thư mục chứa `clean_web.py` và chạy:

```powershell
py -3.12 -X utf8 .\clean_web.py --port 8767
```

Trên Linux hoặc macOS, dùng `python3 -X utf8 clean_web.py --port 8767` với Python 3.12.

Mở [KMAI · Thực nghiệm sạch](http://127.0.0.1:8767). Chọn **Mẫu 5 câu → BM25 → Chạy**. Kết quả mong đợi là **5/5 dòng, 0 lỗi, 5 câu tìm đủ nguồn**. BM25 của bộ mẫu chỉ dùng thư viện chuẩn Python. Dừng máy chủ bằng `Ctrl+C`.

Máy chủ lắng nghe trên `127.0.0.1`. Kết quả chạy được ghi cục bộ trong `data/psca-clean-runs/`.

## Xem và tái lập kết quả bài báo

- Dùng **Mở báo cáo KMAI** để chọn báo cáo JSON. Trình duyệt hiển thị bảng tổng hợp và chi tiết từng câu ngay sau khi đọc tệp.
- Repo đồng hành `psca-paper` chứa bộ lệnh tạo báo cáo Bảng 5.3 và hướng dẫn dựng lại chỉ mục. Dùng `export_table53.py` trong repo đó để tạo báo cáo tổng hợp, hoặc `finish_mistral_rebuild.py` để xuất kết quả của lượt Mistral dựng lại.
- Lượt Mistral dựng lại trên Windows có 25/25 câu có đầu ra, 0 lỗi và 23/25 câu tìm đủ nguồn. Tập nguồn truy hồi giống hệt lượt gốc ở 0/25 câu. Đáp án của lượt dựng lại chưa chấm.
- RAG phẳng lai cần Ollama cùng mô hình sinh và bộ nhúng tương ứng. Chạy GraphRAG Local trực tiếp trong ứng dụng cần GraphRAG 3.3.0 và chỉ mục đặt theo cấu trúc KMAI. Đối với MultiHop-RAG, cần bộ dữ liệu sạch đúng phiên bản và manifest của chỉ mục đã dựng. Xem [hướng dẫn phần thực nghiệm](./psca_clean/) và repo `psca-paper` trước khi chạy các cấu hình này.

## Kiểm thử trên Windows

```powershell
py -3.12 -X utf8 -m unittest discover -s tests -p test_schema.py
py -3.12 -X utf8 -m unittest discover -s tests -p test_converters.py
py -3.12 -X utf8 -m unittest discover -s tests -p test_backup_boundaries.py
```

Hai test sao lưu sử dụng liên kết tượng trưng có thể được bỏ qua khi Windows không cấp quyền tạo liên kết.
