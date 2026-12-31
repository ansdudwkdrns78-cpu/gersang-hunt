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


def region_visible(hwnd, x, y, w, h):
    """영역이 그 거상 창에 의해 실제로 보이는지 (다른 창·이 프로그램 창에 가려졌으면 False)"""
    g = _init_w32()
    if not g or not hwnd:
        return True
    ctypes, wt, u, k = g
    u.WindowFromPoint.argtypes = [wt.POINT]
    u.WindowFromPoint.restype = wt.HWND
    u.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    u.GetAncestor.restype = wt.HWND
    for fx in (0.03, 0.5, 0.97):
        for fy in (0.1, 0.5, 0.9):
            hw = u.WindowFromPoint(wt.POINT(int(x + w * fx), int(y + h * fy)))
            if not hw or _hv(u.GetAncestor(hw, 2)) != _hv(hwnd):      # GA_ROOT
                return False
    return True


def grab_window(hwnd, x, y, w, h):
    """거상 창 hwnd 의 화면 영역 (x,y,w,h). 영역이 그대로 보이면 화면에서, 다른 창에 가려졌으면
    창 자체를 그려 받아서(PrintWindow) 가져옴 → 가려져도 다른 창 글자를 읽지 않음. 못 받으면 None"""
    if not hwnd:
        return grab(x, y, w, h)
    try:
        if region_visible(hwnd, x, y, w, h):
            return grab(x, y, w, h)
    except Exception:
        return grab(x, y, w, h)
    return _print_window(hwnd, x, y, w, h)


def _print_window(hwnd, x, y, w, h):
    gd, g32 = _init_gdi(), _init_w32()
    if not gd or not g32 or w <= 0 or h <= 0:
        return None
    ctypes, u, g, BIH = gd
    wt = g32[1]
    cl = client_rect(hwnd)
    if not cl:
        return None
    cw, ch = cl[2], cl[3]
    u.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
    hdc = u.GetDC(None)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, cw, ch)
    old = g.SelectObject(mdc, bmp)
    try:
        if not u.PrintWindow(hwnd, mdc, 3):                  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            return None
        ox, oy = x - cl[0], y - cl[1]
        if ox < 0 or oy < 0 or ox + w > cw or oy + h > ch:
            return None
        mdc2 = g.CreateCompatibleDC(hdc)
        bmp2 = g.CreateCompatibleBitmap(hdc, w, h)
        old2 = g.SelectObject(mdc2, bmp2)
        try:
            g.BitBlt(mdc2, 0, 0, w, h, mdc, ox, oy, 0x00CC0020)
            bi = BIH()
            bi.biSize = ctypes.sizeof(BIH)
            bi.biWidth, bi.biHeight, bi.biPlanes, bi.biBitCount = w, -h, 1, 32
            buf = ctypes.create_string_buffer(w * h * 4)
            if not g.GetDIBits(mdc2, bmp2, 0, h, buf, ctypes.byref(bi), 0):
                return None
            raw = buf.raw
        finally:
            g.SelectObject(mdc2, old2)
            g.DeleteObject(bmp2)
            g.DeleteDC(mdc2)
        if max(raw[::4][::37] or b"\0") < 8 and max(raw[1::4][::37] or b"\0") < 8:
            return None                                       # 새까만 그림 = 이 창은 그려 받기가 안 됨
        return raw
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


def capture_thumb(rect, hwnd=None):
    x, y, w, h = rect
    buf = grab_window(hwnd, x, y, w, h)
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


def _pid_alive(pid):
    """그 프로세스가 아직 살아 있는지"""
    g = _init_w32()
    if not g or not pid:
        return False
    ctypes, wt, u, k = g
    try:
        k.OpenProcess.restype = wt.HANDLE
        h = k.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = wt.DWORD()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259               # STILL_ACTIVE
    except Exception:
        return False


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


def list_windows_titled(title):
    """제목이 정확히 같은 보이는 최상위 창 (게임 프로그램 이름을 못 읽을 때 대신 쓰는 방법)"""
    g = _init_w32()
    if not g or not title:
        return []
    ctypes, wt, u, k = g
    out = []
    proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(h, _):
        if u.IsWindowVisible(h) and window_title(h) == title:
            out.append(_hv(h))
        return True
    u.EnumWindows(proto(cb), 0)
    return out


def game_window_report(exe, title="Gersang"):
    """진단용: 화면에 있는 거상 창들 (핸들, pid, 프로그램 이름 읽기 결과, 크기)"""
    rows = []
    for h in set(list_windows(exe)) | set(list_windows_titled(title)):
        rows.append(f"창{h} pid{window_pid(h)} exe='{window_exe(h)}' 제목='{window_title(h)}' 영역={client_rect(h)}")
    return rows or ["거상 창을 하나도 못 찾음"]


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
                            "pid": window_pid(hwnd), "last": [c[0], c[1]] if c else [0, 0]}
        # 다른 클라가 같은 창에 연결돼 있었으면 그쪽은 다음에 다시 찾게 함
        for k, v in self.cfg.items():
            if k != str(i) and v.get("hwnd") == int(hwnd):
                v["hwnd"] = 0

    def info(self, i):
        return self.cfg.get(str(i))

    def _used(self, i):
        """다른 클라가 쓰는 창 핸들·프로세스 번호"""
        hs, ps = set(), set()
        for k, v in self.cfg.items():
            if k != str(i) and isinstance(v, dict):
                if v.get("hwnd"):
                    hs.add(v.get("hwnd"))
                if v.get("pid") and v.get("hwnd"):
                    ps.add(v.get("pid"))
        return hs, ps

    def resolve(self, i):
        """클라 i의 창 핸들 (없으면 0).
        창은 '프로세스 번호(pid)'로 묶어 둠 → 창 위치를 옮겨도·잠깐 확인이 실패해도 1번·2번 클라 창이 서로 바뀌지 않음.
        게임을 다시 켜서 pid가 바뀐 경우에만 예전 위치와 가장 가까운 창으로 다시 연결"""
        import time
        c = self.cfg.get(str(i))
        if not c or not c.get("exe"):
            return self._auto_bind(i)
        h = c.get("hwnd") or 0
        pid = c.get("pid") or 0
        if h and window_alive(h):
            hp = window_pid(h)
            if not pid and hp:
                c["pid"] = pid = hp                    # 예전 설정(pid 없음) → 지금 창의 pid 기억
            if not pid or hp == pid:
                self.__dict__.get("_wait_since", {}).pop(i, None)
                return h if client_rect(h) is not None else 0   # 최소화면 0 (재연결하지 않고 대기)
        now = time.monotonic()
        if now - self._retry.get(i, 0) < 3:           # 창 찾기는 3초에 한 번만
            return 0
        self._retry[i] = now
        used_h, used_p = self._used(i)
        found = list_windows(c["exe"])
        if not found and c.get("title"):              # 프로그램 이름을 못 읽는 경우(보안 프로그램 등) → 창 제목으로
            found = list_windows_titled(c["title"])
        wins = [w for w in found if w not in used_h and client_rect(w)]
        same = [w for w in wins if pid and window_pid(w) == pid]
        if same:                                      # 같은 게임(프로세스)의 다른 창 → 그 창으로
            self.__dict__.get("_wait_since", {}).pop(i, None)
            c["hwnd"] = same[0]
            return same[0]
        if pid and _pid_alive(pid):                   # 게임은 살아 있는데 창이 잠깐 안 보임 → 잠깐만 기다림
            ws = self.__dict__.setdefault("_wait_since", {})
            t0 = ws.setdefault(i, now)
            free = [w for w in wins if window_pid(w) not in used_p]
            if now - t0 < 10 or not free:             # 10초 넘게 창이 없고, 새 거상 창이 있으면 그 창으로 다시 연결
                return 0                              # (예전 게임 프로세스가 창 없이 남아 있는 경우)
        self.__dict__.get("_wait_since", {}).pop(i, None)
        cands = [w for w in wins if window_pid(w) not in used_p]
        if not cands:
            c["hwnd"] = 0
            return 0
        lx, ly = c.get("last") or (0, 0)
        best = min(cands, key=lambda w: (client_rect(w)[0] - lx) ** 2 + (client_rect(w)[1] - ly) ** 2)
        c["hwnd"] = best
        c["pid"] = window_pid(best)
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
        used_h, used_p = self._used(i)
        found = list_windows(self.default_exe) or list_windows_titled("Gersang")
        cands = [w for w in found if w not in used_h and window_pid(w) not in used_p and client_rect(w)]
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


# ───────── 거상 창 위치 고정 ─────────
GRID = [["좌측 위", "위 가운데", "우측 위"],
        ["좌측 가운데", "가운데", "우측 가운데"],
        ["좌측 아래", "아래 가운데", "우측 아래"]]
POSITIONS = [p for row in GRID for p in row]


def monitors():
    """모니터 목록 [(x, y, w, h) 작업영역(작업표시줄 제외)], 주 모니터가 맨 앞"""
    g = _init_w32()
    if not g:
        return []
    ctypes, wt, u, k = g

    class MI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
    out = []
    proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

    def cb(hm, hdc, rc, lp):
        mi = MI()
        mi.cbSize = ctypes.sizeof(MI)
        if u.GetMonitorInfoW(hm, ctypes.byref(mi)):
            r = mi.rcWork
            out.append((bool(mi.dwFlags & 1), r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True
    u.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.c_void_p]
    u.EnumDisplayMonitors(None, None, proto(cb), 0)
    out.sort(key=lambda m: (not m[0], m[1], m[2]))     # 주 모니터 먼저, 나머지는 왼쪽부터
    return [m[1:] for m in out]


def _frame(hwnd):
    """(창 전체 사각형, 보이는 테두리 사각형) — Win10/11의 투명 테두리 보정용"""
    g = _init_w32()
    ctypes, wt, u, k = g
    r = wt.RECT()
    u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    if not u.GetWindowRect(hwnd, ctypes.byref(r)):
        return None, None
    full = (r.left, r.top, r.right, r.bottom)
    vis = full
    try:
        v = wt.RECT()
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 9, ctypes.byref(v), ctypes.sizeof(v)) == 0:
            vis = (v.left, v.top, v.right, v.bottom)
    except Exception:
        pass
    return full, vis


def target_pos(hwnd, pos, mon):
    """창을 모니터 mon 의 pos 위치에 붙일 때 창 왼쪽 위 좌표 (크기는 그대로)"""
    ms = monitors()
    if not ms or pos not in POSITIONS:
        return None
    mx, my, mw, mh = ms[mon] if 0 <= mon < len(ms) else ms[0]
    full, vis = _frame(hwnd)
    if not full:
        return None
    vw, vh = vis[2] - vis[0], vis[3] - vis[1]
    if "좌측" in pos:
        vx = mx
    elif "우측" in pos:
        vx = mx + mw - vw
    else:
        vx = mx + (mw - vw) // 2
    if "위" in pos:
        vy = my
    elif "아래" in pos:
        vy = my + mh - vh
    else:
        vy = my + (mh - vh) // 2
    return vx - (vis[0] - full[0]), vy - (vis[1] - full[1])   # 보이는 테두리가 모니터 가장자리에 딱 붙게


def place_window(hwnd, pos, mon):
    """창 이동. 이미 그 자리면 아무것도 안 함. 움직였으면 True"""
    g = _init_w32()
    if not g or not hwnd:
        return False
    ctypes, wt, u, k = g
    if u.IsIconic(hwnd):
        return False                                  # 최소화된 창은 건드리지 않음
    t = target_pos(hwnd, pos, mon)
    full, _ = _frame(hwnd)
    if not t or not full or (abs(full[0] - t[0]) <= 1 and abs(full[1] - t[1]) <= 1):
        return False
    u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
    SWP = 0x0001 | 0x0004 | 0x0010                    # NOSIZE | NOZORDER | NOACTIVATE
    return bool(u.SetWindowPos(hwnd, None, int(t[0]), int(t[1]), 0, 0, SWP))


def window_frame(hwnd):
    """화면에 보이는 창 테두리 (x0, y0, x1, y1), 못 구하면 None"""
    if not _init_w32() or not hwnd:
        return None
    try:
        return _frame(hwnd)[1]
    except Exception:
        return None


def foreground_window():
    g = _init_w32()
    if not g:
        return 0
    ctypes, wt, u, k = g
    u.GetForegroundWindow.restype = wt.HWND
    return _hv(u.GetForegroundWindow())


def window_alive(hwnd):
    """창이 아직 있는지 (최소화돼 있어도 True)"""
    g = _init_w32()
    if not g or not hwnd:
        return False
    return bool(g[2].IsWindow(hwnd))


def focus_window(hwnd):
    """창을 맨 앞으로 가져와 활성화 (최소화돼 있으면 복원). 성공하면 True"""
    g = _init_w32()
    if not g or not hwnd or not window_alive(hwnd):
        return False
    ctypes, wt, u, k = g
    H = wt.HWND
    u.ShowWindow.argtypes = [H, ctypes.c_int]
    u.SetForegroundWindow.argtypes = [H]
    u.BringWindowToTop.argtypes = [H]
    u.GetForegroundWindow.restype = H
    u.GetWindowThreadProcessId.restype = wt.DWORD
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)                                  # SW_RESTORE
    fg = u.GetForegroundWindow()
    cur_t = k.GetCurrentThreadId()
    fg_t = u.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(fg_t and fg_t != cur_t and u.AttachThreadInput(cur_t, fg_t, True))
    try:
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
        if _hv(u.GetForegroundWindow()) != _hv(hwnd):          # 막혔을 때만 Alt 살짝 눌러 포커스 제한 우회
            u.keybd_event(0x12, 0, 0, 0)
            u.keybd_event(0x12, 0, 2, 0)
            u.SetForegroundWindow(hwnd)
        ok = _hv(u.GetForegroundWindow()) == _hv(hwnd)
    finally:
        if attached:
            u.AttachThreadInput(cur_t, fg_t, False)
    return ok


def cursor_pos():
    g = _init_w32()
    if not g:
        return None
    ctypes, wt, u, k = g
    pt = wt.POINT()
    if not u.GetCursorPos(ctypes.byref(pt)):
        return None
    return pt.x, pt.y
