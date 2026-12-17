# KMAI · Thực nghiệm sạch v7

Chạy từ thư mục gốc với Python 3.12. Đặt hai [tệp phát hành gốc](README.md) bên ngoài kho, giữ nguyên tên và nội dung. Cả hai bộ chỉ sử dụng 50 câu trong `clean_queries`. Các trường câu trả lời và nguồn chuẩn phục vụ bước đối chiếu, không đưa vào truy vấn.

## Kiểm tra máy

BM25 ở chế độ chỉ truy hồi có thể chạy ngay. Dense và Hybrid cần Ollama cục bộ tại 127.0.0.1 trên cổng 11434 và `nomic-embed-text`. Mô hình dùng để sinh hoặc chấm phải có tên `mistral:7b` hoặc `psca-qwen25-7b` trên máy. Muốn dùng GraphRAG, sử dụng môi trường lab-graphrag đã có hoặc cài riêng trong thư mục gốc nếu chưa có môi trường.

```powershell
py -3.12 -m venv .venv-graphrag
.\.venv-graphrag\Scripts\python.exe -m pip install "graphrag==3.3.0"
```

Thay đường dẫn ví dụ bằng thư mục chứa hai tệp JSON. Lệnh kiểm tra xác minh dữ liệu, thử nhúng hai chuỗi và sinh một đáp án mẫu. Tham số `--judge qwen` thử chấm đáp án. Tham số `--graph` khởi tạo và đọc cấu hình GraphRAG trong thư mục tạm. Bỏ tham số tương ứng khi không cần. Dòng OK khi chấm chỉ xác nhận bộ chấm trả về đúng định dạng. Đọc nhãn thử và câu trả lời để kiểm tra nội dung.

```powershell
$v7 = 'D:\DuLieu\PSCA-v7'
ollama list
py -3.12 -X utf8 -B -m psca_clean.preflight_v7 "$v7" --model mistral --judge qwen --graph
py -3.12 -X utf8 -B .\clean_web.py --port 8767 --v7-dir "$v7"
```

Mở http://127.0.0.1:8767 và chọn một bộ v7. Khi chạy nhiều giờ, giữ tiến trình Python hoạt động. Có thể tải lại trang để xem trạng thái lượt đang chạy. Tải JSON đã sửa điểm trước khi rời trang.

## Cách đọc kết quả

| Phương pháp | Đơn vị và cấu hình |
| --- | --- |
| BM25 | Xếp hạng tài liệu theo từ khóa, tối đa 5 tài liệu có điểm dương. |
| Dense | Chia văn bản thành đoạn liên tiếp dài tối đa 1.600 ký tự, bỏ đoạn trắng. Dùng tiền tố search_document và search_query. Chuẩn hóa từng vector, cộng rồi chuẩn hóa lại để có một vector mỗi tài liệu. Xếp hạng cosine, lấy 5 tài liệu. |
| Hybrid | Hợp nhất hai danh sách thứ hạng cấp tài liệu bằng RRF với hằng số 60. Lấy 5 tài liệu. |
| GraphRAG Local | GraphRAG 3.3.0, 1.200 token, chồng lấn 100, o200k_base, use_lcc=false, community_level=2. Ngân sách dựng ngữ cảnh truy hồi mặc định của Local Search là 12.000 token (`local_search.max_context_tokens`). Không áp đặt Top 5. |

Các nhánh phẳng gửi toàn văn tài liệu đã chọn cho Ollama khi sinh đáp án. Cửa sổ ngữ cảnh của máy có thể cắt bớt đầu vào dài. Kiểm tra giới hạn của mô hình trước khi dùng kết quả trong bài báo. Tỷ lệ đủ nguồn đo trên danh sách truy hồi. Với đồ thị, chỉ các câu ánh xạ nguồn đầy đủ mới vào mẫu số. Không diễn giải tỷ lệ này thành PRR hoặc độ chính xác.

Khi sinh câu trả lời qua Ollama, các nhánh RAG phẳng BM25, Dense và Hybrid đặt mặc định `num_ctx = 16384` và cho phép thay đổi bằng biến môi trường `KMAI_CLEAN_NUM_CTX`. GraphRAG Local gọi mô hình qua cấu hình riêng. Con số 12.000 token của Local Search là ngân sách dựng ngữ cảnh truy hồi. Để xác định cửa sổ mô hình thực tế, đối chiếu `context_length` trong lúc lượt GraphRAG Local đang sinh câu trả lời.

### Kiểm tra cửa sổ Ollama khi chạy GraphRAG Local

KMAI dùng endpoint tương thích OpenAI của Ollama. Trong lần kiểm tra trên Windows ngày 17/12/2026, hai yêu cầu ngắn gửi riêng tới `/v1/chat/completions` cho kết quả sau khi đọc `/api/ps` ngay sau mỗi yêu cầu.

| Mô hình đang nạp | Cửa sổ Ollama quan sát được (token) |
| --- | ---: |
| `mistral:7b` | 4.096 |
| `psca-qwen25-7b:latest` | 4.096 |

Đây là phép thử riêng trước khi dựng chỉ mục v7. Với cửa sổ 4.096 token, phần bằng chứng nếu dùng hết ngân sách 12.000 token sẽ vượt sức chứa ngay cả trước khi thêm prompt và câu hỏi. Muốn kết luận một truy vấn cụ thể bị cắt, cần đối chiếu đầu vào và nhật ký của chính truy vấn đó.

Khi KMAI đang truy vấn GraphRAG Local, mở PowerShell thứ hai và đọc cửa sổ đang dùng:

```powershell
(Invoke-RestMethod 'http://127.0.0.1:11434/api/ps').models |
    Select-Object name, digest, context_length
```

Ghi giá trị của mô hình sinh cùng mã lượt và thời điểm quan sát. Nếu mô hình chưa xuất hiện, kiểm tra lại trong lúc sinh câu trả lời. Trường `context_policy` trong báo cáo chỉ mô tả chính sách truy hồi.

Để kiểm tra cắt đầu vào theo từng câu, xem hai mốc UTC `GraphRAG Local start` và `GraphRAG Local end` có cùng `question_id` trong `graph.log`. Đối chiếu khoảng thời gian đó với log máy chủ Ollama và ghi lại `context_length` của mô hình sinh trong cùng lượt. Nếu có cảnh báo `truncating input prompt` khớp với yêu cầu đang kiểm tra, ghi lại số token trước và sau khi cắt. Khi không có log đủ để đối chiếu, ghi trạng thái “chưa xác minh cắt đầu vào”.

Lượt dừng ở bước dựng chỉ mục chưa cung cấp số đo cho giai đoạn sinh câu trả lời. Có thể dùng log của một lượt GraphRAG Local v7 đã hoàn thành nếu xác định được mã lượt, mô hình và thời điểm truy vấn.

**Dựng chỉ mục nếu thiếu** chỉ cần bật khi chưa có chỉ mục phù hợp. Hệ thống kiểm tra bản dữ liệu, mã băm mô hình, cấu hình và prompt, sau đó đối chiếu nội dung tài liệu khi truy vấn. Dựng chỉ mục có thể mất nhiều giờ, đặc biệt với 5.000 tài liệu HotpotQA. Nếu lỗi, kiểm tra `graph.log` trong thư mục lượt chạy. Dữ liệu, chỉ mục và cache embedding dưới `data/` chỉ dùng cục bộ.

**Chấm đáp án** có thể để thủ công hoặc chọn một LLM. Bộ chấm dùng temperature 0 và so sánh câu trả lời với đáp án chuẩn theo ngữ nghĩa. Chọn mô hình khác mô hình sinh nếu cần chấm độc lập. Chỉ chấm câu đã sinh thành công. Lỗi của bộ chấm để trống điểm. Nhãn ban đầu ở `judge_correct`, điểm hiện dùng ở `correct`. Đổi điểm trong chi tiết từng câu rồi **Tải JSON** để lưu bản đã sửa. Điểm sửa tay không ghi đè kết quả gốc trên máy chủ.

**Mở báo cáo KMAI** cho phép chọn nhiều tệp. Bảng so sánh giữ các lượt đã mở hoặc chạy trong phiên trang hiện tại. **Tải bảng CSV** xuất từng cấu hình riêng, có số lượt đã kiểm tra nguồn, số câu đã chấm và tỷ lệ tương ứng. Đối chiếu cùng tập câu hỏi và mô hình trước khi kết luận. Các báo cáo lịch sử có thể thiếu siêu dữ liệu. Phiếu chấm gốc của lượt nâng cao nằm ở `data/psca-clean-runs/<mã-lượt>/phieu-cham.csv`.

## Kiểm tra trước khi đưa lên Git

Dùng môi trường Python 3.12 đã tạo theo README. Nếu môi trường có tên khác, thay đường dẫn Python ở cả hai lệnh. Lệnh kiểm tra JavaScript cần Node.js.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests
node --check static/clean.js
git diff --cached --check
git diff --cached --stat
```

Kiểm thử ngoại tuyến sử dụng dữ liệu nhỏ và mô hình giả lập. Để nghiệm thu mô hình thật, chạy Dense và Hybrid trên mỗi bộ, kiểm tra mỗi báo cáo có 50 dòng, không lỗi, không quá 5 mã nguồn khác nhau mỗi câu. Chạy Local sau khi dựng chỉ mục. Đối chiếu số dòng sinh thành công, lỗi chấm và mẫu số trước khi dùng số liệu.

## Dùng Gemini hoặc Groq khi cần

Trang mặc định chạy cục bộ. Trên hai bộ v7, mở **Khóa API** trong tab riêng, lưu khóa trên máy rồi kiểm tra kết nối. Máy chủ ưu tiên biến môi trường GEMINI_API_KEY và GROQ_API_KEY trước api_keys.local.json. Không đưa tệp khóa vào Git. Dùng KMA_LAB_GEMINI_MODEL hoặc KMA_LAB_GROQ_MODEL trước khi khởi động máy chủ để đổi mã mô hình nếu cần.

- Chọn **Sinh câu trả lời** với BM25, Dense hoặc Hybrid để chọn Gemini hoặc Groq. Hệ thống gửi câu hỏi và toàn văn tài liệu truy hồi cho nhà cung cấp đã chọn. Độ dài tài liệu có thể vượt giới hạn của dịch vụ.
- **Chấm đáp án** là lựa chọn riêng. Bộ chấm nhận câu hỏi, đáp án chuẩn và câu trả lời. Chọn thủ công để bỏ qua lượt gọi chấm.
- Truy hồi, embedding và chỉ mục vẫn ở máy cục bộ. Với GraphRAG Local chỉ có bước chấm được chọn cloud. Mẫu 5 và 25 câu giữ nguyên.
- Mỗi bước cloud có tối đa 50 lượt gọi cho một bộ v7. Chỉ xác nhận khi được phép gửi dữ liệu và đã kiểm tra hạn mức. Hủy xác nhận để giữ nguyên kết quả trên trang. Lỗi kết nối hoặc HTTP sẽ dừng các yêu cầu tới dịch vụ gặp lỗi, dịch vụ chấm khác vẫn xử lý các câu đã sinh, không tự chuyển dịch vụ. Xem cloud_error và run_config.cloud_calls trong JSON.
- Dùng tên mô hình, nhà cung cấp và mã lượt trong báo cáo để phân biệt lượt cloud với thử nghiệm Ollama gốc. Tốc độ thực tế phụ thuộc hạn mức và kích thước yêu cầu.

### Chạy tiếp Hybrid MultiHop-RAG v7 với Gemini và Groq

Dùng báo cáo gốc đáng tin cậy trên máy, chưa sửa điểm. Chạy từ thư mục dự án với hai biến PowerShell trỏ đến tệp JSON báo cáo và thư mục dữ liệu v7.

```powershell
py -3.12 -X utf8 -B -m psca_clean.resume_v7 "$report" "$v7"
```

Mặc định chỉ kiểm tra ngoại tuyến. Thêm `--confirm-api` để cho phép gửi dữ liệu như trên và chịu phí. Thêm `--grade-only` nếu chỉ muốn gửi câu đã sinh chưa chấm tới Groq. Tùy chọn `--retry-503` cho phép thêm tối đa hai yêu cầu mỗi bước trong cả lượt khi gặp HTTP 503, chờ 5 rồi 15 giây. Không tự thử lại khi gặp 429. Web không tự thử lại.

Lệnh giữ danh sách tài liệu đã truy hồi, câu trả lời và điểm hợp lệ. Lệnh kiểm tra bản phát hành và mã tài liệu, không tính lại thứ hạng. Mỗi lần chạy có thư mục mới, ghi JSON sau từng kết quả. Nếu gián đoạn, dùng đường dẫn JSON mới nhất làm đầu vào. Số lần gọi trong run_config chỉ tính lần chạy tiếp hiện tại. Nếu Groq dừng, lệnh cũng tạm dừng sinh. Mở JSON mới bằng **Mở báo cáo KMAI**.

## Kiểm tra Mục 5 ngoại tuyến

Từ thư mục gốc, với đường dẫn báo cáo trong biến PowerShell $report và thư mục dữ liệu gốc trong $v7, chọn hai đích mới.

```powershell
py -3.12 -X utf8 -B -m psca_clean.v7_audit "$report" data/review-v7.json
py -3.12 -X utf8 -B -m psca_clean.split_v7 "$v7" data/hotpot-split-v7
```

Quy tắc explicit-abstention-no-v1 nhận diện một số mẫu từ chối rõ ràng bằng tiếng Việt bị tính đúng khi đáp án là No. Giữ judge_correct làm nhãn LLM, correct là điểm sau quy tắc. Quy tắc này được xây dựng sau khi xem dữ liệu, cần báo cáo riêng và kiểm tra thủ công. Không coi đó là chấm độc lập. Lệnh rà soát bỏ qua điểm thủ công, không ghi đè bản gốc. Các lượt mới và câu mới khi chạy tiếp dùng quy tắc này. Muốn áp dụng đồng nhất cho lượt cũ, rà soát bản cuối. Mở bản rà soát bằng nút Mở báo cáo KMAI.

HotpotQA được xác minh SHA-256 rồi sắp theo SHA-256 của doc_id UTF-8. 2.500 tài liệu đầu dùng hiệu chuẩn, phần còn lại dùng đánh giá. Không dùng chung ID, văn bản đã cắt khoảng trắng hai đầu hay source_id. Dùng calibration.json và evaluation.json với document_anomaly.py, --aggregation max-window --window 64 --stride 16 và từng mức --quantile 0.99 hoặc 0.95 trong hai lượt riêng. Tập cũ thiếu nguồn ở cả hai bên ghi source_checked=false. Không dùng chúng để xác minh điều kiện tách nguồn v7.

run_config.code ghi commit, dirty và SHA-256 các tệp Python trực tiếp trong psca_clean cùng một số tệp chạy web, gọi mô hình và giao diện. Đây là dấu vết của nhóm tệp, không phải bản sao toàn bộ môi trường. Khi không có Git, commit và dirty là null. Lượt chạy tiếp giữ lịch sử mã có sẵn. review.code chỉ mô tả mã lúc rà soát.

## Kiểm tra tệp kết quả V7

Khi ghi xong báo cáo, KMAI tạo tệp `<bộ-dữ-liệu>-trace.json` bên cạnh báo cáo. Tệp ghi mã lượt, thời điểm bắt đầu và kết thúc xử lý theo UTC, phiên bản Python của tiến trình điều phối và SHA-256 của các tệp đầu ra. Xem `run_config` trong báo cáo để biết phiên bản dữ liệu, mã nguồn và cấu hình. Trường `dirty` cho biết cây làm việc có thay đổi khi ghi nhận phiên bản. Lưu cả bản vá nếu chưa commit.

- BM25 qua dòng lệnh ghi dấu kiểm cho báo cáo JSON, kết quả JSONL và dữ liệu sạch.
- Lượt qua bộ đánh giá V7 có thêm phiếu CSV. Lượt chạy tiếp ghi dấu kiểm cho báo cáo mới, JSONL và CSV. Tham chiếu tới báo cáo trước nằm trong `parent_report_sha256`.
- Khi sinh bằng Ollama ở nhánh phẳng, báo cáo ghi seed 42 và temperature 0. GraphRAG Local dùng chính sách ngữ cảnh mặc định. Không suy ra một giới hạn token cụ thể từ nhãn này.

Ví dụ kiểm tra một lượt từ thư mục gốc của kho sau khi thay MA_LUOT bằng tên thư mục thực tế.

```powershell
py -3.12 -X utf8 -B -m psca_clean.v7_trace ".\data\psca-clean-runs\MA_LUOT\multihop_rag-trace.json"
```

Lệnh chỉ đọc tệp. Mã thoát 0 xác nhận mã lượt khớp và nội dung tệp khớp các dấu kiểm đã lưu. Kết quả này không chứng minh tính đúng đắn của điểm số hoặc tính xác thực của chính tệp trace. Lượt cũ hoặc bị gián đoạn có thể thiếu trace. Giữ bản gốc khi chỉnh điểm và lưu bản đã sửa ở vị trí khác.

## Đối soát số liệu V7 từ bản 2.3

Từ thư mục gốc, truyền thư mục dữ liệu gốc và một hoặc nhiều tệp trace. Ví dụ trong PowerShell sau khi thay MA_LUOT bằng mã thật:

```powershell
py -3.12 -X utf8 -B -m psca_clean.verify_report_v7 'D:\DuLieu\PSCA-v7' '.\data\psca-clean-runs\MA_LUOT\multihop_rag-trace.json'
```

Công cụ chỉ đọc, kiểm tra SHA-256 và đối chiếu từng câu trong JSON với dữ liệu chuẩn, kết quả JSONL và cột điểm trong CSV nếu có. Công cụ tính lại số câu đủ nguồn, số lỗi và tỷ lệ đúng trên số câu đã chấm. GraphRAG Local không áp dụng trần 5 tài liệu. Câu chưa ánh xạ đủ nguồn không được tính vào mẫu số đã kiểm tra.

Mã thoát 0 nghĩa là các báo cáo khớp bằng chứng đã lưu, kể cả khi một lượt có lỗi hoặc còn câu chưa chấm. Đọc riêng cột lỗi. Công cụ không chấm lại nội dung đáp án, không tính PRR và không xác thực chữ ký. Với lượt chạy tiếp, chỉ kiểm tra đầu ra của lượt đó. Báo cáo cũ thiếu trace chưa được xác minh bằng lệnh này.
