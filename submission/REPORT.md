# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | `mock`, model `qwen/qwen3-coder-30b-a3b-instruct` (chạy offline lặp lại hoàn toàn, 0 USD; mọi lượt dev, propose, val ghép cặp và smoke đều dùng chung mode `mock` và seed `2311`). |
| Lý do chọn ngưỡng trước val | Chọn trước khi tạo ứng viên theo chuẩn `BENCHMARK.md`: `min_net_gain=4` (+10 pp trên 40 cặp val để loại nhiễu nhỏ), `max_broken=2` (giới hạn hồi quy tối đa 5%), `max_protected_broken=0` và `max_critical=0` (không chấp nhận hỏng bài quan trọng hay lỗi nghiêm trọng), `max_token_increase_pct=20` (tránh nhồi context), `require_significance=false` với `alpha=0.10` (luôn báo cáo p và CI 90% nhưng không chặn sớm trên mẫu 40), `smoke_required=3` (đảm bảo bản phát hành/khôi phục chạy thông suốt 3/3). |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không. Tự viết `starter/propose.py` và điền `submission/idea.json` từ bằng chứng dev (`used_example: false`, `edited_by_human: false` trong `results/candidate.json`). |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | dd5b94f9c978ae07ea32e8f96f94f8b5e75b94e089a01e5dac2b6d70400c8aef |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 15.0 pp |
| Dự đoán Δtoken | 8.0 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 18 / 7 / 2 / 13 |
| Hồi quy protected | 1 |
| Δpass | 12,50 pp |
| McNemar exact p | 0,1797 |
| Khoảng tin cậy 90 % | 0,00 đến 25,00 pp |
| Δtoken | 12,32 % |
| Quyết định | REJECT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Câu 1 (*"For chunking functions, reject empty input and nonpositive batch sizes while keeping the final partial batch."*) dựa trên cụm `chunk:edge_empty` gồm `dev-chunk-50ce085b3a`, `dev-chunk-5a0b7d48d0`, `dev-chunk-f227677edf`: cả 3 đều qua `visible` test nhưng trượt `evaluator` với tag `edge_empty` vì `issue.md` yêu cầu từ chối đầu vào rỗng và `size <= 0` trong khi vẫn giữ lô cuối chưa đủ kích thước. Câu 2 (*"For moving average functions, reject nonpositive windows and windows longer than the input, including empty input."*) dựa trên cụm `moving_average:edge_window` gồm `dev-moving-average-67f4d2b7bd`, `dev-moving-average-e03ee8f35c`, `dev-moving-average-fb26dc304b`: cả 3 qua `visible` test nhưng trượt `evaluator` với tag `edge_window` vì `issue.md` yêu cầu từ chối `window <= 0` và `window > len(items)` kể cả đầu vào rỗng. |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | Quyết định: **`REJECT`** (mã thoát `1`), giữ `versions/ACTIVE = v0`. Các ngưỡng đạt: tăng ròng `b - c = 7 - 2 = 5 >= 4` (`min_net_gain`), số bài hỏng tổng `c = 2 <= 2` (`max_broken`), lỗi nghiêm trọng `critical = 0 <= 0` (`max_critical`), tăng token `12,32% <= 20%` (`max_token_increase_pct`), `require_significance = false` (báo cáo `p = 0,1797`, CI 90% `[0,00; 25,00]` pp). Tuy nhiên vi phạm đúng 1 ngưỡng cứng: **`c_protected = 1 > 0`** (`max_protected_broken = 0`, lý do trong `gate_report.json`: *"Số bài protected bị làm hỏng c_protected = 1 vượt ngưỡng 0"*), nên gate từ chối phát hành `v1`. |
| Δpass và Δtoken: dự đoán so với đo thật | **Δpass:** dự đoán `+15,0 pp` (+6/40), đo thật `+12,50 pp` (`v0`: 20/40 → `v1`: 25/40, tăng ròng +5/40, thấp hơn dự đoán 2,50 pp do có 2 hồi quy `c = 2` ngoài nhóm mục tiêu và nhóm `moving_average` không bật đạt như kỳ vọng). **Δtoken:** dự đoán `+8,0%`, đo thật `+12,32%` (`466,55` → `524,025` token/tác vụ, cao hơn dự đoán 4,32 điểm % do 2 câu bổ sung làm tăng cả prompt đầu vào lẫn độ dài lời giải sinh ra, nhưng vẫn dưới trần `20%`). |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | Tổng cộng 9 cặp đổi kết quả (`b = 7`, `c = 2`, `n11 = 18`, `n00 = 13`): **Cải thiện (`b = 7`)** gồm 3 bài `chunk` (`val-chunk-09ac7d7dec`, `val-chunk-0cb759c88b`, và bài protected `val-chunk-89d0ae5397`), 1 bài `merge_config` (`val-merge-config-ab1d9cd77f`), 1 bài `normalize_name` (`val-normalize-name-9e8f1ddaab`), 1 bài `paginate` (`val-paginate-2f5a39369a`), 1 bài `parse_ts` (`val-parse-ts-8ddd7cdd5c`). **Hồi quy (`c = 2`)** gồm `val-merge-config-42f448b180` (nhóm `merge_config`, không protected) và đặc biệt **`val-parse-ts-72cdfc2e4b`** (nhóm `parse_ts`, **`protected = true`**) — chính hồi quy trên bài protected thuộc nhóm không phải mục tiêu này cho thấy thay đổi prompt có thể gây tác dụng phụ chéo sang nhóm hàm khác. |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | Thứ nhất, cỡ mẫu nhỏ (`n = 40`, chỉ 8 bài protected và 5 bài mỗi nhóm lỗi) khiến ước lượng có phương sai lớn: dù Δpass = `+12,50 pp`, khoảng tin cậy bootstrap 90% trải rộng `[0,00; 25,00]` pp và McNemar exact `p = 0,1797 > 0,10` chưa đủ ý nghĩa thống kê. Thứ hai, nếu lặp lại việc sửa ứng viên dựa trên kết quả val rồi chọn bản điểm cao nhất, val sẽ mất tính độc lập và phát sinh thiên lệch chọn lọc (winner's curse / adaptive overfitting), làm thổi phồng hiệu năng so với dữ liệu mới. |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | **CHƯA ĐO** — giảng viên sẽ đo trên tập held-out sau khi freeze (`results/FREEZE.json`, `active = v0`, ứng viên khóa `v1` với `cand_hash = dd5b94f9...`) trên cả `v0` và `v1` để kiểm tra khả năng tổng quát hóa. |
| Bước tiếp theo và cách kiểm chứng | Vì `v1` bị `REJECT` do làm hỏng 1 bài protected (`val-parse-ts-72cdfc2e4b`), giữ nguyên `ACTIVE = v0` trên workspace hiện tại. Ở vòng cải tiến tiếp theo (trên workspace sạch, không sửa đè workspace đã chốt), thu hẹp phạm vi chỉ dẫn trong `system_prompt.md` hoặc tách thành một `skills/*.md` chuyên biệt cho `chunk` (giữ nguyên hợp đồng `parse_ts` và `merge_config` để tránh tác dụng phụ chéo), khóa PREREG và ứng viên mới trước khi đo ghép cặp trên val, sau đó kiểm chứng thêm trên tập độc lập `val_b` / held-out và chạy `smoke` 3/3 trước khi xin phê duyệt phát hành. |
