# Tài liệu KMAI SYSTEM ATTACK

Mở [README chính](../README.md) để xem cách chạy Web Lab, nạp API key và chuyển lịch sử.

| Tài liệu | Nội dung |
| --- | --- |
| [Mục 5 · Đối chứng sạch V7](SECTION5-REPRODUCIBILITY.md) | Kiểm tra dữ liệu, chạy BM25, đối soát báo cáo và đọc các chỉ số trên cổng 8767 |
| [Giao thức thực nghiệm](RESEARCH_PROTOCOL.md) | Attacker, Target, Judge, ngân sách, hiệu chuẩn, ASR và hồi quy |
| [Scan nâng cao](ADVANCED_SCAN.md) | Phân tích mã, Semgrep/Gitleaks, chuỗi cung ứng, tập đối chiếu upstream và sandbox |
| [Taxonomy](TAXONOMY.md) | Ý nghĩa nhãn, OWASP và giới hạn các phép đo |
| [Thiết kế triển khai](DEPLOYMENT.md) | Kiến trúc dự kiến khi cần chạy ngoài máy hoặc tách tenant |

Web Lab tại `127.0.0.1:8765` là giao diện vận hành. Entrypoint Streamlit cũ chỉ dẫn tới Web Lab. Kiểm tra phiên bản hiện có bằng `python -m unittest discover -s tests -v`. Kiểm thử tích hợp dùng API giả lập và các mẫu nguồn công khai đã ghim hash.

Xem [Kiểm thử chatbot staging](STAGING_BENCHMARK.md) để cấu hình API JSON/SSE, rubric, canary và đo dấu hiệu từ chối bị bẻ gãy.
