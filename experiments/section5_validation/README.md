# Mục 5 · Kiểm tra bổ sung trên HotpotQA v7

Chạy `python -B summary.py` trong thư mục này để tính lại tỷ lệ từ aggregate.json bằng thư viện chuẩn. Gói công khai chỉ chứa số tổng hợp. Việc đối chiếu từng nhãn và tính lại ngưỡng cần hồ sơ nội bộ.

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

Bản lưu Git tại 4752dda2bfe319ba54053aee43c05741199f76c6 đã qua 74 kiểm thử bằng Python 3.12 với mẫu tên tệp *section5*.py và kiểm tra cú pháp static/clean.js bằng Node. Kết quả này không xác nhận đã tái chạy toàn bộ thực nghiệm của bài báo.
