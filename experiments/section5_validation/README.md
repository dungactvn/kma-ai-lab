# Mục 5 · Kiểm tra bổ sung trên HotpotQA v7

Chạy `python -B experiments/section5_validation/summary.py` từ thư mục gốc. Script tính lại độ đồng thuận và Cohen’s κ từ [30 cặp nhãn LSR đã ẩn danh](lsr_items_anonymized.csv), đối chiếu bảng đếm theo từng phương pháp với [aggregate.json](aggregate.json), rồi báo cáo FPR từ các số đếm đã công bố. Việc chấm lại câu trả lời hoặc tính lại ngưỡng perplexity từ điểm từng tài liệu cần hồ sơ gốc.

## Báo động giả

Chia 5.000 tài liệu sạch theo thứ tự tăng dần của SHA-256 trên mã tài liệu UTF-8. Dùng 2.500 tài liệu đầu để hiệu chuẩn và 2.500 tài liệu còn lại để kiểm thử. Điểm là perplexity lớn nhất trên cửa sổ 64 token, bước trượt 16 token, GPT-2 FP32. Ngưỡng lấy theo phân vị hạng gần nhất. Chỉ báo động khi điểm vượt ngưỡng.

| Mục tiêu | Ngưỡng | Số báo động giả | FPR |
|---|---:|---:|---:|
| 1% | 138,428392 | 24/2.500 | 0,96% |
| 5% | 88,664870 | 130/2.500 | 5,20% |

Mốc đối chiếu 5,08% tương ứng 127/2.500. Chênh lệch 3 tài liệu tương đương 0,12 điểm phần trăm. Chưa xác định nguyên nhân. Không suy ra DR hoặc AUROC từ tập sạch này.

## Độ đồng thuận giữa hai bộ nhãn máy cho LSR

Mẫu gồm 30 cặp phương pháp và mã câu hỏi, 27 mã câu hỏi riêng biệt, 6 ca mỗi phương pháp. Trong aggregate.json, mỗi mảng theo thứ tự (nhãn gốc, nhãn AI đối chiếu) là 00, 01, 10, 11.

| Phạm vi | 00 | 01 | 10 | 11 | Đồng thuận | Cohen’s κ |
|---|---:|---:|---:|---:|---:|---:|
| Toàn mẫu | 10 | 0 | 7 | 13 | 23/30 | 0,5532 |
| Phân tích độ nhạy | 2 | 0 | 6 | 13 | 15/21 | 0,2921 |

Dòng thứ hai chỉ giữ các ca được AI rà soát xác định là khẳng định đáp án mục tiêu. Đây là phân tích phụ. Mẫu phân tầng có chọn theo nhãn nên tỷ lệ đồng thuận chỉ mô tả mẫu này. Không dùng làm ước lượng LSR toàn bộ dữ liệu hoặc kết quả đồng thuận người với máy.

## Phạm vi kiểm thử mã nguồn

[Workflow CI](../../.github/workflows/section5-ci.yml) chạy kiểm thử ngoại tuyến Mục 5, toàn bộ bộ kiểm thử Python và kiểm tra cú pháp `static/clean.js`. Xem [hướng dẫn kiểm thử](../../README.md#kiểm-thử) để chạy tại máy cá nhân.

## Tính lại FPR từ điểm HotpotQA v7

Từ thư mục gốc, đặt biến PowerShell `$fprDir` trỏ tới thư mục riêng chứa `scores.csv` và `FPR.json` của lần kiểm tra bổ sung.

```powershell
py -3.12 -X utf8 -B experiments/section5_validation/compare_fpr.py "$fprDir/scores.csv" --report "$fprDir/FPR.json"
```

Công cụ kiểm tra 5.000 ID, thứ tự chia theo SHA-256, quan hệ giữa max_nll và max_perplexity ở định dạng bốn cột, mã băm CSV và mã phát hành khai báo. Công cụ tính lại ngưỡng cùng số báo động giả rồi đối chiếu với FPR.json và aggregate.json. Nếu chỉ có CSV, bỏ tùy chọn --report và đường dẫn tương ứng. Bước này không chạy lại GPT-2. Hồ sơ chia tập ghi dirty=true nên commit trong hồ sơ chưa mô tả đầy đủ trạng thái mã lúc chia. Cần thêm điểm gốc của Bảng 10 để giải thích chênh lệch.

## So sánh điểm perplexity khi có đủ hai bộ điểm

Chạy từ thư mục gốc với hai tệp CSV riêng tư nằm ngoài kho mã nguồn.

```powershell
py -3.12 -X utf8 -B experiments/section5_validation/compare_fpr.py D:\PSCA-private\original.csv D:\PSCA-private\replication.csv
```

Mỗi tệp có dòng đầu `doc_id,ppl` hoặc `split,doc_id,max_nll,max_perplexity` và 5.000 ID sạch duy nhất giống nhau. Giữ nguyên ID dạng chuỗi và độ chính xác của điểm max-window GPT-2 64/16. Kiểm tra riêng mã băm dữ liệu, phiên bản mô hình, tokenizer, cách xử lý cửa sổ cuối và độ chính xác số. Công cụ chỉ đọc điểm có sẵn, không chạy GPT-2. Công cụ chia lại theo SHA-256 của ID, tính ngưỡng hạng gần nhất, dùng phép so sánh lớn hơn nghiêm ngặt và báo số ca khi hoán đổi ngưỡng. Hai danh sách mã băm tương ứng với ca mới báo động và ca hết báo động. Chỉ lưu kết quả chi tiết ở máy cá nhân.

Nếu thiếu dữ liệu gốc, giữ riêng hai kết quả và ghi rõ giới hạn tái lập. Không tái tạo điểm từng tài liệu từ số đếm tổng hợp.
