# Xếp lịch học DTU (không chính thức)

Công cụ gợi ý thời khoá biểu từ dữ liệu **công khai** trên courses.duytan.edu.vn.
Không đăng nhập, không đăng ký, không hỏi tài khoản/mật khẩu.

- Nhập các môn (vd `ENG 357`), chọn điều kiện (hạn chế ca 7h, tránh cơ sở, tránh ngày...).
- Xem các phương án thời khoá biểu, bấm "Đổi" để chọn lớp khác.
- "Tải mã" tải về `ma_mon.txt` (mã chính) và `ma_du_phong.txt` (mã dự phòng).

## Chạy trên máy
    pip install -r requirements.txt
    python app.py          # http://127.0.0.1:8000

## Đưa lên mạng miễn phí (Render)
1. Tạo kho GitHub mới (vd `xep-lich-hoc-dtu`), đưa các file trong thư mục này lên:
   `app.py`, `index.html`, `requirements.txt`, `render.yaml`, `.gitignore`, `README.md`.
2. Vào https://render.com → đăng nhập bằng GitHub → **New → Blueprint** → chọn kho vừa tạo → **Apply**.
   (Hoặc **New → Web Service**: Build `pip install -r requirements.txt`, Start `python app.py`, Plan **Free**.)
3. Chờ build xong, Render cấp link dạng `https://xep-lich-hoc-dtu.onrender.com` → gửi link cho mọi người.

Lưu ý gói miễn phí: không có ai truy cập 15 phút thì server "ngủ", lần mở sau chờ ~30–60 giây.

## Bảo vệ server của trường
- Cache dùng chung: danh mục 6 giờ, lịch lớp 10 phút ("Làm mới" chỉ tải lại khi dữ liệu cũ hơn 2 phút).
- Mọi yêu cầu tới trường xếp hàng, cách nhau ≥ 0,7 giây; mỗi IP tối đa 40 lượt tra môn / 10 phút; tối đa 15 môn / lần.

## Hỗ trợ
Cần hỗ trợ thì liên hệ qua Facebook: https://www.facebook.com/share/1ADZ9v29LL/?mibextid=wwXIfr
