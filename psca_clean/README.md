# Thực nghiệm PSCA trên KMAI

Các script, bộ mẫu sạch và bốn chỉ mục GraphRAG nằm trong thư mục này. Hai báo cáo đã chấm nằm trong reports/. Kết quả lượt mới lưu ở data/psca-clean-runs của KMAI.

BM25 dùng Python của KMAI. RAG phẳng lai cần Ollama và mô hình đã chọn cùng nomic-embed-text. Cấu hình Qwen dùng tên Ollama psca-qwen25-7b; HippoRAG với Mistral dùng psca-mistral-7b.

Cài thư viện Python vào .venv ở thư mục cha của kma-ai-lab. Chạy KMAI và các script bằng .venv/Scripts/python.exe trên Windows. KMAI ưu tiên môi trường gốc và chỉ dò môi trường cũ khi chưa có Python ở .venv gốc. Khi chuyển máy, tạo lại .venv và kiểm tra các phụ thuộc bằng pip check.

Phiên bản được bộ chạy dùng: GraphRAG 3.3.0, LightRAG 1.5.8, HippoRAG 2.0.0a5 (commit 1438aba). Dùng những mục này cho thực nghiệm trên bộ mẫu sạch đã kèm theo.
