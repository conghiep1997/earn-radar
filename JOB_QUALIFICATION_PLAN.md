# Kế hoạch triển khai: ưu tiên task nhận bounty, ẩn job cần phỏng vấn

## Quyết định sản phẩm

- Token được giới hạn trong danh sách BTC, ETH, BNB, XRP, SOL, TRX, DOGE, ADA, LINK, LTC và USDT, USDC, DAI, PYUSD, USDS, FDUSD; không hỗ trợ token tùy ý theo contract. Thiếu định giá/thanh khoản hoặc cần chi trước giữ `review_needed`.

- Bỏ `priority_score` khỏi logic quyết định record nào được hiển thị, thông báo hoặc xếp trước. Trường cũ có thể giữ trong DB để tương thích nhưng không dùng cho luồng mới.
- Mặc định chỉ hiển thị cơ hội có thể bắt đầu làm task trực tiếp và nhận khoản trả đã công bố sau khi deliverable được chấp nhận; ưu tiên GitHub issue/bounty sửa lỗi.
- Tạm ẩn job tuyển dụng phải nộp CV, trải qua quy trình ứng tuyển, hoặc có phỏng vấn trực tiếp. Người dùng có thể xem nhóm ẩn bằng tùy chọn riêng.
- Không tự xóa dữ liệu cũ. Không coi tiền thưởng cuộc thi là khoản trả chắc chắn; không coi token/điểm là USD nếu chưa xác định được giá trị.

## Quy tắc để vào danh sách “Có thể làm ngay”

Opportunity phải đạt tất cả điều kiện sau:

1. **Có thể bắt đầu làm ngay:** task có deliverable, tiêu chí nghiệm thu và cách gửi kết quả rõ ràng; không đòi CV, vòng tuyển dụng hoặc phỏng vấn nói.
2. **Tiền trả được xác nhận:** bounty từ `$5` hoặc hourly rate từ `$5/giờ` theo cấu hình dự án. Với bounty, reward phải là khoản trả cho task được chấp nhận, không chỉ là tổng prize pool/“up to”/xổ số/leaderboard.
3. **Kỹ năng phù hợp:** khớp ít nhất một `target_stack` của người dùng.
4. **Không phải trả trước:** không yêu cầu phí tham gia, tiền nạp, mua credits, trả phí API hoặc chi tiền on-chain để đủ điều kiện.
5. **Còn mở:** kiểm tra lại trạng thái GitHub `OPEN` trước khi đề xuất bắt đầu hoặc chuẩn bị workspace. Listing ngoài GitHub cần trạng thái còn nhận submission và deadline chưa qua.
6. **Không mơ hồ:** nếu thiếu thông tin về tiền, cách nộp, phí hoặc quy trình, đưa sang “Cần xem lại”, không tự đưa vào danh sách chính.

## Nhóm hiển thị

- `action_now`: task bounty/fixed deliverable có thể làm async, trả tiền đã xác nhận, không cần tuyển dụng hoặc chi trước, khớp stack và còn mở.
- `hidden_application`: công việc dài hạn/nhân viên hoặc gig phải gửi CV/ứng tuyển/phỏng vấn; ẩn mặc định theo yêu cầu hiện tại.
- `review_needed`: chưa rõ reward thực nhận, fee, yêu cầu đầu vào, deadline, stack hoặc cách nghiệm thu.
- `closed_or_expired`: issue đã đóng hoặc listing hết hạn; không hiển thị trong danh sách làm ngay.

Không dùng điểm số, trọng số hay ngưỡng score trong các quyết định này. Thứ tự `action_now` là ngày mở mới nhất trước, sau đó reward đã xác nhận lớn hơn trước; không cộng điểm.

## Kế hoạch triển khai

1. **Mô hình dữ liệu và migration**
   - Thêm loại cơ hội, trạng thái hành động, reward/currency có cấu trúc, yêu cầu ứng tuyển/phỏng vấn, chi phí upfront, deadline và lý do phân loại.
   - Legacy rows mặc định vào `review_needed` cho đến khi đủ dữ liệu để phân loại lại; không tự tin cậy `priority_score` cũ.
   - Giữ status làm việc của người dùng, `notified_at` và payload nguồn trong quá trình migration.

2. **Phân tích reward và tiền tệ chính xác**
   - Chỉ nhận reward xuất hiện trong ngữ cảnh cụ thể như `Reward`, `Bounty`, `Fixed price` hoặc API field tương ứng; không lấy nhầm con số từ nội dung tùy ý.
   - Chuẩn hóa USD và stablecoin neo USD có ghi rõ. Token khác, sats, points và prize pool cạnh tranh phải được giữ nguyên currency/loại payout, không quy đổi ngầm.
   - Bounty token được phép vào `action_now` khi số lượng tài sản rõ ràng, định danh được nguồn độc lập xác minh, giá quy đổi ít nhất $5 còn hiệu lực, đủ thanh khoản và không cần chi trước. Dùng CoinGecko với giá tối đa 15 phút tuổi và volume 24h ít nhất $100,000 hoặc 1,000 lần giá trị bounty (lấy mức lớn hơn); volume là chỉ dấu thanh khoản, không đảm bảo giá khớp lệnh. Thiếu dữ liệu hoặc API lỗi giữ `review_needed`.
   - Sửa parser tránh lỗi đọc `10 USDC` thành `$925`; các listing/mirror trùng cùng một task phải được gộp hoặc đánh dấu trùng.

3. **Phân loại quy trình làm việc**
   - GitHub bounty/task: xác nhận deliverable, reward, nghiệm thu, fee và trạng thái issue.
   - Job board: nếu yêu cầu CV/ứng tuyển/phỏng vấn thì `hidden_application`.
   - Contest/leaderboard: `review_needed` hoặc loại khỏi danh sách chính nếu không có khoản trả đảm bảo; yêu cầu nạp vốn/credits/chi phí on-chain thì loại khỏi `action_now`.
   - Không suy luận “không có phí” chỉ vì mô tả không nhắc tới phí.

4. **CLI/list/notifier**
   - Mặc định `list` chỉ hiện `action_now`, không sort/filter bằng `priority_score`.
   - Thêm bộ lọc chọn nhóm như `--show-hidden`, `--category` và cách xem lý do `review_needed`.
   - Alert chỉ gửi `action_now`; thông báo hiển thị reward, currency, điều kiện nghiệm thu và link nguồn.
   - Scan báo số lượng theo nhóm cùng lý do, ví dụ thiếu reward, không khớp stack, yêu cầu nộp CV, upfront fee, đã đóng.

5. **Xác minh trước khi bắt đầu**
   - GitHub issue được refresh và phải còn `OPEN` trước khi tạo kế hoạch sửa code/clone.
   - Listing hết hạn hoặc không xác minh được điều khoản không được gắn `action_now`.
   - Không tự gửi CV, comment, proposal, application hoặc nộp task thay người dùng.

## Đánh giá snapshot cơ hội mới trong DB

Đánh giá dưới đây dựa trên DB local được scan ngày `2026-12-14`; đây là sàng lọc sơ bộ, không xác nhận trạng thái mở hiện tại hay đảm bảo chủ dự án sẽ trả tiền.

| Cơ hội | Nhận định | Phân loại hiện tại |
|---|---|---|
| GitHub `opencodeiiita/lumen-browser#2` — tìm và báo lỗi, ghi `30 points` | Task async có vẻ làm trực tiếp được, nhưng points không phải reward USD xác nhận | `review_needed`, không vào làm ngay |
| GitHub `bshelby88/raen-bounties#37` — Python x402 client | DB ghi `$0.01`, cần kiểm tra lại điều kiện thanh toán và chi phí giao dịch; thấp hơn ngưỡng `$5` | Ẩn khỏi danh sách chính |
| GitHub bounty-plaza/SIC-escrow — các task 10–15 USDC | DB có mirror ghi sai `$925` trong khi body ghi `10–15 USDC`; đạt ngưỡng `$5` nhưng còn cần xác minh điều khoản, có yêu cầu build/test web3 và nghiệm thu | `review_needed`; sửa parser và dedupe trước |
| GitHub `Ikalus1988/MisakaNet#6664` — trả lời 4 câu hỏi | Không thấy reward xác nhận trong record; không phải bug-fix bounty rõ ràng | `review_needed` |
| RemoteOK/WWR/HN và các job tuyển dụng trong DB | Dạng tuyển dụng dài hạn; hiện không có hourly rate đáng tin trong record và nhiều khả năng cần ứng tuyển | `hidden_application` |
| Reddit `[Hiring] Web Developer Needed for Final Website Updates | $70 Fixed` | DB có mức `$70`, nhưng payload mô tả trống; chưa xác minh còn mở, có cần phỏng vấn/phí hay điều khoản nghiệm thu | `review_needed`, chưa thể khẳng định làm ngay |
| Superteam Earn — OOBE autonomous capital agent | Bounty cạnh tranh `$500`, nhưng trang yêu cầu nạp ít nhất `20 USDC`; không đảm bảo có thưởng | Loại khỏi `action_now` vì có chi phí upfront và payout không chắc chắn |

**Kết luận từ snapshot:** chưa có opportunity nào được xác nhận đủ điều kiện `action_now`. Có task async tiềm năng, nhưng những mục có thể sửa code đang thiếu reward đủ ngưỡng, bị ghi sai tiền, không phải tiền mặt, hoặc yêu cầu chi trước. Job `$70` fixed-price cần lấy nội dung và xác minh trực tiếp trước khi đề xuất làm.

## Tiêu chí nghiệm thu implementation

- Không còn nhánh quyết định `eligible`, thứ tự list hoặc notifier dựa trên `priority_score`.
- Job yêu cầu CV/phỏng vấn bị ẩn mặc định; có cách mở nhóm ẩn.
- Chỉ task có deliverable async, payout đã xác nhận đạt ngưỡng, stack phù hợp, không phí upfront và còn mở mới vào `action_now`.
- Contest/prize pool không được biểu diễn như khoản trả chắc chắn.
- Parser không biến token/points/sats thành USD tùy tiện; test có case `10 USDC` không thành `$925`.
- Legacy records chưa đủ thông tin nằm trong `review_needed`, không bị xóa và không phát alert.
- Có test migration, phân loại, sort không score, list mặc định/nhóm ẩn, notifier và xác minh trạng thái.
- Chạy toàn bộ test suite và thực hiện review độc lập trước khi báo hoàn tất theo `AGENTS.md`.
