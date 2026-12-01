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
        self.cfg = cfg          # {"rel":[x,y,w,h] (거상 창 기준), "battle":[...], "field":[...]}
        self.state = None       # 확정 상태
        self.cand = None
        self.cand_n = 0
        self.last = {"battle": None, "field": None, "raw": None}

    def ready(self):
        c = self.cfg
        return bool(c.get("rel")) and bool(c.get("battle") or c.get("field"))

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


# ---------------------------------------------------------------- 거상 창 기준 좌표
# 영역은 '거상 창 안쪽(클라이언트 영역) 왼쪽 위'를 (0,0)으로 한 상대 좌표로 저장한다.
# 창을 옮겨도, 2클라가 서로 다른 위치에 있어도 각 클라의 창을 따라가서 같은 부분을 본다.
_w32 = None


def _init_w32():
    global _w32
    if _w32 is not None or os.name != "nt":
        return _w32
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    H = wintypes.HWND
    u.WindowFromPoint.restype = H
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.GetAncestor.restype = H
    u.GetAncestor.argtypes = [H, wintypes.UINT]
    u.IsWindow.argtypes = [H]
    u.IsIconic.argtypes = [H]
    u.IsWindowVisible.argtypes = [H]
    u.GetClientRect.argtypes = [H, ctypes.POINTER(wintypes.RECT)]
    u.ClientToScreen.argtypes = [H, ctypes.POINTER(wintypes.POINT)]
    u.GetWindowThreadProcessId.argtypes = [H, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowTextW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                             ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    _w32 = (ctypes, wintypes, u, k)
    return _w32


def _hv(h):
    return int(h or 0)


def window_pid(hwnd):
    g = _init_w32()
    if not g:
        return 0
    ctypes, wt, u, k = g
    pid = wt.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def window_exe(hwnd):
    g = _init_w32()
    if not g:
        return ""
    ctypes, wt, u, k = g
    h = k.OpenProcess(0x1000, False, window_pid(hwnd))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        n = wt.DWORD(520)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        k.CloseHandle(h)


def window_title(hwnd):
    g = _init_w32()
    if not g:
        return ""
    ctypes, wt, u, k = g
    buf = ctypes.create_unicode_buffer(256)
    u.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def root_window_at(x, y):
    """화면 (x,y)에 있는 최상위 창 핸들"""
    g = _init_w32()
    if not g:
        return 0
    ctypes, wt, u, k = g
    h = u.WindowFromPoint(wt.POINT(int(x), int(y)))
    return _hv(u.GetAncestor(h, 2)) if h else 0   # GA_ROOT


def client_rect(hwnd):
    """창 안쪽 영역의 화면 좌표 (x, y, w, h). 창이 없거나 최소화면 None"""
    g = _init_w32()
    if not g or not hwnd:
        return None
    ctypes, wt, u, k = g
    if not u.IsWindow(hwnd) or u.IsIconic(hwnd):
        return None
    r = wt.RECT()
    if not u.GetClientRect(hwnd, ctypes.byref(r)):
        return None
    p = wt.POINT(0, 0)
    u.ClientToScreen(hwnd, ctypes.byref(p))
    if r.right <= 0 or r.bottom <= 0:
        return None
    return p.x, p.y, r.right, r.bottom


def list_windows(exe):
    """해당 exe의 보이는 최상위 창 목록"""
    g = _init_w32()
    if not g or not exe:
        return []
    ctypes, wt, u, k = g
    out = []
    proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(h, _):
        if u.IsWindowVisible(h) and window_exe(h) == exe:
            out.append(_hv(h))
        return True
    u.EnumWindows(proto(cb), 0)
    return out


def to_relative(abs_rect, client):
    """화면 좌표 영역 → 창 기준 상대 영역 (창 밖으로 나간 부분은 잘라냄). 겹치는 부분이 없으면 None"""
    x, y, w, h = abs_rect
    cx, cy, cw, ch = client
    x0, y0 = max(x, cx), max(y, cy)
    x1, y1 = min(x + w, cx + cw), min(y + h, cy + ch)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    return [x0 - cx, y0 - cy, x1 - x0, y1 - y0]


def to_absolute(rel, client):
    """창 기준 상대 영역 → 지금 화면 좌표 (창 크기 밖은 잘라냄)"""
    rx, ry, rw, rh = rel
    cx, cy, cw, ch = client
    w, h = min(rw, cw - rx), min(rh, ch - ry)
    if w < 8 or h < 8:
        return None
    return cx + rx, cy + ry, w, h


class WindowRegistry:
    """클라 번호 ↔ 거상 창 연결. cfg = settings["windows"] = {"0": {"hwnd", "exe", "title", "last":[x,y]}}
    게임을 다시 켜서 창 핸들이 바뀌면 같은 exe의 창 중 예전 위치와 가장 가까운 창으로 자동 재연결"""

    def __init__(self, cfg, default_exe=""):
        self.cfg = cfg
        self.default_exe = default_exe   # 연결 안 된 클라를 자동으로 붙일 거상 exe 이름
        self._retry = {}

    def bind(self, i, hwnd):
        c = client_rect(hwnd)
        self.cfg[str(i)] = {"hwnd": int(hwnd), "exe": window_exe(hwnd), "title": window_title(hwnd),
                            "last": [c[0], c[1]] if c else [0, 0]}
        # 다른 클라가 같은 창에 연결돼 있었으면 그쪽은 다음에 다시 찾게 함
        for k, v in self.cfg.items():
            if k != str(i) and v.get("hwnd") == int(hwnd):
                v["hwnd"] = 0

    def info(self, i):
        return self.cfg.get(str(i))

    def resolve(self, i):
        """클라 i의 창 핸들 (없으면 0)"""
        import time
        c = self.cfg.get(str(i))
        if not c or not c.get("exe"):
            return self._auto_bind(i)
        h = c.get("hwnd") or 0
        if h and client_rect(h) is not None and window_exe(h) == c["exe"]:
            return h
        if client_rect(h) is None and h and window_exe(h) == c["exe"]:
            return 0                                  # 최소화 상태: 재연결하지 않고 대기
        now = time.monotonic()
        if now - self._retry.get(i, 0) < 3:           # 창 찾기는 3초에 한 번만
            return 0
        self._retry[i] = now
        used = {v.get("hwnd") for k, v in self.cfg.items() if k != str(i)}
        cands = [w for w in list_windows(c["exe"]) if w not in used and client_rect(w)]
        if not cands:
            c["hwnd"] = 0
            return 0
        lx, ly = c.get("last") or (0, 0)
        best = min(cands, key=lambda w: (client_rect(w)[0] - lx) ** 2 + (client_rect(w)[1] - ly) ** 2)
        c["hwnd"] = best
        return best

    def _auto_bind(self, i):
        """연결된 적 없는 클라: 아직 다른 클라에 안 붙은 거상 창 중 가장 왼쪽 창에 자동 연결"""
        import time
        if not self.default_exe:
            return 0
        now = time.monotonic()
        if now - self._retry.get(("auto", i), 0) < 3:
            return 0
        self._retry[("auto", i)] = now
        used = {v.get("hwnd") for k, v in self.cfg.items() if k != str(i)}
        cands = [w for w in list_windows(self.default_exe) if w not in used and client_rect(w)]
        if not cands:
            return 0
        best = min(cands, key=lambda w: (client_rect(w)[0], client_rect(w)[1]))
        self.bind(i, best)
        self.cfg[str(i)]["auto"] = True
        return best

    def abs_rect(self, i, rel):
        """클라 i 창 기준 영역 rel → 지금 화면 좌표. 창을 못 찾거나 최소화면 None"""
        if not rel:
            return None
        h = self.resolve(i)
        cl = client_rect(h) if h else None
        if not cl:
            return None
        c = self.cfg.get(str(i))
        if c is not None:
            c["last"] = [cl[0], cl[1]]
        return to_absolute(rel, cl)
