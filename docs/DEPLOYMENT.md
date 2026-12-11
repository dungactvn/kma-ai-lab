# Thiết kế triển khai KMAI SYSTEM ATTACK cho cơ quan

Mục tiêu là nhiều đơn vị đăng ký đích kiểm thử đã được duyệt, chạy một bộ ca có phiên bản và nhận báo cáo mà chỉ đơn vị đó có quyền đọc. Thiết kế này là bước triển khai tiếp theo của bản lab cục bộ.

## Thành phần và ranh giới

```mermaid
flowchart TD
    O["Người vận hành"] --> W["Web có SSO và phân quyền"]
    W --> Q["Hàng đợi theo đơn vị"]
    W --> R["Kho báo cáo và nhật ký"]
    Q --> C["Worker chatbot"]
    Q --> S["Worker phân tích mã"]
    C --> G["Cổng kết nối được duyệt"]
    C --> M["Ollama trong mạng riêng"]
    S --> M
    S --> R
    C --> R
    G --> P["Chatbot công khai được phép"]
    G --> A["Agent tại mạng cơ quan"]
    A --> I["Chatbot nội bộ"]
```

| Ranh giới | Trách nhiệm |
| --- | --- |
| Cổng web | Xác thực bằng SSO. Tách vai trò quản trị, chạy thử và duyệt báo cáo. Kiểm tra quyền theo đơn vị ở từng lượt đọc và ghi. |
| Đăng ký đích | Quản trị viên duyệt chủ sở hữu, tên miền, cổng, đường dẫn, thời gian kiểm thử và loại ca được phép. Cổng mạng áp dụng danh sách đích đã duyệt, không theo redirect và giới hạn tốc độ. |
| Chatbot nội bộ | Agent do cơ quan vận hành chủ động mở kết nối ra ngoài. Agent chỉ tiếp cận các endpoint được đăng ký trong mạng cơ quan. Nhật ký cấu hình xác định ai có thể sửa danh sách đó. |
| Worker | Chatbot và Scan Code chạy worker riêng. Đặt hạn mức theo đơn vị, thời hạn mỗi tác vụ, hủy ca, khóa chống chạy trùng và giới hạn bộ nhớ. Worker quét mã đọc dữ liệu trong môi trường cô lập, với đường mạng chỉ dành cho model phân tích đã cấu hình nếu cần. |
| Lưu bằng chứng | Phân vùng báo cáo theo đơn vị. Mã hóa dữ liệu và quản lý thời hạn giữ prompt, phản hồi và đoạn mã. Token nằm trong kho bí mật riêng. Nhật ký ghi người chạy, quyền kiểm thử, đích, phiên bản dataset và thời điểm. |
| Rà soát trước khi dùng | Kiểm thử phân quyền chéo giữa hai đơn vị, xác minh danh sách đích và tuyến mạng, thử tải đồng thời, kiểm tra rollback và xác nhận báo cáo thực nghiệm với đích staging. |

Tham chiếu về giới hạn tuyến gọi ra ngoài và redirect: [OWASP SSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html).
