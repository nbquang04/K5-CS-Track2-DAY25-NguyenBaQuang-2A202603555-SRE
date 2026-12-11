# Báo cáo Day 25 — SRE cho dịch vụ LLM

Nguyễn Bá Quang · MSSV 2A202603555

Máy đo AMD Ryzen 5 5600H, 6 lõi vật lý / 12 luồng, Windows build 26300, Python 3.12.10.

## Phần A: SLI, SLO và baseline

**A1.** SLI khả dụng là tỷ lệ request trả HTTP 200 trên tổng request. SLI latency là p95 TTFT của các request thành công, đo từ lúc gateway nhận request đến token đầu tiên. TPOT đo khoảng cách trung bình giữa các token sau token đầu tiên. TTFT phản ánh thời gian người dùng chờ bắt đầu, còn TPOT phản ánh tốc độ nội dung xuất hiện. Theo dõi thêm `good_rate`, tỷ lệ request vừa thành công vừa có TTFT ≤ 800 ms, để nhìn thấy tác động của việc từ chối tải.

**A2.** Đọc mỗi dòng trong `results/baseline.requests.jsonl`, giữ TTFT của request HTTP 200, sắp xếp tăng dần và lấy phần tử chỉ số `min(n - 1, int(0.95 * n))` tính từ 0, theo quy ước của harness. Kết quả là **172 ms** trên 137 request HTTP 200, khớp `results/baseline.json`. Tỷ lệ thành công là 137/137 và p95 TPOT là 8,58 ms.

**A3.** Error budget là 1% × 30 × 24 × 60 = **432 phút tương đương**. Với 300 request/phút đồng đều, 30 ngày có 12.960.000 request và budget là **129.600 request lỗi**. Khi tải thay đổi, budget theo số request dùng tổng request thực tế.

## Phần B: Resilience dưới chaos

**B1.** Cùng seed 25. Mỗi ô lần lượt ghi success, p95 TTFT và số lượt gọi provider trên mỗi request client. Dấu “—” biểu thị kịch bản có 0 request thành công.

| Thay đổi và nguồn | errors | outage | ratelimit |
|---|---|---|---|
| Starter (`results/before/chaos.json`) | 76,81% / 157 ms / 1,000× | 0,00% / — / 1,000× | 85,19% / 219 ms / 1,000× |
| Retry + phân loại status + backoff (`results/experiments/retry/chaos.json`) | 100,00% / 188 ms / 1,290× | 0,00% / — / 3,000× | 85,19% / 203 ms / 1,000× |
| Thêm circuit breaker (`results/experiments/breaker/chaos.json`) | 100,00% / 188 ms / 1,290× | 0,00% / — / 0,435× | 85,19% / 204 ms / 1,000× |
| Thêm fallback (`results/experiments/fallback/chaos.json`) | 100,00% / 188 ms / 1,290× | 100,00% / 141 ms / 1,435× | 85,19% / 187 ms / 1,074× |
| Bật quota và shedding (`results/chaos.json`) | 100,00% / 172 ms / 1,290× | 100,00% / 156 ms / 1,478× | 85,19% / 172 ms / 1,074× |

**B2.** Retry 502, 503 và 504 vì phản hồi upstream lỗi, quá tải tạm thời hoặc timeout có thể phục hồi ở lượt sau. Ba lượt tối đa trên mỗi model và full jitter hạn chế việc các client đồng loạt dồn thêm tải. 400 và 401 cần sửa request hoặc thông tin xác thực. Với tác vụ có side effect, chỉ retry khi có cơ chế idempotency hoặc bằng chứng lượt trước chưa ghi dữ liệu.

Circuit breaker đếm lỗi liên tiếp theo model, ngừng nhận lời gọi mới khi mở và cho một request thăm dò sau thời gian reset. Gateway gọi `allow()` một lần trước vòng retry của mỗi model, nên request đã được nhận vẫn có thể dùng các lượt đã cấp. Fallback giữ dịch vụ hoạt động khi model chính lỗi, với giả định model nhỏ đáp ứng được mức chất lượng tối thiểu của tác vụ.

**B3.** Quota input token của provider dùng chung theo key giữa hai model và `Retry-After` tối thiểu là 1 giây. So với policy cuối, biến thể bật retry 429 và chờ theo header tăng success từ 85,19% lên 91,36%, kéo p95 TTFT từ 172 lên 2.062 ms, giảm good rate từ 85,19% xuống 81,48% và tăng khuếch đại từ 1,074× lên 1,407×. Vì ưu tiên request hoàn thành trong 800 ms, policy cuối dừng retry khi gặp 429. Gateway vẫn có thể thử fallback một lần theo luồng có sẵn. Nguồn đo là `results/chaos.json` và `results/experiments/retry-429/chaos.json`.

## Phần C: Công bằng giữa tenant và load shedding

**C1.** Từ sáu slot và thời gian giữ slot gần 0,4 s/request, capacity ước lượng khoảng 15 req/s. Quota 9 req/s giới hạn tốc độ của một tenant bắn liên tục. Burst 14 cho phép hấp thụ cụm request ngắn, và giới hạn 12 request đang xử lý áp dụng trên toàn gateway vì ba tenant có thể cùng tiêu burst.

**C2.** Khi đã chạm mức inflight, 503 sớm giải phóng tài nguyên gateway và tránh đưa request vào hàng đợi decode dài. 429 từ token bucket xảy ra trước bước shedding và chặn tenant vượt quota. `shop.good_rate` tăng từ 11,11% lên 91,67%, và p95 TTFT giảm từ 9938 xuống 187 ms. `noisy.good_rate` thay đổi từ 4,92% lên 31,80%. Sau sửa, `noisy` nhận 202 phản hồi 429 và 6 phản hồi 503. Nguồn đo gồm `results/before/fairness.json` và `results/fairness.json`.

**C3.** Ba gateway có ba bucket riêng có thể cấp tới ba lần quota tổng nếu tải phân bố giữa các replica. Dùng Redis với Lua để tính refill và trừ token nguyên tử trên khóa tenant. Tính phí theo input token cộng output token đã dự trù, sau đó đối soát output thực tế. Theo dõi riêng 429 vì quota tenant và 503 vì quá tải toàn hệ thống.

## Phần D: Capacity, đầu gối, Little's law

**D1.** Open-loop lên lịch request độc lập với phản hồi, theo các khoảng đến Poisson. Client vẫn gửi khi hệ thống chậm, nên số đo thể hiện được độ trễ hàng đợi. Bảng đọc từ `results/before/ramp.csv` và `results/ramp.csv`.

| Offered req/s | Goodput starter req/s | Goodput sau req/s |
|---:|---:|---:|
| 4 | 3,5 | 3,5 |
| 8 | 6,33 | 6,33 |
| 12 | 11,83 | 11,83 |
| 16 | 14,33 | 16,5 |
| 20 | 5,67 | 16,17 |
| 24 | 6,5 | 16,5 |
| 28 | 3,0 | 16,67 |

Bậc đầu tiên có good rate dưới 99% là **16 req/s trước và 16 req/s sau**, theo hai tệp `ramp_meta.json`. Ở 28 req/s, goodput là **16,67 req/s**, bằng **100,00%** của peak sau sửa (16,67 req/s).

**D2.** Dùng thời gian xử lý tổng trung bình ở baseline làm xấp xỉ thời gian giữ slot, vì tải nhẹ hơn điểm quá tải. Theo định luật Little, khi có sáu slot bận và thời gian giữ slot trung bình là W, throughput gần 6/W. Từ `results/baseline.requests.jsonl`, `total_ms` trung bình là 398,43 ms, cho ước lượng **15,06 req/s**. Peak goodput đo được là 16,67 req/s. Phép tính chỉ là xấp xỉ vì thời gian đầu cuối gồm cả HTTP và thời gian đợi slot, và mỗi bậc ramp chỉ dài 6 giây.

**D3.** Xấp xỉ **6 replica provider** vì goodput cao nhất ở bậc còn đạt SLO là 11,83 req/s, và cần làm tròn lên 60/11,83. Giả định mỗi replica có sáu slot độc lập và tải chia đều. Triển khai điểm khởi đầu 6 gateway tổng cộng nếu ghép một gateway với mỗi provider. Lab đo cả stack, nên cần đo riêng gateway để chốt số replica độc lập. Khi chạy thật cần kiểm chứng độ cân bằng tải, phân bố token, quota dùng chung của provider, tài nguyên gateway và mức dự phòng sự cố.

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Phần budget tiêu trong cửa sổ dài, giả định tải đều, bằng burn rate × số phút của cửa sổ dài / 43.200. `page-fast` (60 phút / 5 phút, 14,4×) tương ứng **2%**. `page-slow` (360 / 30 phút, 6×) tương ứng **5%**. `ticket-chronic` (4.320 / 360 phút, 1×) tương ứng **10%**. Cả hai cửa sổ phải vượt ngưỡng. Cửa sổ dài tích lũy tác động, cửa sổ ngắn xác nhận sự cố còn diễn ra. Với tải dao động, tác động thực tế phụ thuộc số request trong cửa sổ. `results/alerts.json` ghi page cho `fast_burn` sau 34 phút, `slow_burn` sau 273 phút, ticket cho `chronic` sau 2200 phút và 0 page nhiễu. `blip` và `chronic` đều không phát page.

**E2. Runbook page-fast**

1. Xác nhận thời điểm và hai cửa sổ burn. Mở dashboard availability, TTFT p95, goodput, tỷ lệ 429/503/504 và số lượt gọi upstream trên mỗi request.
2. Trong log request, xem `tenant`, `status`, `reason`, `model`, `fallback`, `attempts` và `ttft_ms`. Dùng `correlation_id` nối log với trace. Đối chiếu thời điểm deploy, sức khỏe từng model và quota theo key.
3. Nếu model chính lỗi, xác nhận fallback phục vụ được rồi chuyển hoặc tăng tỷ trọng fallback qua cấu hình đã kiểm chứng. Nếu 429 tập trung ở một tenant, hạ quota tenant đó. Nếu TTFT và inflight cùng tăng, siết admission phù hợp. Nếu `attempts` tăng mạnh, giảm retry. Thực hiện từng thay đổi và theo dõi tác động.
4. Escalate tới người phụ trách provider nếu cả hai model lỗi hoặc burn cửa sổ ngắn tiếp tục vượt ngưỡng sau một chu kỳ kiểm tra. Đóng incident khi availability và TTFT phục hồi, cửa sổ ngắn ổn định, và nhóm trực đã ghi nhận tác động cùng công việc theo dõi.

**E3. Postmortem mô phỏng — `fast_burn`**

Sự cố bắt đầu phút 7800, có tỷ lệ lỗi mô phỏng 25% trong 60 phút và tiêu 4,66% budget vượt nền. Page xuất hiện ở phút 7834. Lỗi tiêm kết thúc ở phút 7860, theo `results/alerts.json`. Replay không đo thời điểm thao tác giảm thiểu. Nguyên nhân gốc giả định là model chính lỗi upstream trên một phần lưu lượng. Replay mô phỏng tỷ lệ lỗi nên nguyên nhân này cần được kiểm chứng bằng 503/504 theo model và timeline thay đổi nếu sự cố xảy ra thật.

Cảnh báo mới phát page đúng sự cố. Việc cần cải thiện là giảm thời gian xác nhận nguyên nhân và hạn chế request thất bại trong lúc đợi page. Nhóm sở hữu gateway sẽ bổ sung dashboard theo model và giám sát fallback trước đợt triển khai tiếp theo. Nhóm trực SRE sẽ diễn tập runbook, đo thời gian phát hiện và phục hồi, rồi cập nhật theo kết quả diễn tập.

## Ghi chú dùng AI

Codex hỗ trợ triển khai policy, cấu hình alert, chạy lab và soạn báo cáo. Các số liệu được đối chiếu với tệp do harness sinh, p95 được tính lại từ JSONL, và hành vi hook được kiểm tra trực tiếp trong Python. Các giả định về capacity và nguyên nhân sự cố được ghi trong từng mục.
