# -*- coding: utf-8 -*-
"""화면 일부를 캡처해서 '전투 화면'인지 '필드 화면'인지 판별 (게임 메모리 접근 없음)"""
import os

GRID_X, GRID_Y = 16, 8   # 영역을 16x8 칸으로 나눠 칸별 평균색 비교


# ---------------------------------------------------------------- Windows 화면 캡처 (GDI)
_gdi = None


def _init_gdi():
    global _gdi
    if _gdi is not None or os.name != "nt":
        return _gdi
    import ctypes
    from ctypes import wintypes
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    vp = ctypes.c_void_p
    u.GetDC.restype = vp
    u.GetDC.argtypes = [vp]
    u.ReleaseDC.argtypes = [vp, vp]
    g.CreateCompatibleDC.restype = vp
    g.CreateCompatibleDC.argtypes = [vp]
    g.CreateCompatibleBitmap.restype = vp
    g.CreateCompatibleBitmap.argtypes = [vp, ctypes.c_int, ctypes.c_int]
    g.SelectObject.restype = vp
    g.SelectObject.argtypes = [vp, vp]
    g.BitBlt.argtypes = [vp, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         vp, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    g.GetDIBits.argtypes = [vp, vp, wintypes.UINT, wintypes.UINT, vp, vp, wintypes.UINT]
    g.DeleteObject.argtypes = [vp]
    g.DeleteDC.argtypes = [vp]

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    _gdi = (ctypes, u, g, BIH)
    return _gdi


def grab(x, y, w, h):
    """화면 (x,y,w,h) 영역 → BGRA bytes. 실패 시 None"""
    gd = _init_gdi()
    if not gd or w <= 0 or h <= 0:
        return None
    ctypes, u, g, BIH = gd
    hdc = u.GetDC(None)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    old = g.SelectObject(mdc, bmp)
    try:
        g.BitBlt(mdc, 0, 0, w, h, hdc, x, y, 0x00CC0020)  # SRCCOPY
        bi = BIH()
        bi.biSize = ctypes.sizeof(BIH)
        bi.biWidth, bi.biHeight, bi.biPlanes, bi.biBitCount = w, -h, 1, 32
        buf = ctypes.create_string_buffer(w * h * 4)
        if not g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0):
            return None
        return buf.raw
    finally:
        g.SelectObject(mdc, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mdc)
        u.ReleaseDC(None, hdc)


def virtual_screen():
    """여러 모니터 전체 영역 (x, y, w, h)"""
    if os.name != "nt":
        return 0, 0, 1920, 1080
    import ctypes
    m = ctypes.windll.user32.GetSystemMetrics
    return m(76), m(77), m(78), m(79)


def set_dpi_aware():
    """고해상도 배율(125%, 150%)에서 좌표가 어긋나지 않도록"""
    if os.name != "nt":
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------- 비교
def thumbnail(buf, w, h, gx=GRID_X, gy=GRID_Y):
    """BGRA bytes → 칸별 평균 (R,G,B) 리스트 길이 gx*gy*3"""
    out = []
    step = max(1, min(w // (gx * 6), h // (gy * 6)) or 1)
    for cy in range(gy):
        y0, y1 = cy * h // gy, max(cy * h // gy + 1, (cy + 1) * h // gy)
        for cx in range(gx):
            x0, x1 = cx * w // gx, max(cx * w // gx + 1, (cx + 1) * w // gx)
            r = gg = b = n = 0
            for yy in range(y0, y1, step):
                row = yy * w * 4
                for xx in range(x0, x1, step):
                    i = row + xx * 4
                    b += buf[i]
                    gg += buf[i + 1]
                    r += buf[i + 2]
                    n += 1
            n = n or 1
            out += [r // n, gg // n, b // n]
    return out


def diff(a, b):
    """칸별 평균색 차이 (0=같음, 255=정반대)"""
    if not a or not b or len(a) != len(b):
        return 999.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def capture_thumb(rect):
    x, y, w, h = rect
    buf = grab(x, y, w, h)
    return thumbnail(buf, w, h) if buf else None


class Detector:
    """클라 1개의 감지 상태. update() 가 'battle'/'field' 상태 확정 시 전환을 돌려줌"""

    def __init__(self, cfg):
        self.cfg = cfg          # {"rect":[x,y,w,h], "battle":[...], "field":[...]}
        self.state = None       # 확정 상태
        self.cand = None
        self.cand_n = 0
        self.last = {"battle": None, "field": None, "raw": None}

    def ready(self):
        c = self.cfg
        return bool(c.get("rect")) and bool(c.get("battle") or c.get("field"))

    def classify(self, thumb, max_diff, single_th):
        db = diff(thumb, self.cfg.get("battle"))
        df = diff(thumb, self.cfg.get("field"))
        self.last.update(battle=db, field=df)
        has_b, has_f = bool(self.cfg.get("battle")), bool(self.cfg.get("field"))
        if has_b and has_f:
            if min(db, df) > max_diff:
                return None             # 둘 다 아님 (창 가림/최소화 등)
            return "battle" if db < df else "field"
        if has_b:
            return "battle" if db <= single_th else "field"
        return "field" if df <= single_th else "battle"

    def update(self, thumb, max_diff=45, single_th=20, confirm=3):
        raw = self.classify(thumb, max_diff, single_th) if thumb else None
        self.last["raw"] = raw
        if raw is None:
            self.cand, self.cand_n = None, 0
            return None
        if raw == self.cand:
            self.cand_n += 1
        else:
            self.cand, self.cand_n = raw, 1
        if self.cand_n >= confirm and raw != self.state:
            prev, self.state = self.state, raw
            return (prev, raw)
        return None
