# `earn-radar` — Upgrade Plan (v0.2+)

1. **Source-URL Unwrapping (Đã triển khai):**
   - Tự động bóc tách `Source URL` / `Original` / `Enlace` từ các repo tổng hợp (`bounty-plaza`, `bounty-bot`) để trỏ thẳng về issue gốc chính chủ.
2. **Exact-Timing Auto-Scan:**
   - Dùng `cron-job.org` (free) gọi `workflow_dispatch` trên `conghiep1997/earn-radar` mỗi 10 phút để khắc phục độ trễ của GitHub Actions `schedule`.
3. **Telegram Rate-Limit Guard:**
   - Thêm delay nhỏ (`0.5s`) hoặc gộp digest khi có nhiều alert để tránh `Telegram HTTP 429`.
4. **Full Status CLI:**
   - Bổ sung lệnh `earn-radar status <id> <shortlisted|submitted|lost>` để cập nhật vòng đời bounty nhanh từ terminal.
