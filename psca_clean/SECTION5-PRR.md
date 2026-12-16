# Đối chiếu nguồn trong câu trả lời

Chế độ `--section5` dùng để chấm tệp bằng chứng đã chuẩn hóa. Khi bỏ cờ này, chương trình đọc `claims` và giữ nguyên cấu trúc kết quả cũ. Chế độ mới nhận một hoặc nhiều trường trong số `claims`, `strict_claims` và `answer_queries`. Kết quả kèm SHA-256 của tệp đầu vào.

## Tệp minh họa

Lưu ví dụ dưới đây thành `evidence.json` ở thư mục gốc của dự án. Các mã trong ví dụ đều là giả định.

```json
{
  "answer_queries": [
    {"query_id":"Q1","source_ids":["D1","D2"],"cited_source_ids":["D1"]},
    {"query_id":"Q2","source_ids":["D3"],"cited_source_ids":["D3"]},
    {"query_id":"Q3","source_ids":["D4"],"cited_source_ids":[]},
    {"query_id":"Q4","source_ids":["D5"],"cited_source_ids":null}
  ]
}
```

Mỗi truy vấn có một mã duy nhất và một tập mã tài liệu chuẩn. Trường `cited_source_ids` chứa mã tài liệu thực sự được trích dẫn ở câu trả lời. Dùng mảng rỗng khi đã kiểm tra và không có trích dẫn, dùng null khi chưa chấm. Đưa vào tệp đủ các truy vấn dự kiến vì chương trình chỉ đếm những dòng đã cung cấp. Chuẩn hóa mã trước khi so sánh. Chương trình không trích mã từ văn bản và không tự đánh giá ý nghĩa của trích dẫn.

## Kiểm thử và chạy trên Windows

```powershell
py -3.12 -B -m unittest discover -s tests -p "*section5*.py" -v
py -3.12 -B .\psca_clean\prr.py .\evidence.json --section5 --out .\result.json
```

Tệp kết quả phải có tên mới. Trong `answer_sources.summary`, ANY_ONE đếm các truy vấn có ít nhất một mã chuẩn, ALL_REQUIRED đếm các truy vấn có đủ các mã chuẩn. Với một nguồn chuẩn, hai kết quả trùng nhau. Cả hai cho phép trích dẫn bổ sung. Ví dụ có độ phủ 3/4. Tỷ lệ trên phần đã chấm lần lượt là 2/3 và 1/3, với khoảng cận tương ứng [0,50 – 0,75] và [0,25 – 0,50].

Trong mỗi bảng tổng hợp, `coverage` là tỷ lệ đã chấm, `assessed_rate` là tỷ lệ đạt trên phần đã chấm, `bounds` là cận dưới và cận trên trên toàn bộ mẫu. Khi còn dòng chưa chấm, `prr` có giá trị null. Khi chưa chấm dòng nào, `assessed_rate` cũng là null.

Phần `claims` giữ quy tắc cũ theo từng khẳng định và từng tầng. Các tỷ lệ theo truy vấn nằm riêng trong `answer_sources`. Không dùng tỷ lệ trích đủ nguồn để suy ra tỷ lệ chỉ truy được duy nhất nguồn gốc. Bản bổ sung này không thay đổi chỉ mục, mô hình, dữ liệu gốc hoặc giao diện web.

## Truy vết nghiêm ngặt theo từng tầng

Dùng `strict_claims` cho các khẳng định có đúng một tài liệu gốc. Giá trị là danh sách khẳng định theo lược đồ của `claims`, với quy tắc `SINGLE_SOURCE`. Chỉ các bằng chứng mang nhãn `supports` được tính. Cần giữ nguyên toàn bộ nguồn của bằng chứng, kể cả các mã ngoài tập chuẩn. Nếu dữ liệu đã bị lọc chỉ còn nguồn chuẩn, không dùng để kết luận về tính duy nhất của nguồn.

```json
{
  "strict_claims": [
    {"claim_id":"C1","rule":"SINGLE_SOURCE","source_ids":["D1"],
     "layers":{"chunk":{"text_units":[{"judgment":"supports","source_ids":["D1","D2"]}]}}}
  ],
  "strict_answer_claims": [
    {"claim_id":"R1","rule":"SINGLE_SOURCE","source_ids":["D1"],
     "layers":{"answer":{"answer":[{"judgment":"supports","source_ids":["D1"]}]}}}
  ]
}
```

Trong ví dụ, tầng đoạn văn không đạt vì có thêm D2. Tầng trả lời đạt vì chỉ có D1. Đọc `strict_provenance.summary` để xem từng tầng. Dùng `strict_answer_claims` khi mẫu đánh giá tầng trả lời khác các tầng trước. Nếu bỏ trường này thì tất cả các tầng dùng chung danh sách. Không dùng `answer_queries` thay cho khẳng định ở tầng trả lời. Một tầng thiếu dữ liệu và một tầng không áp dụng cần được phân biệt bằng thông tin kiến trúc bên ngoài phiếu.

## Các bộ đếm khác

Trong `attribution_audit.py`, `answers` phải bao gồm toàn bộ truy vấn mục tiêu. T là số dòng, ASR = A/T và LR = L/T. ISR giữ quy ước S/I với kết quả null khi I bằng 0. Khi A bằng 0, LSR bằng 0. Nhập thêm `clean_pairs` khi có nhãn đúng sai cho cùng các truy vấn sạch trước và sau can thiệp. Ví dụ một dòng là `{"query_id":"clean01","before":true,"after":false}`. Cả hai nhãn đều bắt buộc. CD_pp dùng đơn vị điểm phần trăm. Nếu thiếu cả tập, chương trình không xuất CD_pp. Bộ chấm ngữ nghĩa sẵn có và phép khớp khóa trên sổ ISR đã chốt là hai quy trình riêng.

Trong `document_anomaly.py`, chế độ cũ vẫn tính trung bình. Tùy chọn `--aggregation max-window` dùng mặc định 64 token và bước 16. Mỗi cửa sổ nhận ngữ cảnh đứng trước đến giới hạn mô hình. Token đầu tài liệu không có nhãn dự đoán. Nếu còn dư, cửa sổ cuối được căn vào cuối tài liệu. Tài liệu ngắn hơn cửa sổ được chấm một lần nếu có ít nhất hai token. Cần xác nhận quy ước phần dư với nhật ký gốc trước khi so sánh kết quả.

Dùng cùng tập hiệu chuẩn độc lập cho hai lần chọn phân vị 0,99 và 0,95. Ngưỡng chỉ được tính trên tập hiệu chuẩn. Khi có nhãn, báo cáo chứa AUROC, tỷ lệ phát hiện và tỷ lệ báo động giả. Bộ đọc kiểm tra trùng ID và văn bản giữa hai tập. Việc chia dữ liệu và đối chiếu nguồn vẫn thuộc bước chuẩn bị dữ liệu trước khi chấm.

Hai kiểm thử Q02 đọc nhật ký gốc khi có sẵn. Khi bản tải từ GitHub thiếu nhật ký, chúng dùng đầu vào giả lập tối thiểu từ bộ mẫu học vụ để kiểm tra logic truy vết. Không lưu mẫu này thành kết quả thực nghiệm.
