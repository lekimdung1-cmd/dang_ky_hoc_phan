# -*- coding: utf-8 -*-
"""
Xếp lịch học DTU (công cụ KHÔNG chính thức) — bản web công khai.

Chỉ đọc dữ liệu công khai từ courses.duytan.edu.vn, KHÔNG đăng nhập, KHÔNG đăng ký.
Chạy thử trên máy:   python app.py    -> http://127.0.0.1:8000
Trên Render:         start command:  python app.py   (tự đọc biến môi trường PORT)

Bảo vệ server trường:
- Cache dùng chung cho mọi người: danh mục 6 giờ, lịch lớp 10 phút.
- Mọi yêu cầu tới trường đi qua một hàng đợi, cách nhau tối thiểu 0,7 giây.
- Giới hạn mỗi IP: 40 lượt tra môn / 10 phút.
"""
import html
import json
import os
import re
import socket
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import requests
from bs4 import BeautifulSoup

try:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

THU_MUC = Path(__file__).resolve().parent
GOC = "https://courses.duytan.edu.vn/Modules/academicprogram"
GIO_VN = timezone(timedelta(hours=7))

TTL_DANH_MUC = 6 * 3600
TTL_LOP = 10 * 60
TTL_LAM_MOI_TOI_THIEU = 2 * 60      # "Làm mới" chỉ tải lại nếu dữ liệu cũ hơn 2 phút
GIOI_HAN_IP = (40, 600)             # 40 lượt / 600 giây

phien = requests.Session()
phien.headers["User-Agent"] = "Mozilla/5.0 (lich-hoc-khong-chinh-thuc)"
_khoa_mang = threading.Lock()
_lan_cuoi = [0.0]

# DNS của trường hay không trả lời các máy chủ ở nước ngoài (Render), nên tự phân giải
# qua DNS công cộng, cuối cùng mới dùng IP đã biết. Chứng chỉ HTTPS vẫn được kiểm tra theo tên miền.
TEN_MIEN = "courses.duytan.edu.vn"
IP_DA_BIET = "103.7.177.15"
DNS_CONG_CONG = ("https://dns.google/resolve", "https://cloudflare-dns.com/dns-query")
_ip_truong = [0.0, IP_DA_BIET]          # (hết hạn lúc, ip)
_getaddrinfo_goc = socket.getaddrinfo


def ip_truong():
    if time.time() < _ip_truong[0]:
        return _ip_truong[1]
    for may in DNS_CONG_CONG:
        try:
            r = requests.get(may, params={"name": TEN_MIEN, "type": "A"},
                             headers={"Accept": "application/dns-json"}, timeout=4)
            ip = next((a["data"] for a in r.json().get("Answer", []) if a.get("type") == 1), None)
            if ip:
                _ip_truong[:] = [time.time() + 3600, ip]
                return ip
        except (requests.RequestException, ValueError):
            continue
    _ip_truong[0] = time.time() + 300    # tạm dùng IP gần nhất, 5 phút sau hỏi lại
    return _ip_truong[1]


def _getaddrinfo(host, *a, **k):
    return _getaddrinfo_goc(ip_truong() if host == TEN_MIEN else host, *a, **k)


socket.getaddrinfo = _getaddrinfo


def loai_loi(e):
    """Tên ngắn của lỗi mạng, để biết server vướng ở đâu."""
    if isinstance(e, requests.exceptions.SSLError):
        return "chung_chi"
    if isinstance(e, requests.exceptions.ConnectTimeout):
        return "qua_thoi_gian_ket_noi"
    if isinstance(e, requests.exceptions.ReadTimeout):
        return "truong_tra_loi_cham"
    if isinstance(e, requests.exceptions.HTTPError):
        return f"http_{e.response.status_code}"
    t = str(e)
    for dau, ten in (("NameResolution", "dns"), ("unreachable", "khong_co_duong_mang"),
                     ("refused", "bi_tu_choi"), ("reset", "bi_ngat"), ("RemoteDisconnected", "bi_ngat")):
        if dau in t:
            return ten
    return type(e).__name__


def tai(url, **params):
    """GET tới trường, xếp hàng, cách nhau tối thiểu 0,7 giây."""
    with _khoa_mang:
        cho = 0.7 - (time.time() - _lan_cuoi[0])
        if cho > 0:
            time.sleep(cho)
        params["t"] = int(time.time() * 1000)
        try:
            try:
                r = phien.get(url, params=params, timeout=(8, 25))
            except requests.ConnectionError:            # gồm cả quá thời gian kết nối: thử lại một lần
                time.sleep(1)
                r = phien.get(url, params=params, timeout=(8, 25))
        finally:
            _lan_cuoi[0] = time.time()
    r.raise_for_status()
    r.encoding = "utf-8"
    return r.text


# ---------------------------------------------------------------- cache trong bộ nhớ

_cache = {}
_khoa_cache = threading.Lock()
_khoa_theo_khoa = defaultdict(threading.Lock)   # tránh nhiều người cùng tải một môn


def lay_cache(khoa, ttl, ham, lam_moi=False):
    with _khoa_theo_khoa[khoa]:
        with _khoa_cache:
            muc = _cache.get(khoa)
        tuoi = time.time() - muc[0] if muc else None
        if muc and tuoi < ttl and not (lam_moi and tuoi > TTL_LAM_MOI_TOI_THIEU):
            return muc[1]
        try:
            gt = ham()
        except requests.RequestException:
            if muc:                                     # mất kết nối tới trường: dùng tạm dữ liệu cũ
                return muc[1]
            raise
        with _khoa_cache:
            _cache[khoa] = (time.time(), gt)
            if len(_cache) > 3000:                      # dọn bớt mục cũ nhất
                for k, _ in sorted(_cache.items(), key=lambda x: x[1][0])[:500]:
                    _cache.pop(k, None)
        return gt


# ---------------------------------------------------------------- đọc dữ liệu trường

def sach(t):
    return re.sub(r"\s+", " ", t or "").strip()


def an_toan(t):
    """Làm sạch + escape HTML (giao diện chèn bằng innerHTML)."""
    return html.escape(sach(t), quote=True)


def ds_nam_hoc():
    s = BeautifulSoup(tai(f"{GOC}/ajax/LoadNamHoc.aspx", namhocname="cboNamHoc1", id=1), "html.parser")
    return [{"id": o["value"], "ten": an_toan(o.text)} for o in s.find_all("option") if o["value"] != "0"]


def ds_hoc_ky(nam_hoc):
    s = BeautifulSoup(tai(f"{GOC}/ajax/LoadHocKy.aspx", namhoc=nam_hoc, hockyname="cboHocKy1"), "html.parser")
    return [{"id": o["value"], "ten": an_toan(o.text)} for o in s.find_all("option") if o["value"] != "0"]


def tach_ma_mon(ma):
    m = re.match(r"^\s*([A-Za-z]{2,6}(?:-[A-Za-z]{1,3})?)\s*([0-9]{2,4}[A-Za-z]?)\s*$", ma or "")
    if not m:
        raise ValueError(f"Mã môn không hợp lệ (ví dụ đúng: ENG 357)")
    return m.group(1).upper(), m.group(2).upper()


def tim_course_id(nganh, so, hoc_ky):
    s = BeautifulSoup(tai(f"{GOC}/CourseResultSearch.aspx", discipline=nganh, keyword1=so, hocky=hoc_ky),
                      "html.parser")
    for a in s.find_all("a", href=re.compile(r"courseid=\d+")):
        if sach(a.text).replace(" ", "").upper() == f"{nganh}{so}":
            return re.search(r"courseid=(\d+)", a["href"]).group(1)
    return None


def dong_theo_br(td):
    return [sach(x) for x in td.get_text("\n").split("\n") if sach(x)]


def doc_tuan(chuoi):
    m = re.search(r"(\d+)\s*-+\s*(\d+)", chuoi)
    if m:
        return list(range(int(m.group(1)), int(m.group(2)) + 1))
    m = re.search(r"(\d+)", chuoi)
    return [int(m.group(1))] if m else []


def doc_buoi(td_gio, td_phong, td_dia_diem, tuan):
    phan_hoc, _, phan_huy = td_gio.get_text(" ").partition("Tuần hủy")
    huy = {}
    for thu, so in re.findall(r"(T[2-7]|CN)\s*:\s*Hủy\s*([\d,\s]+)", phan_huy):
        huy[thu] = {int(x) for x in re.findall(r"\d+", so)}
    phong = dong_theo_br(td_phong)
    dia = dong_theo_br(td_dia_diem)
    phut = lambda h: int(h.split(":")[0]) * 60 + int(h.split(":")[1])
    buoi = []
    for i, (thu, bd, kt) in enumerate(re.findall(r"(T[2-7]|CN)\s*:\s*(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", phan_hoc)):
        buoi.append({
            "thu": thu, "bd": phut(bd), "kt": phut(kt), "gio": f"{bd}-{kt}",
            "phong": html.escape(phong[i] if i < len(phong) else (phong[-1] if phong else "")),
            "dia_diem": html.escape(dia[i] if i < len(dia) else (dia[-1] if dia else "")),
            "tuan": [w for w in tuan if w not in huy.get(thu, set())],
        })
    return buoi


def doc_mon(nganh, so, hoc_ky):
    ma_chuan = f"{nganh} {so}"
    bay_gio = datetime.now(GIO_VN).strftime("%d/%m %H:%M")
    cid = tim_course_id(nganh, so, hoc_ky)
    if not cid:
        return {"ma": ma_chuan, "ten": "", "tin_chi": 0, "chua_mo": True, "cap_nhat": bay_gio, "phuong_an": [],
                "ly_do": "Không tìm thấy môn trong học kỳ này (trường chưa mở lớp hoặc sai mã)"}
    s = BeautifulSoup(tai(f"{GOC}/CourseClassResult.aspx", courseid=cid, semesterid=hoc_ky, timespan=hoc_ky),
                      "html.parser")
    ten = ""
    t = s.find("div", class_="title-1")
    if t and ":" in t.text:
        ten = an_toan(t.text.split(":", 1)[1])
    tin_chi = 0
    for span in s.find_all("span", class_="title"):
        if "ĐVHT" in span.text and "Loại" not in span.text:
            m = re.search(r"\d+", span.find_parent("td").find_next_sibling("td").get_text())
            tin_chi = int(m.group()) if m else 0
            break

    nhom = []
    tbody = s.find("tbody")
    for tr in (tbody.find_all("tr", recursive=False) if tbody else []):
        tds = tr.find_all("td", recursive=False)
        if "lop" not in (tr.get("class") or []):
            if tds and "nhom-lop" in (tds[0].get("class") or []):
                nhom.append({"ten": an_toan(tds[0].text), "lop": []})
            continue
        if len(tds) < 12:
            continue
        if not nhom:
            nhom.append({"ten": "", "lop": []})
        tuan = doc_tuan(sach(tds[5].text))
        cho = sach(tds[3].text)
        nhom[-1]["lop"].append({
            "ten_lop": an_toan(tds[0].text),
            "ma_dk": re.sub(r"[^A-Za-z0-9]", "", sach(tds[1].text)),
            "loai": an_toan(tds[2].text),
            "cho_con": html.escape(cho),
            "het_cho": "hết" in cho.lower() or (re.fullmatch(r"-?\d+", cho) is not None and int(cho) <= 0),
            "tuan": f"{tuan[0]}-{tuan[-1]}" if tuan else "",
            "buoi": doc_buoi(tds[6], tds[7], tds[8], tuan),
            "giang_vien": an_toan(tds[9].text),
            "tinh_trang": sach(tds[10].text),
        })

    phuong_an = []
    for n in nhom:
        di_kem = [l for l in n["lop"] if not l["ma_dk"]]
        for l in n["lop"]:
            if not l["ma_dk"]:
                continue
            cac_lop = di_kem + [l]
            phuong_an.append({
                "ma_dk": l["ma_dk"], "nhom": n["ten"],
                "ten_lop": " + ".join(x["ten_lop"] for x in cac_lop),
                "het_cho": any(x["het_cho"] for x in cac_lop),
                "cho_con": " / ".join(f'{x["loai"]}: {x["cho_con"]}' for x in cac_lop),
                "giang_vien": ", ".join(dict.fromkeys(x["giang_vien"] for x in cac_lop if x["giang_vien"])),
                "buoi": [dict(b, loai=x["loai"], ten_lop=x["ten_lop"], tuan_hoc=x["tuan"])
                         for x in cac_lop for b in x["buoi"]],
            })
    kq = {"ma": ma_chuan, "ten": ten, "tin_chi": tin_chi, "cap_nhat": bay_gio, "phuong_an": phuong_an}
    if not phuong_an:
        kq.update(chua_mo=True, ly_do="Môn có trong danh mục nhưng chưa có lớp nào có mã đăng ký")
    return kq


def lay_mon(ma, hoc_ky, lam_moi=False):
    if not re.fullmatch(r"\d{1,4}", hoc_ky or ""):
        raise ValueError("Học kỳ không hợp lệ")
    nganh, so = tach_ma_mon(ma)
    # môn "chưa mở" chỉ cache 2 phút để sớm thấy khi trường mở lớp
    kq = lay_cache(f"mon:{hoc_ky}:{nganh}{so}", TTL_LOP, lambda: doc_mon(nganh, so, hoc_ky), lam_moi)
    if kq.get("chua_mo"):
        with _khoa_cache:
            t, v = _cache[f"mon:{hoc_ky}:{nganh}{so}"]
            _cache[f"mon:{hoc_ky}:{nganh}{so}"] = (min(t, time.time() - TTL_LOP + 120), v)
    return kq


# ---------------------------------------------------------------- giới hạn theo IP

_luot_ip = defaultdict(deque)
_khoa_ip = threading.Lock()


def qua_gioi_han(ip):
    so, giay = GIOI_HAN_IP
    now = time.time()
    with _khoa_ip:
        dq = _luot_ip[ip]
        while dq and now - dq[0] > giay:
            dq.popleft()
        if len(dq) >= so:
            return True
        dq.append(now)
        if len(_luot_ip) > 20000:
            _luot_ip.clear()
    return False


# ---------------------------------------------------------------- web server

class XuLy(BaseHTTPRequestHandler):
    server_version = "LichHoc"

    def log_message(self, fmt, *a):
        pass

    def ip(self):
        # Render đặt IP thật của người dùng ở X-Forwarded-For
        return (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()

    def tra(self, obj, ma=200, loai="application/json; charset=utf-8", cache=None):
        body = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(ma)
        self.send_header("Content-Type", loai)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if cache:
            self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/index.html"):
                self.tra((THU_MUC / "index.html").read_bytes(), loai="text/html; charset=utf-8", cache="no-cache")
            elif u.path == "/healthz":
                self.tra({"ok": True})
            elif u.path == "/api/nam_hoc":
                self.tra(lay_cache("nam_hoc", TTL_DANH_MUC, ds_nam_hoc), cache="max-age=600")
            elif u.path == "/api/hoc_ky":
                nh = q.get("nam_hoc", "")
                if not re.fullmatch(r"\d{1,4}", nh):
                    raise ValueError("Năm học không hợp lệ")
                self.tra(lay_cache(f"hoc_ky:{nh}", TTL_DANH_MUC, lambda: ds_hoc_ky(nh)), cache="max-age=600")
            elif u.path == "/api/mon":
                if qua_gioi_han(self.ip()):
                    self.tra({"loi": "Bạn tra cứu quá nhanh, vui lòng đợi vài phút rồi thử lại."}, 429)
                    return
                self.tra(lay_mon(q.get("ma", ""), q.get("hoc_ky", ""), q.get("lam_moi") == "1"))
            else:
                self.tra({"loi": "Không có trang này"}, 404)
        except ValueError as e:
            self.tra({"loi": str(e)}, 400)
        except requests.RequestException as e:
            print("Lỗi mạng tới trường:", loai_loi(e), e, flush=True)
            self.tra({"loi": "Không kết nối được trang của trường, thử lại sau.", "nguyen_nhan": loai_loi(e)}, 502)
        except Exception:
            self.tra({"loi": "Lỗi máy chủ"}, 500)


def main():
    cong = int(os.environ.get("PORT", 8000))
    host = "0.0.0.0" if "PORT" in os.environ else "127.0.0.1"
    sv = ThreadingHTTPServer((host, cong), XuLy)
    sv.daemon_threads = True
    print(f"Đang chạy tại http://{host}:{cong}", flush=True)
    sv.serve_forever()


if __name__ == "__main__":
    main()
