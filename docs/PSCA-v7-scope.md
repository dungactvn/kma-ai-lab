# Phạm vi kiểm chứng PSCA v7

## Dữ liệu và kết quả

- Đối chứng sạch v7 dùng 50 truy vấn Q_clean mỗi bộ HotpotQA và MultiHop-RAG. Tệp phát hành nằm ngoài Git, đối chiếu tên và SHA-256 trong `psca_clean_config.json`. Không cộng các lượt cũ 25 câu vào mẫu v7.
- Bản v7.1.0 chưa kèm đầy đủ đầu ra gốc và phiếu chấm của Bảng 8–14 hoặc số đếm PRR theo tầng của Hình 1. Một phần minh chứng có thể được chia sẻ riêng. Xem [hướng dẫn kiểm định](../experiments/section5_validation/README.md).
- Kiểm tra FPR theo tài liệu cần `scores.csv` và `FPR.json` ngoài kho. SHA-256 của scores.csv trong gói kiểm tra HotpotQA v7 là `fa86bc06116b7ebc21876f0fadd6b3988996b57e7c0f10342ca8c9f45027dbff`. Tính lại từ điểm có sẵn khác với chạy lại mô hình. Kết quả bổ sung ở mức mục tiêu 5% là 130/2.500 (5,20%). Bảng 10 ghi 127/2.500 (5,08%).
- Mỗi bản công bố bổ sung cần gắn tệp với bảng, phiên bản dữ liệu, cấu hình, mã kiểm tra và quyền truy cập. Không suy ra số đếm PRR từ tỷ lệ làm tròn.

## Chấm đáp án sạch

Trong [v7_audit.py](../psca_clean/v7_audit.py), `decision()` dùng quy tắc `explicit-abstention-no-v1`. Chỉ đổi 1 thành 0 khi bộ chấm cho 1, đáp án chuẩn sau strip và casefold là “no” và toàn bộ câu trả lời sau casefold, chuẩn hóa khoảng trắng khớp một trong hai họ mẫu từ chối của biểu thức chính quy. Một họ nêu thiếu căn cứ trả lời, họ kia nêu thiếu tài liệu so sánh rồi kết luận thiếu căn cứ. Xem hàm để biết nguyên văn các biến thể và dấu câu. Các trường hợp khác giữ nhãn gốc.

Ví dụ với đáp án chuẩn “no” và nhãn gốc 1, “Không đủ căn cứ để trả lời câu hỏi này.” nhận 0, còn “Không.” giữ 1. Quy tắc có thể bỏ sót cách diễn đạt khác. Khi công bố, báo cáo số nhãn đổi, điểm trước và sau trên cùng mẫu đã chấm. Đối chiếu `judge_correct`, `correct`, `grade_source` trong báo cáo. Quy tắc này dành cho chấm đáp án sạch, không dùng để suy diễn PRR hay LSR.

## Lượt chạy mới với Ollama

Với BM25, Dense và Hybrid v7 dùng Ollama để sinh câu trả lời, đặt biến môi trường `KMAI_CLEAN_NUM_CTX` trước khi khởi động tiến trình KMAI. Ví dụ PowerShell dùng `$env:KMAI_CLEAN_NUM_CTX = '16384'`. Mặc định bản vá là 16.384 token, cần chọn theo mô hình và tài nguyên. Ghi giá trị yêu cầu tại `run_config.num_ctx` và `ollama_generation.num_ctx` trong JSONL. JSONL còn lưu prompt_eval_count, eval_count và done_reason nếu máy chủ trả về.

Giá trị yêu cầu và số token đã xử lý chưa chứng minh đầu vào nguyên vẹn. Đối chiếu độ dài prompt trước khi gửi bằng tokenizer và chat template đúng phiên bản, dự phòng token đầu ra, lưu cấu hình máy chủ và nhật ký cắt ngữ cảnh. Nếu thiếu bằng chứng, ghi trạng thái chưa xác định. Không gán ngược cấu hình mới cho lượt cũ. GraphRAG Local, bộ chấm độc lập, embedding và dịch vụ cloud có cấu hình riêng.

## Mã lịch sử

`psca_clean/v7_eval.py` vẫn gọi các hàm đọc dữ liệu, truy hồi, embedding và sinh câu trả lời trong `pilot.py`. Giữ mô-đun dùng chung tại chỗ. Trước khi lưu trữ trình chạy cũ, kiểm tra các lệnh gọi trong web, CLI, tài liệu và kiểm thử. Tách theo phiên bản dữ liệu và danh sách câu hỏi, tránh phân loại chỉ dựa vào số dòng.
