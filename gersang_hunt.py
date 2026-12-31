# -*- coding: utf-8 -*-
"""
거상 사냥 측정기 (반자동)
 - 사냥 경과 시간 (전투 / 비전투)
 - 완료 전투 · 평균 전투 시간
 - 누적 수익 · 획득 전리품 목록
단축키: F10·F11·F12 = 1·2·3번째 거상 클라이언트로 전환
"""
import os
import re
import queue
import sys
import shutil
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import time
import webbrowser
from collections import deque

import updater
from ocr import CrossDedup, LineTracker, LootParser, WinOcr, char_of
from version import REPO, VERSION
from detect import (cursor_pos, focus_window, window_alive, foreground_window, window_exe, window_pid, GRID, POSITIONS, monitors, place_window, window_frame, window_title, Detector, WindowRegistry, capture_thumb, client_rect, grab, root_window_at, set_dpi_aware,
                    to_relative, virtual_screen, window_pid)
from core import (DailyLedger, PriceDB, Session, same_item, append_log, fmt_hms, fmt_money, fmt_money_short,
                  load_json, save_json)

APP_NAME = "거상 사냥 측정기"

def _read_seed_version():
    """시세표 기준일 = seed_version.txt (prices_seed.csv 를 새로 만들 때 같이 바꿈)"""
    for d in (getattr(sys, "_MEIPASS", ""), os.path.dirname(os.path.abspath(__file__))):
        try:
            with open(os.path.join(d, "seed_version.txt"), encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            pass
    return "2026-12-02"


SEED_VERSION = _read_seed_version()
UPDATE_INTERVAL_MS = 1 * 60 * 60 * 1000   # 실행 중에도 1시간마다 새 버전·새 시세 확인
YUK = "#ff5a5a"   # 육의전 표시색 (빨강) · 상재 = GOLD(노랑) · 거래불가 = 흰색
NOTRADE = "#f1f1f1"
NOPRICE = "#ff9f43"  # 단가 미등록 (주황)

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))

def _documents_dir():
    """'내 문서' 폴더 (OneDrive 등으로 옮겨 둔 경우도 Windows가 알려 주는 실제 위치)"""
    if os.name == "nt":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                return buf.value
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def _pick_data():
    """프로그램 기록(달력·사냥 기록·시세표·배운 그림 등)을 둘 곳.
    exe 위치와 상관없는 '내 문서\\GersangHunt' → 새 버전을 다른 폴더에 받거나 예전 폴더를 지워도 기록이 그대로"""
    if not getattr(sys, "frozen", False):
        return os.path.join(BASE, "GersangHunt_data")          # 개발용으로 직접 실행할 때
    for root in (_documents_dir(), os.environ.get("LOCALAPPDATA", "")):
        if not root:
            continue
        d = os.path.join(root, "GersangHunt")
        try:
            os.makedirs(d, exist_ok=True)
            t = os.path.join(d, ".write_test")
            with open(t, "w") as f:
                f.write("ok")
            os.remove(t)
            return d
        except OSError:
            continue
    return os.path.join(BASE, "GersangHunt_data")


OLD_DATA = os.path.join(BASE, "GersangHunt_data")      # 예전 위치: exe 옆
DATA = _pick_data()
os.makedirs(DATA, exist_ok=True)
MOVED_MARK = "기록을 옮겼어요.txt"


def migrate_data_folder(old=None, force=False):
    """exe 옆 GersangHunt_data(예전 위치)의 기록을 새 위치로 합침. 한 번 옮기면 표시 파일을 남겨 다시 안 함.
    달력은 날짜별로 합치고(같은 날은 금액이 큰 쪽), 나머지 파일은 새 위치에 없는 것만 복사"""
    import shutil
    old = old or OLD_DATA
    if os.path.normcase(os.path.abspath(old)) == os.path.normcase(os.path.abspath(DATA)) or not os.path.isdir(old):
        return 0
    if os.path.exists(os.path.join(old, MOVED_MARK)) and not force:
        return 0
    n = 0
    try:
        od = load_json(os.path.join(old, "daily_profit.json"), {}) or {}
        nd = load_json(os.path.join(DATA, "daily_profit.json"), {}) or {}
        for day, v in od.items():
            if day == "_pending" and isinstance(v, dict):
                p = nd.setdefault("_pending", {})
                for k, x in v.items():
                    p[k] = int(p.get(k, 0)) + int(x or 0)
            elif day not in nd or (isinstance(v, dict) and isinstance(nd.get(day), dict)
                                   and int(v.get("total", 0)) > int(nd[day].get("total", 0))):
                nd[day] = v
                n += 1
        if od:
            save_json(os.path.join(DATA, "daily_profit.json"), nd)
        for rootd, dirs, files in os.walk(old):
            rel = os.path.relpath(rootd, old)
            tgt = os.path.join(DATA, rel) if rel != "." else DATA
            os.makedirs(tgt, exist_ok=True)
            for f in files:
                if f == "daily_profit.json" and rel == ".":
                    continue
                src, dst = os.path.join(rootd, f), os.path.join(tgt, f)
                if f == "hunt_log.csv" and rel == "." and os.path.exists(dst):
                    have = set(open(dst, encoding="utf-8-sig", errors="ignore").read().splitlines())
                    add = [ln for ln in open(src, encoding="utf-8-sig", errors="ignore").read().splitlines()[1:]
                           if ln and ln not in have]
                    if add:
                        with open(dst, "a", encoding="utf-8") as fo:
                            fo.write("\n".join(add) + "\n")
                    continue
                if not os.path.exists(dst):
                    shutil.copy2(src, dst)
        with open(os.path.join(old, MOVED_MARK), "w", encoding="utf-8") as f:
            f.write(f"이 폴더의 기록은 {DATA} 로 옮겼어요.\n"
                    "이제 프로그램은 그 폴더를 씁니다. 이 폴더는 지워도 돼요.\n")
    except Exception:
        pass
    return n

P_SETTINGS = os.path.join(DATA, "settings.json")
P_SESSION = os.path.join(DATA, "session.json")
P_PRICES = os.path.join(DATA, "prices.csv")
P_LOG = os.path.join(DATA, "hunt_log.csv")
P_DAILY = os.path.join(DATA, "daily_profit.json")      # 달력: 날짜별 수익
P_OCRLOG = os.path.join(DATA, "ocr_log")          # 전리품 인식 기록(디버그) 폴더
P_DEFAULTS = os.path.join(getattr(sys, "_MEIPASS", BASE), "defaults.json")   # 배포용 기본 영역 (exe에 포함)
P_DEFAULTS_EXPORT = os.path.join(DATA, "defaults.json") if getattr(sys, "frozen", False) else \
    os.path.join(DATA, "defaults_export.json")


def migrate_old_files():
    """예전 버전이 exe 옆에 흩어 만든 파일을 GersangHunt_data 폴더로 옮김 (exe로 실행할 때만)"""
    if not getattr(sys, "frozen", False):
        return
    import glob
    import shutil
    names = ["settings.json", "session.json", "prices.csv", "hunt_log.csv", "defaults.json", "ocr_log"]
    paths = [os.path.join(BASE, n) for n in names] + glob.glob(os.path.join(BASE, "인식기록_*.zip"))
    for src in paths:
        if not os.path.exists(src):
            continue
        dst = os.path.join(DATA, os.path.basename(src))
        try:
            if os.path.exists(dst):
                continue                      # 이미 옮긴 게 있으면 그대로 둠
            shutil.move(src, dst)
        except OSError:
            pass
    for junk in glob.glob(os.path.join(BASE, "*.update.exe")) + glob.glob(os.path.join(BASE, "_gersang_update.bat")):
        try:
            os.remove(junk)
        except OSError:
            pass

DEFAULT_SETTINGS = {
    "hotkeys": {"client1": "F10", "client2": "F11", "client3": "F12",   # 클라 1·2·3 보기
                "bag_geota": "F1"},                                     # 가방 아이템 → 거타 육의전 보기
    "clients": 3,            # 클라 수 (최대 3)
    "win_pos": {},           # 거상 창 위치 고정 {"0": {"pos": "좌측 위", "mon": 0}}
    "win_lock": True,        # 켜두면 창을 옮겨도 정해진 자리로 되돌림
    "party": False,          # 파티 묶음 보기: 모든 클라의 전리품·수익을 하나로 합쳐서 표시
    "opacity": 1.0,          # 투명도 기본 100%
    "theme": None,           # 바탕색 {"bg","panel","chip"} (None = 기본 남색)
    "topmost": True,
    "top_mode": "game",      # game: 거상 창을 볼 때만 맨 위 / always: 항상 맨 위 / off: 맨 위 아님
    "pos": None,
    "detect": {
        "enabled": True,
        "idle_minutes": 1,     # 전투 없이 이 시간(분)이 지나면 사냥 자동 일시정지 (0 = 끔)
        "max_diff": 45,        # 전투/필드 어느 쪽과도 이보다 다르면 '판정 불가'
        "single_th": 20,       # 한쪽 화면만 저장했을 때 같은 화면으로 볼 차이
        "confirm": 3,          # 연속 몇 번(0.4초 간격) 같아야 확정할지
        "clients": {},         # "0": {"rel":[x,y,w,h] 거상 창 안 좌표, "battle":[...], "field":[...]}
    },
    "loot_ocr": {
        "enabled": True,
        "interval": 0.5,       # 초 (한 줄이 연속 2번 읽혀야 세므로 짧게)
        "bright": 185,         # 밝은 글씨만 읽기: R·G·B 최소값 기준 (0 = 끔). 글자색을 고르면 그쪽이 우선
        "scale": 3,            # 글자를 3배로 키워서 인식 (작은 게임 글씨는 키울수록 정확)
        "debug": False,        # 인식 기록 남기기 (ocr_log 폴더에 글자·판정·캡처 그림 저장)
        "battle_only": True,   # 전투 중에만 인식
        "grace_sec": 20,       # 전투가 끝난 뒤에도 이만큼(초)은 계속 인식 (전투 끝날 때 뜨는 획득 메시지용)
        "keywords": ["획득", "얻었", "얻음"],   # 이 말이 들어간 줄만 전리품으로 봄
        "clients": {},         # "0": {"rel":[x,y,w,h] 거상 창 안 좌표, "invert": false}
    },
    "windows": {},           # 클라 ↔ 거상 창 연결 {"0": {"hwnd", "exe", "title", "last"}}
    "check_update": True,
    "auto_update": True,     # 새 버전을 알아서 받아 적용 (사냥 중이면 프로그램 끌 때 적용)
}

# ---------------------------------------------------------------- 색/글꼴
BG = "#15171c"
PANEL = "#23262d"
BORDER = "#3b404b"
TEXT = "#f1f1f1"
SUB = "#9ba1ac"
DIM = "#6c727d"
GOLD = "#f0c46a"
RED = "#ff6b6b"
GREEN = "#5fd38d"
CHIP = "#2f333c"

# 바탕색 미리 정해둔 조합: (이름, 바탕, 칸, 칩)
THEMES = [
    ("기본 남색", "#15171c", "#23262d", "#2f333c"),
    ("검정", "#000000", "#141414", "#262626"),
    ("진회색", "#2b2b2b", "#3a3a3a", "#4a4a4a"),
    ("짙은 청록", "#0f1f24", "#17323a", "#22444e"),
    ("짙은 보라", "#1a1424", "#2a2138", "#3a2f4c"),
    ("짙은 갈색", "#1e1712", "#2e241c", "#3e3226"),
]


def _shade(hx, amt):
    """hex 색을 amt(0~1)만큼 밝게"""
    hx = hx.lstrip("#")
    r, g, b = (int(hx[i:i + 2], 16) for i in (0, 2, 4))
    f = lambda c: min(255, int(c + (255 - c) * amt))
    return "#%02x%02x%02x" % (f(r), f(g), f(b))
BADGE = "#3a4a63"
FONT = "Malgun Gothic"            # 큰 제목: 맑은 고딕 Bold (Windows 기본 글꼴, 따로 넣지 않음)
FONT_LIGHT = "Malgun Gothic Semilight"   # 나머지 글씨: 맑은 고딕 Semilight (Windows 8.1 이상 기본 포함)


def F(size, bold=False):
    """bold=True → 맑은 고딕 Bold (큰 제목), 아니면 맑은 고딕 Semilight (나머지 글씨)"""
    return (FONT, size, "bold") if bold else (FONT_LIGHT, size)


# ---------------------------------------------------------------- 전역 단축키 (Windows)
VK = {f"F{i}": 0x6F + i for i in range(1, 25)}
VK.update({"PAUSE": 0x13, "SCROLLLOCK": 0x91, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23,
           "PAGEUP": 0x21, "PAGEDOWN": 0x22, "`": 0xC0})
VK.update({str(i): 0x30 + i for i in range(10)})
VK.update({f"NUM{i}": 0x60 + i for i in range(10)})
VK.update({chr(c): c for c in range(ord("A"), ord("Z") + 1)})
MODS = {"ALT": 0x1, "CTRL": 0x2, "SHIFT": 0x4, "WIN": 0x8}


def parse_hotkey(s):
    mods, vk = 0, None
    for part in s.upper().replace(" ", "").split("+"):
        if part in MODS:
            mods |= MODS[part]
        elif part in VK:
            vk = VK[part]
    return mods, vk


class HotkeyThread(threading.Thread):
    """키 상태를 0.03초마다 확인해서 단축키를 받음 (게임 창이 앞에 있어도 동작, 게임 쪽 키 입력은 막지 않음)"""

    def __init__(self, bindings, out_q):
        super().__init__(daemon=True)
        self.bindings = bindings  # action -> "F10"
        self.q = out_q
        self.failed = []

    def set_bindings(self, bindings):
        """설정에서 단축키를 바꾸면 바로 적용"""
        self.bindings = dict(bindings)
        self._ver = getattr(self, "_ver", 0) + 1

    def _keys(self):
        self.failed = []
        keys = []
        for action, key in self.bindings.items():
            if not key:
                continue
            mods, vk = parse_hotkey(key)
            if vk is None:
                self.failed.append(key)
                continue
            keys.append((action, mods, vk))
        return keys

    def run(self):
        if os.name != "nt":
            return
        import ctypes
        import time as _t
        gks = ctypes.windll.user32.GetAsyncKeyState
        gks.restype = ctypes.c_short
        mod_vk = {0x1: (0x12,), 0x2: (0x11,), 0x4: (0x10,), 0x8: (0x5B, 0x5C)}
        ver = getattr(self, "_ver", 0)
        keys = self._keys()
        down = {}
        while True:
            if getattr(self, "_ver", 0) != ver:
                ver = self._ver
                keys = self._keys()
            for action, mods, vk in keys:
                now = bool(gks(vk) & 0x8000)
                if now and not down.get(vk):
                    ok = all(any(gks(v) & 0x8000 for v in mod_vk[m]) == bool(mods & m) for m in mod_vk)
                    if ok:
                        self.q.put(action)
                down[vk] = now
            _t.sleep(0.03)


# ---------------------------------------------------------------- 메인 창
class App:
    def __init__(self):
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update(load_json(P_SETTINGS, {}))
        hk = {**DEFAULT_SETTINGS["hotkeys"], **self.settings.get("hotkeys", {})}
        for k in ("run", "battle", "loot", "client"):  # 예전 단축키(F7 클라 전환 등)는 모두 삭제
            hk.pop(k, None)
        self.settings["hotkeys"] = hk
        self.settings["detect"] = {**DEFAULT_SETTINGS["detect"], **self.settings.get("detect", {})}
        if not self.settings.get("idle_migrated"):          # 예전 기본값 5분 → 1분
            if self.settings["detect"].get("idle_minutes") == 5:
                self.settings["detect"]["idle_minutes"] = 1
            self.settings["idle_migrated"] = True
        self.settings["loot_ocr"] = {**DEFAULT_SETTINGS["loot_ocr"], **self.settings.get("loot_ocr", {})}
        if self.settings["loot_ocr"].get("scale", 3) < 3:     # 예전 기본값(2배) → 3배
            self.settings["loot_ocr"]["scale"] = 3
        if self.settings["loot_ocr"].get("interval", 0.5) >= 1.0:   # 예전 기본값(1초) → 0.5초
            self.settings["loot_ocr"]["interval"] = 0.5
        self.db = PriceDB(P_PRICES)
        self.recent = []
        self.defaults = self._load_defaults()
        junk = [n for n, v in self.db.items.items()    # 오인식으로 자동 등록된 찌꺼기 이름 정리 ('개를', '별-개' 등)
                if v.get("kind") == "직접입력" and not v.get("price") and not v.get("user")
                and (len(n) < 3 or re.search(r"개를|획득|[^\w() ]", n))]
        for n in junk:
            self.db.items.pop(n, None)
        if junk:
            self.db.save()
        changed = False                     # 예전에 0원(거래불가)으로 자동 등록된 '오래된 유물지도'류 → 200만
        for n, v in self.db.items.items():
            if "유물지도" in n.replace(" ", "") and not v.get("price") and not v.get("user"):
                v.update(price=2000000, kind="상재(고정가)")
                changed = True
        if changed:
            self.db.save()
        self.yuk_live = {}                  # 육의전 실시간 최저가 {이름: (가격, "HH:MM")}
        self.ledger = DailyLedger(P_DAILY)
        self.cloud_others = load_json(os.path.join(DATA, "cloud_others.json"), {}) or {}   # 같은 계정 다른 PC 몫
        self._alive_h = {}                  # 클라별로 마지막으로 본 거상 창 (꺼지면 그날 수익 기입)
        self.wins = WindowRegistry(self.settings.setdefault("windows", {}),
                                   self.settings.get("game_exe") or self.defaults.get("game_exe", ""))

        data = load_json(P_SESSION, {})
        self.sessions = [Session.from_dict(d) for d in data.get("sessions", [])]
        if data.get("resume_after_update"):            # 업데이트 재시작 직전에 사냥 중이던 클라는 이어서 진행
            for d, ss in zip(data.get("sessions", []), self.sessions):
                if d.get("running"):
                    ss.start()
        n = min(3, max(1, int(self.settings.get("clients", 3))))
        if not self.settings.get("clients_v350"):          # 예전 기본값 2 → 3
            n = 3
            self.settings["clients_v350"] = True
        self.settings["clients"] = n
        while len(self.sessions) < n:
            self.sessions.append(Session(f"클라 {len(self.sessions) + 1}"))
        self.sessions = self.sessions[:n]
        self.cur = min(int(data.get("current", 0)), n - 1)
        self.recent = data.get("recent", [])

        if os.name == "nt":   # 작업표시줄에서 파이썬이 아니라 이 프로그램 아이콘으로 묶이게
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Gersang.HuntMeter")
            except Exception:
                pass
        th = self.settings.get("theme")
        if th:                                   # 저장된 바탕색으로 시작
            global BG, PANEL, CHIP
            BG, PANEL, CHIP = th.get("bg", BG), th.get("panel", PANEL), th.get("chip", CHIP)
        lo = self.settings.setdefault("loot_ocr", {})
        if not lo.get("grace_migrated"):                   # 전투 끝난 뒤 인식 유지 10초 → 20초 (늦게 뜨는 획득 메시지)
            if float(lo.get("grace_sec", 10) or 10) <= 10:
                lo["grace_sec"] = 20
            lo["grace_migrated"] = True
        if not self.settings.get("opacity_migrated"):        # 예전 기본값 95% → 100%
            if abs(float(self.settings.get("opacity", 1.0)) - 0.95) < 0.001:
                self.settings["opacity"] = 1.0
            self.settings["opacity_migrated"] = True
        self.root = tk.Tk()
        global FONT_LIGHT
        try:
            from tkinter import font as tkfont
            if FONT_LIGHT not in tkfont.families(self.root):   # Semilight 가 없는 PC는 맑은 고딕 보통으로
                FONT_LIGHT = FONT
        except Exception:
            FONT_LIGHT = FONT
        self.root.title(f"{APP_NAME} v{VERSION}")
        ico = os.path.join(getattr(sys, "_MEIPASS", BASE), "icon.ico")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(default=ico)
            except tk.TclError:
                pass
        self.root.configure(bg=BG)
        self.root.overrideredirect(True)
        self._top_now = None
        self.apply_top()
        try:
            self.root.attributes("-alpha", float(self.settings["opacity"]))
        except tk.TclError:
            pass
        pos = self.settings.get("pos") or [80, 80]
        if not self.settings.get("size_reset_330"):     # v3.3.0에서 전체 크기를 줄였으므로 예전에 저장한 큰 창 크기는 한 번 초기화
            self.settings.pop("size", None)
            self.settings["size_reset_330"] = True
        if not self.settings.get("size_reset_340"):     # v3.4.0 배치 변경(윗줄 4칸) → 저장된 창 크기 한 번 초기화
            self.settings.pop("size", None)
            self.settings["size_reset_340"] = True
        if not self.settings.get("size_reset_016"):     # v0.16 골드 배치 → 저장된 창 크기 한 번 초기화
            self.settings.pop("size", None)
            self.settings["size_reset_016"] = True
        size = self.settings.get("size")
        self.root.minsize(620, 240)
        self._last_pos = list(pos)                       # 저장해 둔 마지막 위치 (화면에 뜨기 전 잘못 덮어쓰지 않게)
        self._last_size = list(size) if size else None
        if size:
            self.root.geometry(f"{size[0]}x{size[1]}+{pos[0]}+{pos[1]}")
        else:
            self.root.geometry(f"760x330+{pos[0]}+{pos[1]}")    # 기본 크기 (전리품 5줄 정도)

        self._build()
        self._build_menu()
        self.root.after(50, self.show_in_taskbar)
        self.root.after(300, self.keep_on_screen)           # 저장된 위치가 화면 밖이면 안으로
        self.root.bind("<Configure>", self._remember_geom, add="+")   # 옮기거나 크기 바꿀 때마다 위치 기억
        threading.Thread(target=self.yuk_live_worker, daemon=True).start()   # 육의전 가격 실시간 반영
        threading.Thread(target=self.bag_price_worker, daemon=True).start()  # 가방 아이템 시세 말풍선
        threading.Thread(target=self.cloud_worker, daemon=True).start()      # 계정: 켤 때 가져오기 + 3분마다 올리기
        threading.Thread(target=self.icon_worker, daemon=True).start()       # 전리품 그림 인식용 아이템 그림
        self.root.after(500, self.fix_item_table)
        self.root.after(15000, self.maybe_sync_geota)         # 거타 도감에서 전체 드랍 아이템·상점가 받기 (7일마다)
        self.root.after(20000, self.cleanup_data)                             # 오래된 기록 파일 정리

        self.hk_q = queue.Queue()
        self.hk = HotkeyThread(self.settings["hotkeys"], self.hk_q)
        self.hk.start()
        self.root.after(800, self._warn_hotkeys)

        self.loot_win = None
        self.det_win = None
        self.ocr_win = None
        self.detectors = {}
        self.loot_q = queue.Queue()
        self.ocr_status = "OCR 준비 중…"
        self.ocr_lines = {}
        self.ocr_state = {}                 # 클라별 인식 상태 {i: (상태, monotonic)} — ok / idle / blocked / nowin / error
        self.last_loot = None               # (시각 "HH:MM", 이름, 클라)
        self.loot_log = deque(maxlen=50)   # (시각, 클라idx, 이름, 수량, 원문)
        self.update_info = None
        self.pending_update = None     # 내려받아 둔 새 exe 경로 (종료 시 적용)
        self.pending_version = ""
        threading.Thread(target=self.loot_worker, daemon=True).start()
        self.root.after(3000, self.schedule_update_check)
        self.tick()
        self.root.after(1000, self.detect_loop)
        self.root.after(15000, self.autosave)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.tray = None

    @property
    def s(self):
        return self.sessions[self.cur]

    # ------------------------------------------------------------ 레이아웃
    def _panel(self, parent, title=None):
        f = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        if title:
            t = tk.Label(f, text=title, bg=PANEL, fg=TEXT, font=F(11, True))   # 큰 제목: 크게·굵게·흰색
            t.pack(side="top", pady=(1, 0))
            self._draggable(t)
        self._draggable(f)
        return f

    def _bignum(self, parent, size=16, unit_size=8, color=TEXT):
        box = tk.Frame(parent, bg=PANEL)
        num = tk.Label(box, text="0", bg=PANEL, fg=color, font=F(size))
        unit = tk.Label(box, text="", bg=PANEL, fg=SUB, font=F(unit_size))
        num.pack(side="left", anchor="s")
        unit.pack(side="left", anchor="s", pady=(0, 3), padx=(2, 0))
        self._draggable(box, num, unit)
        return box, num, unit

    def _build(self):
        """골드 프리미엄 배치 (시안 3번 그대로)
        둥근 창 · 한 가지 바탕색 · 금빛 테두리/구분선 · 버튼은 글자만
        ┌ 클라 · 거상 위치 고정 · 단축키 설정 · 달력 · 사냥터 · 리포트   계정 · 투명도 · 맨 위 ┐
        │ 사냥 경과 시간        누적 수익(정가운데, 크게)        완료 전투 · 평균 │
        │ 파티 묶음                 획득 전리품                      9종 · 17개 │
        │ (장부형 2열)                                                          │
        └ ● 전투감지 ● 전리품인식 전리품 기록 상태     저장·초기화 업데이트 설정 × ┘"""
        LINE = "#4a3f26"
        self.root.configure(bg=BG)
        outer = tk.Frame(self.root, bg=BG, padx=12, pady=6, highlightthickness=1, highlightbackground="#5a4c2c")
        outer.pack(fill="both", expand=True)
        self._outer = outer
        self._draggable(outer)
        outer.columnconfigure(0, weight=1)

        # ── 윗줄 버튼 (글자만)
        topbar = tk.Frame(outer, bg=BG)
        topbar.grid(row=0, column=0, sticky="ew")
        self.bt_clients = self._tbtn(topbar, f"클라 {len(self.sessions)}", lambda: self.open_clients_menu(self.bt_clients))
        self._tbtn(topbar, "거상 위치 고정", self.open_pos_window)
        self._tbtn(topbar, "단축키 설정", self.open_hotkey_settings)
        self._tbtn(topbar, "▦ 달력", self.open_calendar)
        self.bt_place = self._tbtn(topbar, "", lambda: self.open_place_menu(self.bt_place))
        self._paint_place_btn()
        self._tbtn(topbar, "리포트", self.save_report)
        self.bt_top = self._tbtn(topbar, "", self.set_topmost, side="right")
        self._paint_top_btn()
        self.bt_opacity = self._tbtn(topbar, "◐ 투명도", lambda: self.open_opacity_menu(self.bt_opacity), side="right")
        self.bt_acc = self._tbtn(topbar, "", self.open_account, side="right")
        self._paint_acc_btn()
        self._draggable(topbar)
        tk.Frame(outer, bg=LINE, height=1).grid(row=1, column=0, sticky="ew", pady=(4, 0))

        # ── 숫자 줄: 가운데 누적 수익은 창의 정가운데 (양옆은 따로 띄움)
        hero = tk.Frame(outer, bg=BG, height=100)
        hero.grid(row=2, column=0, sticky="ew")
        hero.grid_propagate(False)
        hero.pack_propagate(False)
        self._draggable(hero)

        left = tk.Frame(hero, bg=BG)
        left.place(relx=0.11, rely=0.5, anchor="center")
        tk.Label(left, text="사냥 경과 시간", bg=BG, fg=SUB, font=F(9)).pack()
        self.lb_time = tk.Label(left, text="00:00:00", bg=BG, fg=TEXT, font=F(17, True))
        self.lb_time.pack()
        self.lb_clock = tk.Label(left, text=" ", bg=BG, fg=DIM, font=F(8))
        self.lb_clock.pack()
        self.lb_btime = tk.Label(left, text="", bg=BG)    # (값만 보관: 마우스를 올리면 아래 줄에 전투/비전투 시간)
        self.lb_ntime = tk.Label(left, text="", bg=BG)
        self._show_bt = False
        for w in (left, self.lb_time, self.lb_clock):
            w.bind("<Enter>", lambda e: setattr(self, "_show_bt", True), add="+")
            w.bind("<Leave>", lambda e: setattr(self, "_show_bt", False), add="+")
        self._draggable(left, *left.winfo_children())

        mid = tk.Frame(hero, bg=BG)
        mid.place(relx=0.5, rely=0.5, anchor="center")
        tk.Label(mid, text="누적 수익", bg=BG, fg=SUB, font=F(9)).pack()
        row = tk.Frame(mid, bg=BG)
        row.pack()
        self.lb_profit = tk.Label(row, text="0", bg=BG, fg=GOLD, font=F(28, True))
        self.lb_profit.pack(side="left")
        self.lb_profit_u = tk.Label(row, text="", bg=BG, fg=GOLD, font=F(28, True))
        self.lb_profit_u.pack(side="left")
        split = tk.Frame(mid, bg=BG)
        split.pack()
        self.lb_sang = tk.Label(split, text="상재 0", bg=BG, fg=DIM, font=F(8))
        self.lb_yuk = tk.Label(split, text="육의전 0", bg=BG, fg=DIM, font=F(8))
        self.lb_sang.pack(side="left")
        tk.Label(split, text="   ·   ", bg=BG, fg=DIM, font=F(8)).pack(side="left")
        self.lb_yuk.pack(side="left")
        tk.Label(split, text="   ·   ", bg=BG, fg=DIM, font=F(8)).pack(side="left")
        self.lb_profit_sub = tk.Label(split, text=" ", bg=BG, fg=DIM, font=F(8))
        self.lb_profit_sub.pack(side="left")
        self.lb_profit_delta = tk.Label(hero, text="", bg=BG, fg=GREEN, font=F(9, True))   # +증가분 (가운데를 밀지 않게 따로)
        self.lb_profit_delta.place(relx=0.5, x=118, rely=0.5, anchor="w")
        self._draggable(mid, row, split, self.lb_profit, self.lb_profit_u, self.lb_sang, self.lb_yuk, self.lb_profit_delta)

        right = tk.Frame(hero, bg=BG)
        right.place(relx=0.89, rely=0.5, anchor="center")
        tk.Label(right, text="완료 전투 · 평균", bg=BG, fg=SUB, font=F(9)).pack()
        self.lb_right = tk.Label(right, text="0회 · 0초", bg=BG, fg=TEXT, font=F(17, True))
        self.lb_right.pack()
        self.lb_battles_sub = tk.Label(right, text=" ", bg=BG, fg=DIM, font=F(8))
        self.lb_battles_sub.pack()
        self.lb_battles = tk.Label(right, text="0", bg=BG)   # (값만 보관)
        self.lb_avg = tk.Label(right, text="0", bg=BG)
        self.lb_avg_sub = tk.Label(right, text="", bg=BG)
        for w in (right, self.lb_right):
            w.bind("<Button-3>", self._battle_menu)
        self._draggable(right, *right.winfo_children())
        tk.Frame(outer, bg=LINE, height=1).grid(row=3, column=0, sticky="ew")

        # ── 획득 전리품
        p = tk.Frame(outer, bg=BG)
        p.grid(row=4, column=0, sticky="nsew")
        outer.rowconfigure(4, weight=1)
        self._draggable(p)
        head = tk.Frame(p, bg=BG)
        head.pack(fill="x", pady=(5, 0))
        lt = tk.Label(head, text="획득 전리품", bg=BG, fg=GOLD, font=F(10, True))
        lt.place(relx=0.5, rely=0.5, anchor="center")
        self._draggable(lt)
        self.v_party = tk.BooleanVar(value=bool(self.settings.get("party")))
        tk.Checkbutton(head, text="파티 묶음", variable=self.v_party, command=self.toggle_party,
                       bg=BG, fg=DIM, selectcolor=PANEL, activebackground=BG, activeforeground=TEXT,
                       font=F(8), cursor="hand2", bd=0, highlightthickness=0).pack(side="left")
        self.dot = tk.Canvas(head, width=10, height=10, bg=BG, highlightthickness=0)
        self.dot_id = self.dot.create_oval(1, 1, 9, 9, fill=DIM, outline="")
        self.dot.pack(side="left")
        sumf = tk.Frame(head, bg=BG)
        sumf.pack(side="right")
        self.lb_loot_sum = tk.Label(sumf, text="", bg=BG, fg=DIM, font=F(8))
        self.lb_loot_sum.pack(side="left")
        self.lb_loot_total = tk.Label(sumf, text="", bg=BG, fg=GOLD, font=F(8, True))
        self.lb_loot_total.pack(side="left")
        self._draggable(head)
        self.chips = tk.Frame(p, bg=BG, height=40)
        self.chips.pack(fill="both", expand=True, pady=(4, 4))
        self.chips.bind("<Configure>", lambda e: self._layout_chips())
        self.chips.bind("<MouseWheel>", self._chip_wheel)
        self._draggable(self.chips)
        self._chip_widgets = []
        self._rows_drawn = None
        self._chip_sig = None

        # ── 알림 줄 (알림 있을 때만)
        self.notice_row = tk.Frame(outer, bg=BG)
        self.lb_notice = tk.Label(self.notice_row, text="", bg=BG, fg=GOLD, font=F(8))
        self.lb_notice.pack(side="left")
        self._draggable(self.notice_row, self.lb_notice)

        # ── 아랫줄 버튼 (글자만)
        tk.Frame(outer, bg=LINE, height=1).grid(row=6, column=0, sticky="ew")
        bar = tk.Frame(outer, bg=BG)
        bar.grid(row=7, column=0, sticky="ew", pady=(4, 0))
        self.lamp_det = self._lamp(bar, "전투감지", self.toggle_detect)
        self.lamp_ocr = self._lamp(bar, "전리품인식", self.toggle_ocr)
        self._tbtn(bar, "전리품 기록", self.open_loot_list, fg=GREEN)
        self.lb_ocr_state = tk.Label(bar, text="", bg=BG, fg=DIM, font=F(8), anchor="w", cursor="hand2")
        self.lb_ocr_state.pack(side="left", padx=(4, 6))
        self.lb_ocr_state.bind("<Button-1>", lambda e: self.open_ocr_settings())
        self._tbtn(bar, "×", self.hide_to_tray, side="right", fg=SUB)
        self._tbtn(bar, "설정", self.open_menu, side="right", fg=SUB)
        self.bt_check = self._tbtn(bar, "업데이트", self.check_update_now, side="right", fg=GOLD)
        self.bt_update = self._btn(bar, "", self.start_update, side="right", fg=BG)
        self.bt_update.config(bg=GOLD)
        self.bt_update.bind("<Leave>", lambda e: self.bt_update.config(bg=GOLD))
        self.bt_update.pack_forget()
        self._tbtn(bar, "저장·초기화", self.reset_session, side="right", fg=SUB)
        self._draggable(bar)
        self._add_resize_grips()
        self.root.after(200, self._round_corners)
        self.root.bind("<Configure>", lambda e: self._round_corners() if e.widget is self.root else None, add="+")

    def _tbtn(self, parent, text, cmd, side="left", fg=None):
        """글자만 있는 버튼 (마우스를 올리면 금색)"""
        fg = fg or SUB
        b = tk.Label(parent, text=text, bg=BG, fg=fg, font=F(9), padx=6, pady=1, cursor="hand2")
        b.pack(side=side)
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.config(fg=GOLD))
        b.bind("<Leave>", lambda e: b.config(fg=b._fg))
        b._fg = fg
        return b

    def _round_corners(self):
        """창 모서리를 둥글게: Windows 11 은 기본 기능, 그 외엔 둥근 영역으로 잘라냄"""
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = int(self.root.wm_frame(), 16) or self.root.winfo_id()
            if not getattr(self, "_dwm_round_tried", False):
                self._dwm_round_tried = True
                pref = ctypes.c_int(2)                   # DWMWCP_ROUND
                ok = ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(pref),
                                                                ctypes.sizeof(pref)) == 0
                self._dwm_round = ok
            if getattr(self, "_dwm_round", False):
                return
            w, h = self.root.winfo_width(), self.root.winfo_height()
            if (w, h) == getattr(self, "_rgn_size", None) or w < 10:
                return
            self._rgn_size = (w, h)
            rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, 18, 18)
            ctypes.windll.user32.SetWindowRgn(ctypes.c_void_p(hwnd), rgn, True)
        except Exception:
            pass

    def _kv(self, parent, key):
        r = tk.Frame(parent, bg=PANEL)
        r.pack(anchor="e")
        tk.Label(r, text=key, bg=PANEL, fg=SUB, font=F(8), width=5, anchor="e").pack(side="left")
        v = tk.Label(r, text="00:00:00", bg=PANEL, fg=TEXT, font=F(9))
        v.pack(side="left", padx=(4, 0))
        self._draggable(r)
        return v

    def _btn(self, parent, text, cmd, side="left", fg=TEXT, pack=True):
        b = tk.Label(parent, text=text, bg=CHIP, fg=fg, font=F(8), padx=6, pady=2, cursor="hand2")
        if pack:
            b.pack(side=side, padx=(0, 3))
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.config(bg="#3d424d"))
        b.bind("<Leave>", lambda e: b.config(bg=CHIP))
        return b

    def _lamp(self, parent, text, cmd):
        f = tk.Frame(parent, bg=BG, cursor="hand2")
        f.pack(side="left", padx=(0, 4))
        dot = tk.Label(f, text="●", bg=BG, fg=RED, font=F(9), padx=0)
        dot.pack(side="left", padx=(0, 2))
        lb = tk.Label(f, text=text, bg=BG, fg=GREEN, font=F(9))
        lb.pack(side="left")
        for wdg in (f, dot, lb):
            wdg.bind("<Button-1>", lambda e: cmd())
            wdg.bind("<Enter>", lambda e: lb.config(fg=GOLD))
            wdg.bind("<Leave>", lambda e: lb.config(fg=(GREEN if dot.cget("fg") == GREEN else SUB)))
        return dot, lb

    def _set_lamp(self, lamp, on, text):
        dot, lb = lamp
        if dot.cget("fg") != (GREEN if on else RED) or lb.cget("text") != text:
            dot.config(fg=GREEN if on else RED)
            lb.config(text=text, fg=GREEN if on else SUB)

    # ------------------------------------------------------------ 작업표시줄
    def show_in_taskbar(self):
        """테두리 없는 창(overrideredirect)은 기본으로 작업표시줄에 안 뜸 → 앱 창 스타일로 바꿔서 표시"""
        if os.name != "nt":
            return
        try:
            import ctypes
            u = ctypes.windll.user32
            u.GetParent.restype = ctypes.c_void_p
            u.GetParent.argtypes = [ctypes.c_void_p]
            u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            hwnd = u.GetParent(self.root.winfo_id())
            GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x00000080, 0x00040000
            style = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            new = (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
            if new != style:
                u.SetWindowLongW(hwnd, GWL_EXSTYLE, new)
                self.root.withdraw()                 # 스타일 바뀐 걸 작업표시줄에 알리려면 한 번 숨겼다 보여야 함
                self.root.after(10, self.root.deiconify)
        except Exception:
            pass

    # ------------------------------------------------------------ 트레이
    def hide_to_tray(self):
        """✕: 프로그램은 계속 돌아가고(감지·인식·기록) 창만 숨김 → 작업표시줄 오른쪽 트레이 아이콘"""
        try:
            import pystray
            from PIL import Image
        except Exception:
            self.root.iconify()                       # 트레이를 못 쓰면 최소화로 대신
            return
        self._remember_geom()
        self.save_settings()
        self.autosave(reschedule=False)
        for w in (self.root.winfo_children()):    # 열려 있던 설정·목록 창은 닫음
            if isinstance(w, tk.Toplevel):
                try:
                    w.destroy()
                except Exception:
                    pass
        self.root.withdraw()
        if self.tray is not None:
            return
        try:
            img = Image.open(os.path.join(getattr(sys, "_MEIPASS", BASE), "icon.ico"))
        except Exception:
            img = Image.new("RGB", (64, 64), GOLD)
        menu = pystray.Menu(
            pystray.MenuItem("열기", lambda icon, item: self.root.after(0, self.show_from_tray), default=True),
            pystray.MenuItem("종료", lambda icon, item: self.root.after(0, self.quit)))
        self.tray = pystray.Icon("GersangHunt", img, f"{APP_NAME} (v{VERSION})", menu)
        self.tray.run_detached()
        if not self.settings.get("tray_told"):
            self.settings["tray_told"] = True
            self.save_settings()
            try:
                self.tray.notify("트레이에서 계속 실행 중이에요. 아이콘을 눌러 다시 열거나, 우클릭 → 종료로 끌 수 있어요.",
                                 APP_NAME)
            except Exception:
                pass

    def show_from_tray(self):
        self._stop_tray()
        self.root.deiconify()
        self.root.after(50, self.show_in_taskbar)
        self.root.lift()
        self._top_now = None
        self.apply_top()

    def _stop_tray(self):
        t, self.tray = self.tray, None
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    # ------------------------------------------------------------ 창 크기 조절 (테두리 없는 창이라 직접 구현)
    def _add_resize_grips(self):
        G = 6
        specs = [  # (place 옵션, 커서, 조절 방향 dx, dy, 왼쪽 기준 여부)
            (dict(relx=1.0, rely=0, relheight=1.0, anchor="ne", width=G), "sb_h_double_arrow", 1, 0, False),
            (dict(x=0, rely=0, relheight=1.0, anchor="nw", width=G), "sb_h_double_arrow", -1, 0, True),
            (dict(relx=0, rely=1.0, relwidth=1.0, anchor="sw", height=G), "sb_v_double_arrow", 0, 1, False),
            (dict(relx=1.0, rely=1.0, anchor="se", width=14, height=14), "size_nw_se", 1, 1, False),
            (dict(relx=0, rely=1.0, anchor="sw", width=14, height=14), "size_ne_sw", -1, 1, True),
        ]
        for opts, cur, dx, dy, left in specs:
            g = tk.Frame(self.root, bg=BG, cursor=cur)
            g.place(**opts)
            g.lift()
            g.bind("<ButtonPress-1>", lambda e: self._rz_start(e))
            g.bind("<B1-Motion>", lambda e, dx=dx, dy=dy, left=left: self._rz_move(e, dx, dy, left))
            g.bind("<ButtonRelease-1>", lambda e: self.save_settings())

    def _rz_start(self, e):
        r = self.root
        self._rz = (e.x_root, e.y_root, r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height())

    def _rz_move(self, e, dx, dy, left):
        x0, y0, wx, wy, ww, wh = self._rz
        mw, mh = self.root.minsize()
        w = max(mw, ww + (e.x_root - x0) * dx) if dx else ww
        h = max(mh, wh + (e.y_root - y0) * dy) if dy else wh
        mx, my, mw, mh = self._work_area(wx + 10, wy + 10)
        h = min(h, my + mh - wy) if dy else h            # 아래로 늘려도 화면 밖으로 안 나가게
        x = wx + (ww - w) if left else wx
        self.root.geometry(f"{w}x{h}+{x}+{wy}")
        self._resized = True
        self._layout_chips()

    # ------------------------------------------------------------ 창 끌기
    def _draggable(self, *widgets):
        for w in widgets:
            w.bind("<ButtonPress-1>", self._drag_start, add="+")
            w.bind("<B1-Motion>", self._drag_move, add="+")

    def _drag_start(self, e):
        self._dx = e.x_root - self.root.winfo_x()
        self._dy = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        x, y = self._clamp_pos(e.x_root - self._dx, e.y_root - self._dy, self.root.winfo_width(),
                               self.root.winfo_height(), e.x_root, e.y_root)
        self.root.geometry(f"+{x}+{y}")

    def _work_area(self, px, py):
        """점(px, py)이 있는 모니터의 작업 영역 (작업표시줄 제외). 못 구하면 화면 전체"""
        try:
            ms = monitors()
        except Exception:
            ms = []
        for m in ms:
            if m[0] <= px < m[0] + m[2] and m[1] <= py < m[1] + m[3]:
                return m
        if ms:                                            # 모니터 밖이면 가장 가까운 모니터
            return min(ms, key=lambda m: (max(m[0] - px, 0, px - m[0] - m[2])) ** 2 +
                                          (max(m[1] - py, 0, py - m[1] - m[3])) ** 2)
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _clamp_pos(self, x, y, w, h, px=None, py=None):
        """창이 모니터 위·아래·좌우 밖으로 나가지 않게"""
        mx, my, mw, mh = self._work_area(x + w // 2 if px is None else px, y + 10 if py is None else py)
        x = min(max(x, mx), mx + max(0, mw - w))
        y = min(max(y, my), my + max(0, mh - h))
        return int(x), int(y)

    def keep_on_screen(self):
        r = self.root
        r.update_idletasks()
        x, y = self._clamp_pos(r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height())
        if (x, y) != (r.winfo_x(), r.winfo_y()):
            r.geometry(f"+{x}+{y}")

    # ------------------------------------------------------------ 메뉴
    def _build_menu(self):
        m = tk.Menu(self.root, tearoff=0)        # 맨 위 표시·투명도·바탕색·클라 수는 윗줄 버튼으로 옮김
        m.add_command(label="시세표 열기 (prices.csv)", command=lambda: self._open(P_PRICES))
        m.add_command(label="시세표 다시 읽기", command=self.reload_prices)
        m.add_command(label="거타에서 아이템 목록 지금 받기", command=lambda: (self.maybe_sync_geota(force=True),
                                                                      self.notice("거타 도감에서 아이템 목록을 받는 중… (약 5분)", ms=8000)))
        m.add_command(label=f"시세 기준일 {self.settings.get('seed_version', SEED_VERSION)} (아이템 {len(self.db.items):,}개)",
                      state="disabled")
        m.add_command(label="사냥 기록 열기 (hunt_log.csv)", command=lambda: self._open(P_LOG))
        m.add_command(label="프로그램 데이터 폴더 열기", command=lambda: self._open(DATA))
        m.add_command(label="사냥 기록 파일 열기 (저장·초기화 기록)", command=lambda: self._open(P_LOG) if os.path.exists(P_LOG)
                      else self.notice("아직 저장한 사냥 기록이 없어요", ms=4000))
        m.add_command(label="다른 폴더의 기록 가져오기 (예전 달력 등)…", command=self.import_old_data)
        m.add_command(label="사냥 리포트 폴더 열기", command=lambda: (os.makedirs(os.path.join(DATA, "리포트"), exist_ok=True),
                                                                   self._open(os.path.join(DATA, "리포트"))))
        m.add_command(label="전투 감지 설정…", command=self.open_detect_settings)
        m.add_command(label="전리품 인식 설정…", command=self.open_ocr_settings)
        m.add_command(label="현재 영역을 기본값 파일로 저장 (배포용)", command=self.export_defaults)
        m.add_command(label="단축키 안내", command=self.show_help)
        m.add_separator()
        self.var_bag = tk.BooleanVar(value=bool(self.settings.get("bag_price", True)))
        m.add_checkbutton(label="가방 시세 (가방 아이템에 마우스를 올리면 육의전 가격)", variable=self.var_bag,
                          command=lambda: self.toggle_bag_price(self.var_bag.get()))
        self.var_auto_up = tk.BooleanVar(value=bool(self.settings.get("auto_update", True)))
        m.add_checkbutton(label="자동 업데이트 (프로그램·시세표)", variable=self.var_auto_up,
                          command=lambda: (self.settings.__setitem__("auto_update", self.var_auto_up.get()),
                                           self.save_settings()))
        m.add_command(label=f"업데이트 확인 (현재 v{VERSION})", command=self.check_update_now)
        m.add_separator()
        m.add_command(label="종료", command=self.quit)
        self.menu = m
        self._menu_has_status = False
        self.root.bind("<Button-3>", lambda e: self.open_menu())

    def open_pos_window(self):
        """거상 창 위치 고정: 클라마다 모니터 그림(3x3 칸)을 눌러 자리를 정함. 지금 창 위치가 파랗게 실시간 표시"""
        if getattr(self, "pos_win", None) and self.pos_win.winfo_exists():
            self.pos_win.lift()
            return
        ACC, ACC_D, CELL, CELL_H, CARD, LINE = "#2b8fc6", "#1d5f86", "#2c3038", "#3a404b", "#1d2026", "#111317"
        w = tk.Toplevel(self.root)
        w.title("거상 위치 고정")
        w.configure(bg=BG, padx=12, pady=10)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        self.pos_win = w
        wp = self.settings.setdefault("win_pos", {})
        ms = monitors() or [(0, 0, 1920, 1080)]
        n = len(self.sessions)
        CW, CH = 300, max(120, min(200, int(300 * ms[0][3] / max(1, ms[0][2]))))

        head = tk.Frame(w, bg=BG)
        head.grid(row=0, column=0, columnspan=max(1, n), sticky="ew", pady=(0, 8))
        tk.Label(head, text="거상 창 위치", bg=BG, fg=TEXT, font=F(13, True)).pack(side="left")
        lb_cnt = tk.Label(head, text="", bg=CHIP, fg=TEXT, font=F(9), padx=7)
        lb_cnt.pack(side="left", padx=8)

        def chip(text, cmd):
            b = tk.Label(head, text=text, bg="#1b2a36", fg="#cfe9f7", font=F(9, True), padx=10, pady=3, cursor="hand2")
            b.bind("<Button-1>", lambda e: cmd())
            b.pack(side="right", padx=(6, 0))
            return b

        def toggle_lock():
            self.settings["win_lock"] = not self.settings.get("win_lock", True)
            self.save_settings()
            paint_lock()

        def paint_lock():
            on = self.settings.get("win_lock", True)
            bt_lock.config(text=("◉ 계속 고정 켜짐" if on else "○ 계속 고정 꺼짐"), fg=("#cfe9f7" if on else SUB))
        chip("⤓ 지금 정렬", lambda: self.apply_win_pos(force=True))
        bt_lock = chip("", toggle_lock)
        paint_lock()
        tk.Label(w, text="칸을 누르면 그 자리로 바로 옮겨요.  파란 사각형이 지금 거상 창 위치예요.",
                 bg=BG, fg=SUB, font=F(9)).grid(row=1, column=0, columnspan=max(1, n), sticky="w", pady=(0, 8))

        cards = []
        for i in range(n):
            card = tk.Frame(w, bg=CARD, highlightthickness=1, highlightbackground=BORDER, padx=10, pady=8)
            card.grid(row=2, column=i, padx=(0 if i == 0 else 6, 0), pady=(0, 2), sticky="n")   # 클라 카드 가로 한 줄
            top = tk.Frame(card, bg=CARD)
            top.pack(fill="x")
            tk.Label(top, text=str(i + 1), bg="#3a3322", fg=GOLD, font=F(11, True), width=2).pack(side="left")
            lb_name = tk.Label(top, text="", bg=CARD, fg=TEXT, font=F(10, True))
            lb_name.pack(side="left", padx=8)
            seg = tk.Frame(top, bg=LINE)
            seg.pack(side="right")
            cv = tk.Canvas(card, width=CW, height=CH, bg=CARD, highlightthickness=0, cursor="hand2")
            cv.pack(pady=(8, 6))
            bot = tk.Frame(card, bg=CARD)
            bot.pack(fill="x")
            lb_state = tk.Label(bot, text="", bg=CARD, fg=SUB, font=F(9))
            lb_state.pack(side="left")
            bt_off = tk.Label(bot, text="고정 해제", bg=CHIP, fg=SUB, font=F(9), padx=8, pady=2, cursor="hand2")
            bt_off.pack(side="right")
            c = {"i": i, "cv": cv, "name": lb_name, "state": lb_state, "seg": seg, "segs": [], "hover": None,
                 "mon": int((wp.get(str(i)) or {}).get("mon", 0)) % len(ms)}
            bt_off.bind("<Button-1>", lambda e, c=c: (self.set_win_pos(c["i"], None, 0), draw(c)))
            for mi in range(len(ms)):
                b = tk.Label(seg, text=str(mi + 1), font=F(9, True), width=3, pady=1, cursor="hand2")
                b.pack(side="left", padx=1, pady=1)
                b.bind("<Button-1>", lambda e, c=c, mi=mi: pick_mon(c, mi))
                c["segs"].append(b)
            if len(ms) < 2:
                seg.pack_forget()
            cv.bind("<Motion>", lambda e, c=c: hover(c, e))
            cv.bind("<Leave>", lambda e, c=c: (c.__setitem__("hover", None), draw(c)))
            cv.bind("<Button-1>", lambda e, c=c: click(c, e))
            cards.append(c)

        def geom(c):
            mx, my, mw, mh = ms[c["mon"]]
            s = min((CW - 8) / mw, (CH - 8) / mh)
            ox, oy = (CW - mw * s) / 2, (CH - mh * s) / 2
            return mx, my, mw, mh, s, ox, oy

        def cell_at(c, e):
            mx, my, mw, mh, s, ox, oy = geom(c)
            col, row = int((e.x - ox) / (mw * s / 3)), int((e.y - oy) / (mh * s / 3))
            return (row, col) if 0 <= row < 3 and 0 <= col < 3 and e.x >= ox and e.y >= oy else None

        def hover(c, e):
            h = cell_at(c, e)
            if h != c["hover"]:
                c["hover"] = h
                draw(c)

        def click(c, e):
            h = cell_at(c, e)
            if h:
                self.set_win_pos(c["i"], GRID[h[0]][h[1]], c["mon"])
                draw(c)

        def pick_mon(c, mi):
            c["mon"] = mi
            cur = wp.get(str(c["i"]))
            if cur:                                   # 이미 고정돼 있으면 같은 자리 그대로 그 모니터로
                self.set_win_pos(c["i"], cur["pos"], mi)
            draw(c)

        def draw(c):
            cv, i = c["cv"], c["i"]
            cv.delete("all")
            mx, my, mw, mh, s, ox, oy = geom(c)
            cw, ch, gap = mw * s / 3, mh * s / 3, 3
            cur = wp.get(str(i)) or {}
            for r in range(3):
                for k in range(3):
                    x0, y0 = ox + k * cw, oy + r * ch
                    fixed = cur.get("pos") == GRID[r][k] and int(cur.get("mon", 0)) == c["mon"]
                    fill = CELL_H if c["hover"] == (r, k) else CELL
                    cv.create_rectangle(x0 + gap / 2, y0 + gap / 2, x0 + cw - gap / 2, y0 + ch - gap / 2,
                                        fill=fill, outline=(GOLD if fixed else ""), width=2)
            h = self.wins.resolve(i)
            fr = window_frame(h) if h else None
            if fr:                                    # 지금 거상 창 (이 모니터와 겹치는 부분만)
                x0, y0 = max(fr[0], mx), max(fr[1], my)
                x1, y1 = min(fr[2], mx + mw), min(fr[3], my + mh)
                if x1 > x0 and y1 > y0:
                    cv.create_rectangle(ox + (x0 - mx) * s, oy + (y0 - my) * s, ox + (x1 - mx) * s, oy + (y1 - my) * s,
                                        fill=ACC_D, outline=ACC, width=2)
                    for k in (1, 2):                  # 칸 선이 창 위로도 보이게
                        cv.create_line(ox + k * cw, oy, ox + k * cw, oy + mh * s, fill=CARD, width=gap)
                        cv.create_line(ox, oy + k * ch, ox + mw * s, oy + k * ch, fill=CARD, width=gap)
            if c["hover"]:
                r, k = c["hover"]
                cv.create_text(ox + (k + .5) * cw, oy + (r + .5) * ch, text=GRID[r][k], fill=TEXT, font=F(9, True))
            # 머리글·상태
            if h:
                t = (window_title(h) or "거상").strip()
                c["name"].config(text=t[:16], fg=TEXT)
            else:
                c["name"].config(text="미실행", fg=DIM)
            for mi, b in enumerate(c["segs"]):
                b.config(bg=(ACC if mi == c["mon"] else LINE), fg=(TEXT if mi == c["mon"] else SUB))
            if cur:
                mon_t = f"모니터 {int(cur.get('mon', 0)) + 1} · " if len(ms) > 1 else ""
                c["state"].config(text=f"● {mon_t}{cur['pos']} 고정", fg=GOLD)
            else:
                c["state"].config(text="고정 안 함", fg=DIM)

        def loop():
            if not w.winfo_exists():
                return
            run = 0
            for c in cards:
                draw(c)
                run += bool(self.wins.resolve(c["i"]))
            lb_cnt.config(text=f"{run} / {n}")
            w.after(500, loop)
        loop()
        w.update_idletasks()
        x = self.root.winfo_x()
        y = self.root.winfo_y() + self.root.winfo_height() + 4
        mx, my, mw, mh = self._work_area(self.root.winfo_x() + 10, self.root.winfo_y() + 10)
        if y + w.winfo_reqheight() > my + mh:
            y = self.root.winfo_y() - w.winfo_reqheight() - 30
        x, y = self._clamp_pos(x, y, w.winfo_reqwidth(), w.winfo_reqheight() + 30, mx + 10, my + 10)
        w.geometry(f"+{x}+{y}")

    def set_win_pos(self, i, pos, mon):
        wp = self.settings.setdefault("win_pos", {})
        if pos:
            wp[str(i)] = {"pos": pos, "mon": mon}
        else:
            wp.pop(str(i), None)
        self.save_settings()
        self.apply_win_pos(force=True)

    def apply_win_pos(self, force=False):
        """정해 둔 자리로 거상 창 이동. force=False(자동)일 땐 '계속 고정'이 켜져 있거나 새로 찾은 창만"""
        wp = self.settings.get("win_pos") or {}
        if not wp:
            return
        seen = getattr(self, "_placed", {})
        self._placed = seen
        moved = 0
        for i in range(len(self.sessions)):
            c = wp.get(str(i))
            if not c:
                continue
            h = self.wins.resolve(i)
            if not h:
                continue
            if force or self.settings.get("win_lock", True) or seen.get(i) != h:
                try:
                    if place_window(h, c["pos"], int(c.get("mon", 0))):
                        moved += 1
                except Exception as ex:
                    print("place error:", ex)
                seen[i] = h                      # 새로 켠 창은 한 번은 꼭 자리로
        if force and moved:
            self.notice(f"거상 창 {moved}개를 정해 둔 자리로 옮겼어요")

    def open_menu(self):
        x, y = self.root.winfo_pointerxy()
        self.menu.tk_popup(x, y)

    def _battle_menu(self, e):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="완료 전투 +1", command=lambda: self.s.adjust_battles(1))
        m.add_command(label="완료 전투 -1", command=lambda: self.s.adjust_battles(-1))
        m.add_command(label="진행 중 전투 취소", command=self.s.cancel_battle)
        m.tk_popup(e.x_root, e.y_root)
        return "break"

    def _open(self, path):
        if not os.path.exists(path):
            messagebox.showinfo(APP_NAME, f"아직 파일이 없어요.\n{path}", parent=self.root)
            return
        try:
            os.startfile(path)
        except Exception as ex:
            messagebox.showerror(APP_NAME, str(ex), parent=self.root)

    def set_topmost(self):
        self.settings["top_mode"] = "off" if self.settings.get("top_mode", "game") != "off" else "game"
        self.save_settings()
        self._paint_top_btn()
        self.apply_top()

    def _paint_top_btn(self):
        on = self.settings.get("top_mode", "game") != "off"
        self.bt_top.config(text=("☑ 맨 위" if on else "☐ 맨 위"), fg=(TEXT if on else SUB))
        self.bt_top._fg = TEXT if on else SUB

    def _popup_under(self, widget, menu):
        menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())

    def open_opacity_menu(self, widget):
        op = tk.Menu(self.root, tearoff=0)
        op.add_command(label="투명도", state="disabled")
        cur = float(self.settings.get("opacity", 1.0))
        for v in (1.0, 0.9, 0.8, 0.7, 0.6):
            op.add_command(label=("   ● " if abs(cur - v) < .01 else "   ○ ") + f"{int(v * 100)}%",
                           command=lambda v=v: self.set_opacity(v))
        op.add_separator()
        op.add_command(label="바탕색", state="disabled")
        for name, b, pn, ch in THEMES:
            op.add_command(label=f"   {name}", command=lambda b=b, pn=pn, ch=ch: self.set_theme(b, pn, ch))
        op.add_command(label="   직접 고르기…", command=self.pick_theme)
        self._popup_under(widget, op)

    def open_clients_menu(self, widget):
        cl = tk.Menu(self.root, tearoff=0)
        for n in (1, 2, 3):
            cl.add_command(label=("● " if n == len(self.sessions) else "○ ") + f"{n}개",
                           command=lambda n=n: (self.set_clients(n), self.bt_clients.config(text=f"클라 {n}")))
        self._popup_under(widget, cl)

    def apply_top(self):
        """맨 위 표시: 'game' 이면 거상 창(또는 이 프로그램)이 앞에 있을 때만 맨 위, 다른 창이 앞이면 뒤로"""
        mode = self.settings.get("top_mode", "game")
        if mode == "always":
            on = True
        elif mode == "off":
            on = False
        else:
            on = self._top_now if self._top_now is not None else True
            try:
                fg = foreground_window()
                if fg:
                    if window_pid(fg) == os.getpid():
                        on = True if self._top_now is None else self._top_now   # 이 프로그램을 누른 경우: 그대로
                    else:
                        exes = {(v or {}).get("exe") for v in self.settings.get("windows", {}).values()}
                        exes.add(self.wins.default_exe or "gersang.exe")
                        exe = (window_exe(fg) or "").lower()
                        on = bool(exe) and exe in {(e or "").lower() for e in exes if e}
            except Exception:
                pass
        if on != self._top_now:
            self._top_now = on
            try:
                self.root.attributes("-topmost", on)
                if on:
                    self.root.lift()
            except Exception:
                pass
        self.save_settings()

    def set_theme(self, bg, panel, chip):
        """바탕색 바꾸기: 지금 떠 있는 모든 위젯의 바탕·칸·칩 색을 새 색으로 바꿈"""
        global BG, PANEL, CHIP
        mapping = {BG.lower(): bg, PANEL.lower(): panel, CHIP.lower(): chip}

        def walk(w):
            for opt in ("bg", "background", "selectcolor", "activebackground"):
                try:
                    cur = str(w.cget(opt)).lower()
                except tk.TclError:
                    continue
                if cur in mapping:
                    try:
                        w.configure(**{opt: mapping[cur]})
                    except tk.TclError:
                        pass
            for c in w.winfo_children():
                walk(c)
        walk(self.root)
        BG, PANEL, CHIP = bg, panel, chip
        self.settings["theme"] = {"bg": bg, "panel": panel, "chip": chip}
        self._chip_sig = None
        self.save_settings()

    def pick_theme(self):
        from tkinter import colorchooser
        c = colorchooser.askcolor(color=BG, title="바탕색 고르기 (어두운 색 추천)", parent=self.root)
        if c and c[1]:
            self.set_theme(c[1], _shade(c[1], 0.08), _shade(c[1], 0.16))

    def set_opacity(self, v):
        self.settings["opacity"] = v
        self.root.attributes("-alpha", v)
        self.save_settings()

    def set_clients(self, n):
        self.settings["clients"] = n
        while len(self.sessions) < n:
            self.sessions.append(Session(f"클라 {len(self.sessions) + 1}"))
        if len(self.sessions) > n:
            for s in self.sessions[n:]:
                if s.elapsed() > 0 or s.loot:
                    append_log(P_LOG, s, self.db)
                    self.ledger.hold(s, self.db)
            self.sessions = self.sessions[:n]
        self.cur = min(self.cur, n - 1)
        self.save_settings()
        self._chip_sig = None

    def reload_prices(self):
        self.db.load()
        self._chip_sig = None

    def show_help(self):
        hk = self.settings["hotkeys"]
        messagebox.showinfo(APP_NAME, (
            "· 전리품 추가: '전리품 획득 목록' 창의 ＋ 추가\n"
            f"{hk.get('client1', 'F10')} / {hk.get('client2', 'F11')} / {hk.get('client3', 'F12')}  1·2·3번째 거상 클라이언트로 전환\n\n"
            "· 자동감지 ON: 전투 화면이 보이면 전투 시작, 필드로 돌아오면 완료 전투 +1\n"
            "  첫 전투 때 사냥이 자동 시작되고, 전투 없이 1분이 지나면\n"
            "  마지막 전투가 끝난 시각으로 사냥이 자동 일시정지돼요 (⚙ 감지설정에서 시간 변경)\n"
            "· 완료 전투 칸 우클릭: ±1 보정, 진행 중 전투 취소\n"
            "· 전리품 칩 우클릭: 수량·단가·상재/육의전 수정, 삭제\n"
            "· 창 아무 곳이나 끌어서 이동, 창 가장자리를 끌어서 크기 조절, 우클릭 메뉴\n"
            "· 단축키 변경: 설정 → 단축키 설정 (클라마다 원하는 키 지정)\n"
            "· 단가: prices.csv (메뉴 → 시세표 다시 읽기)"), parent=self.root)

    # ------------------------------------------------------------ 계정 (다른 PC와 기록 함께 쓰기)
    def _cloud(self):
        import cloud
        return cloud.Cloud(self.settings.setdefault("cloud", {}))

    def _cloud_apply(self, data, why=""):
        """서버 기록을 합친 뒤 화면 다시 읽기 → 요약 문구"""
        import cloud
        got = cloud.merge_into(DATA, self.settings, self.db, data)
        self.ledger = DailyLedger(P_DAILY)
        self._set_others(data)
        self.save_settings()
        self._prices_changed()
        parts = [f"달력 {got['days']}일", f"사냥 기록 {got['logs']}줄", f"시세 {got['prices']}개", f"배운 그림 {got['icons']}개"]
        return f"{why}계정 기록을 합쳤어요 · " + ", ".join(parts)

    def cloud_push(self, wait=False):
        """이 PC 기록을 계정에 올림 (로그인 상태일 때만)"""
        import cloud
        c = self._cloud()
        if not (cloud.configured(c.cfg) and c.logged_in):
            return

        def work():
            try:
                d = c.sync(cloud.pack(DATA, self.settings, self.db))
                self.root.after(0, lambda: self._set_others(d))
                self.settings["cloud"]["last_push"] = time.strftime("%m/%d %H:%M")
            except Exception as ex:
                self.settings["cloud"]["last_error"] = str(ex)
        if wait:
            t = threading.Thread(target=work, daemon=True)
            t.start()
            t.join(8)
        else:
            threading.Thread(target=work, daemon=True).start()

    def cloud_worker(self):
        """켤 때: 계정 기록 가져와 합치기(다른 PC에서 쓰는 중이면 알림) → 이후 3분마다 올리기"""
        import cloud
        time.sleep(6)
        c = self._cloud()
        if cloud.configured(c.cfg) and c.logged_in:
            try:
                data, dev, ts = c.fetch()
                if dev and dev != cloud.DEVICE and time.time() - ts < 240:
                    self.root.after(0, lambda: self.notice(
                        f"다른 PC({dev})에서 프로그램을 쓰는 중일 수 있어요 — 동시에 쓰면 기록이 어긋날 수 있어요", ms=12000))
                if data:
                    self.root.after(0, lambda: self.notice(self._cloud_apply(data, "켤 때 "), ms=8000))
            except Exception as ex:
                err = str(ex)
                self.root.after(0, lambda: self.notice(f"계정 기록을 못 가져왔어요: {err}", ms=8000))
        while True:
            time.sleep(180)
            try:
                self.cloud_push()
            except Exception:
                pass

    def day_sum(self, day):
        """달력 하루 합계 = 이 PC + 같은 계정의 다른 PC들 → (합계, [(PC이름, 금액)])"""
        d = self.ledger.days.get(day) or {}
        total = int(d.get("total", 0) or 0)
        parts = []
        for dev, days in (getattr(self, "cloud_others", None) or {}).items():
            v = int(((days or {}).get(day) or {}).get("total", 0) or 0)
            if v:
                parts.append((dev, v))
                total += v
        return total, parts

    def _set_others(self, data):
        """서버 기록에서 다른 PC 몫을 꺼내 저장(꺼진 상태에서도 달력에 보이게) + 달력 새로 그리기"""
        import cloud
        self.cloud_others = cloud.others_of(data)
        save_json(os.path.join(DATA, "cloud_others.json"), self.cloud_others)
        if getattr(self, "_cal_draw", None):
            try:
                self._cal_draw()
            except Exception:
                pass

    def _paint_acc_btn(self):
        """오른쪽 위 계정 버튼: 로그인 안 됨 → '로그인', 로그인 → 이메일 앞부분"""
        b = getattr(self, "bt_acc", None)
        if not b:
            return
        c = self.settings.get("cloud") or {}
        if c.get("refresh_token"):
            name = (c.get("email") or "계정").split("@")[0][:10]
            b.config(text=f"● {name}", fg=GOLD)
            b._fg = GOLD
        else:
            b.config(text="로그인", fg=SUB)
            b._fg = SUB

    def open_account(self):
        """계정 창: 가입 / 로그인 / 기록 가져오기 / 올리기 / 로그아웃"""
        import cloud
        if getattr(self, "acc_win", None) and self.acc_win.winfo_exists():
            self.acc_win.lift()
            return
        w = tk.Toplevel(self.root)
        w.title("계정")
        w.configure(bg=BG, padx=16, pady=12)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        w.geometry(f"+{self.root.winfo_x()}+{self.root.winfo_y() + self.root.winfo_height() + 4}")
        self.acc_win = w
        body = tk.Frame(w, bg=BG)
        body.pack(fill="both")
        msg = tk.Label(w, text="", bg=BG, fg=GOLD, font=F(8), justify="left", wraplength=330)
        msg.pack(anchor="w", pady=(8, 0))
        c = self._cloud()

        def run(fn, done_text=None, after=None):
            msg.config(text="처리 중…", fg=SUB)

            def work():
                try:
                    r = fn()
                    self.save_settings()
                    def ui():
                        draw()
                        if after:
                            after(r)
                        else:
                            msg.config(text=done_text or r or "완료", fg=GOLD)
                    self.root.after(0, ui)
                except Exception as ex:
                    e = str(ex)
                    self.root.after(0, lambda: msg.config(text=e, fg=RED))
            threading.Thread(target=work, daemon=True).start()

        def draw():
            self._paint_acc_btn()
            for ch in body.winfo_children():
                ch.destroy()
            if not cloud.configured(c.cfg):
                tk.Label(body, text="계정 서버가 아직 준비되지 않았어요.\n다음 업데이트에서 사용할 수 있어요.",
                         bg=BG, fg=SUB, font=F(9), justify="left").pack(anchor="w")
                return
            if not c.logged_in:
                tk.Label(body, text="계정에 로그인하면 다른 컴퓨터에서도 달력·사냥 기록·시세·배운 그림을 함께 써요",
                         bg=BG, fg=SUB, font=F(8), wraplength=330, justify="left").pack(anchor="w", pady=(0, 8))
                tk.Label(body, text="이메일", bg=BG, fg=TEXT, font=F(9)).pack(anchor="w")
                e1 = tk.Entry(body, width=32, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=F(10))
                e1.pack(anchor="w", pady=(0, 6), ipady=3)
                e1.insert(0, c.email)
                tk.Label(body, text="비밀번호 (6자 이상)", bg=BG, fg=TEXT, font=F(9)).pack(anchor="w")
                e2 = tk.Entry(body, width=32, show="•", bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=F(10))
                e2.pack(anchor="w", pady=(0, 8), ipady=3)
                row = tk.Frame(body, bg=BG)
                row.pack(anchor="w")

                def do_login(signup=False):
                    em, pw = e1.get().strip(), e2.get()
                    r = c.signup(em, pw) if signup else c.login(em, pw)
                    data = c.fetch()[0] if c.logged_in else None   # 네트워크는 여기서 (창이 멈추지 않게)
                    return (r, data)

                def after_login(res):
                    r, data = res
                    if not c.logged_in:
                        msg.config(text=r, fg=GOLD)
                        return
                    txt = self._cloud_apply(data) if data else "계정에 아직 기록이 없어요 — 이 PC 기록을 올릴게요"
                    self.cloud_push()
                    msg.config(text=txt, fg=GOLD)
                self._btn(row, "로그인", lambda: run(do_login, after=after_login), pack=False).pack(side="left", padx=(0, 6))
                self._btn(row, "가입", lambda: run(lambda: do_login(True), after=after_login), pack=False).pack(side="left")
                e2.bind("<Return>", lambda e: run(do_login, after=after_login))
                return
            tk.Label(body, text=f"로그인: {c.email}", bg=BG, fg=TEXT, font=F(10, True)).pack(anchor="w")
            info = c.cfg.get("last_push")
            tk.Label(body, text=(f"마지막으로 올림: {info} · 3분마다·끌 때 자동으로 올려요" if info else
                                 "3분마다·끌 때 이 PC 기록을 자동으로 올려요"),
                     bg=BG, fg=SUB, font=F(8)).pack(anchor="w", pady=(2, 8))
            row = tk.Frame(body, bg=BG)
            row.pack(anchor="w")

            def pull():
                return c.fetch()[0]

            def pulled(data):
                msg.config(text=self._cloud_apply(data) if data else "계정에 아직 기록이 없어요", fg=GOLD)

            def push():
                d = c.sync(cloud.pack(DATA, self.settings, self.db))
                self.root.after(0, lambda: self._set_others(d))
                c.cfg["last_push"] = time.strftime("%m/%d %H:%M")
                return "이 PC 기록을 계정에 올렸어요"
            self._btn(row, "기록 가져오기", lambda: run(pull, after=pulled), pack=False).pack(side="left", padx=(0, 6))
            self._btn(row, "지금 올리기", lambda: run(push), pack=False).pack(side="left", padx=(0, 6))
            self._btn(row, "로그아웃", lambda: (c.logout(), self.save_settings(), msg.config(text="로그아웃했어요", fg=SUB), draw()),
                      pack=False).pack(side="left")
            tk.Label(body, text="가져오기는 '합치기'예요: 달력은 날짜별(같은 날은 금액이 큰 쪽), 사냥 기록은 없는 줄만 추가해서\n"
                                "이 PC 기록이 지워지지 않아요. 두 PC에서 동시에 켜는 것만 피해 주세요.",
                     bg=BG, fg=DIM, font=F(8), justify="left").pack(anchor="w", pady=(8, 0))
        draw()
        self._btn(w, "닫기", w.destroy, pack=False).pack(anchor="e", pady=(8, 0))

    def import_old_data(self):
        """휴지통에서 되살린 예전 프로그램 폴더 등에서 달력·사냥 기록·배운 그림을 가져와 합침"""
        from tkinter import filedialog
        d = filedialog.askdirectory(parent=self.root, title="예전 프로그램 폴더 (또는 그 안의 GersangHunt_data) 고르기")
        if not d:
            return
        for cand in (d, os.path.join(d, "GersangHunt_data"), os.path.join(d, "GersangHunt", "GersangHunt_data")):
            if os.path.exists(os.path.join(cand, "daily_profit.json")) or os.path.exists(os.path.join(cand, "settings.json")):
                d = cand
                break
        else:
            messagebox.showinfo(APP_NAME, "그 폴더에서 기록(daily_profit.json)을 찾지 못했어요.\n"
                                "예전 프로그램 폴더나 그 안의 GersangHunt_data 폴더를 골라 주세요.", parent=self.root)
            return
        n = migrate_data_folder(d, force=True)
        self.ledger = DailyLedger(P_DAILY)
        self.notice(f"예전 기록을 가져왔어요 · 달력 {n}일 추가 (같은 날은 금액이 큰 쪽)", ms=8000)

    def open_hotkey_settings(self):
        """클라마다 화면 전환 단축키 지정 (버튼을 누른 뒤 원하는 키를 누르면 바뀜)"""
        if getattr(self, "hk_win", None) and self.hk_win.winfo_exists():
            self.hk_win.lift()
            return
        w = tk.Toplevel(self.root)
        w.title("단축키 설정")
        w.configure(bg=BG, padx=14, pady=10)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        w.geometry(f"+{self.root.winfo_x()}+{self.root.winfo_y() + self.root.winfo_height() + 4}")
        self.hk_win = w
        tk.Label(w, text="클라 단축키", bg=BG, fg=TEXT, font=F(10, True)).grid(row=0, column=0, columnspan=3, sticky="w")
        tk.Label(w, text="버튼을 누른 뒤 원하는 키를 누르세요. (예: F10, CTRL+1, ALT+F2)\n"
                         "Esc = 취소, Delete = 단축키 없음",
                 bg=BG, fg=SUB, font=F(8), justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 8))
        hk = self.settings["hotkeys"]
        btns = {}
        state = {"wait": None}
        msg = tk.Label(w, text="", bg=BG, fg=GOLD, font=F(8))
        msg.grid(row=9, column=0, columnspan=3, sticky="w", pady=(6, 0))

        def label(a):
            return hk.get(a) or "(없음)"

        def paint():
            for a, b in btns.items():
                b.config(text=("키를 누르세요…" if state["wait"] == a else label(a)),
                         fg=(GOLD if state["wait"] == a else TEXT))

        def start(a):
            state["wait"] = a
            self.hk.set_bindings({})                         # 키를 고르는 동안은 단축키 잠시 끔 (눌러도 클라 전환 안 되게)
            msg.config(text="")
            paint()
            w.focus_force()

        def stop_wait():
            state["wait"] = None
            self.hk.set_bindings(hk)

        def keyname(e):
            ks = e.keysym.upper()
            if ks in ("SHIFT_L", "SHIFT_R", "CONTROL_L", "CONTROL_R", "ALT_L", "ALT_R", "WIN_L", "WIN_R"):
                return None                                  # 조합키만 누른 상태 → 다음 키 기다림
            names = {"PRIOR": "PAGEUP", "NEXT": "PAGEDOWN", "SCROLL_LOCK": "SCROLLLOCK", "GRAVE": "`"}
            ks = names.get(ks, ks)
            if ks.startswith("KP_") and ks[3:].isdigit():
                ks = "NUM" + ks[3:]
            if ks not in VK:
                return ""
            mods = []
            if e.state & 0x4:
                mods.append("CTRL")
            if e.state & 0x20000:                         # Windows Tk: ALT = 0x20000 (0x8 은 NumLock 켜짐이라 무시)
                mods.append("ALT")
            if e.state & 0x1:
                mods.append("SHIFT")
            return "+".join(mods + [ks])

        def on_key(e):
            a = state["wait"]
            if not a:
                return
            if e.keysym == "Escape":
                stop_wait()
                paint()
                return "break"
            if e.keysym in ("Delete", "BackSpace"):
                key = ""
            else:
                key = keyname(e)
                if key is None:
                    return "break"
                if not key:
                    msg.config(text="그 키는 쓸 수 없어요. F1~F12, 숫자, 영문, Home/End 등을 써 주세요")
                    return "break"
                if not any(m in key for m in ("CTRL", "ALT", "SHIFT")) and not key.startswith(("F", "NUM", "PAUSE", "SCROLL", "INSERT", "HOME", "END", "PAGE")) \
                        or key in ("F",):
                    msg.config(text="글자·숫자 키는 게임 입력과 겹쳐요. CTRL/ALT/SHIFT와 함께 눌러 주세요 (예: CTRL+1)")
                    return "break"
                for other, k in hk.items():
                    if other != a and k and k == key:
                        n = {"client1": "1번 클라", "client2": "2번 클라", "client3": "3번 클라",
                             "bag_geota": "가방 거타 보기"}.get(other, other)
                        msg.config(text=f"{key} 는 이미 '{n}' 단축키예요")
                        return "break"
            hk[a] = key
            self.settings["hotkeys"] = hk
            self.save_settings()
            stop_wait()
            paint()
            msg.config(text="저장했어요 · 바로 적용됨")
            return "break"

        for r, (a, lab) in enumerate((("client1", "1번 클라"), ("client2", "2번 클라"), ("client3", "3번 클라"),
                                      ("bag_geota", "가방 거타 보기"))):
            tk.Label(w, text=lab, bg=BG, fg=TEXT, font=F(9)).grid(row=2 + r, column=0, sticky="w", pady=3)
            b = tk.Button(w, text=label(a), width=14, bg=PANEL, fg=TEXT, activebackground=BADGE, activeforeground=TEXT,
                          relief="flat", bd=0, font=F(9, True), cursor="hand2", command=lambda a=a: start(a))
            b.grid(row=2 + r, column=1, sticky="w", padx=(10, 0), pady=3)
            btns[a] = b

        def reset():
            hk.update(DEFAULT_SETTINGS["hotkeys"])
            self.settings["hotkeys"] = hk
            self.save_settings()
            self.hk.set_bindings(hk)
            state["wait"] = None
            paint()
            msg.config(text="기본값(F10 / F11 / F12 / 가방 F1)으로 되돌렸어요")

        self._btn(w, "기본값", reset, pack=False).grid(row=8, column=0, sticky="w", pady=(8, 0))
        self._btn(w, "닫기", w.destroy, pack=False).grid(row=8, column=1, sticky="e", pady=(8, 0))
        w.bind("<KeyPress>", on_key)
        w.bind("<Destroy>", lambda e: e.widget is w and self.hk.set_bindings(hk))   # 창을 닫으면 단축키 다시 켬

    def _warn_hotkeys(self):
        if self.hk.failed:
            messagebox.showwarning(APP_NAME, "다른 프로그램이 이미 쓰고 있어 등록하지 못한 단축키: "
                                   + ", ".join(self.hk.failed)
                                   + "\n설정 → 단축키 설정에서 다른 키로 바꿔 주세요.", parent=self.root)

    # ------------------------------------------------------------ 동작
    def toggle_run(self):
        self.s.toggle_run()

    def toggle_battle(self):
        self.s.toggle_battle()

    def select_client(self, i):
        """F10/F11/F12: 1·2·3번째 거상 클라이언트 창을 맨 앞으로 가져와 조작할 수 있게 (측정기도 그 클라로)"""
        if i >= len(self.sessions):
            self.notice(f"클라 {i + 1} 없음 (⚙ 설정 → 클라 수)", ms=2500)
            return
        h = self.wins.resolve(i) or self._alive_h.get(i) or (self.wins.info(i) or {}).get("hwnd")
        if not (h and window_alive(h)):
            self.notice(f"{i + 1}번째 거상 클라이언트가 실행 중이 아니에요", ms=2500)
            return
        try:
            focus_window(h)
        except Exception as ex:
            print("focus error:", ex)
        self.cur = i
        self._chip_sig = None
        if self.loot_win and self.loot_win.winfo_exists():
            self.refresh_loot_list()

    def next_client(self):
        self.cur = (self.cur + 1) % len(self.sessions)
        self._chip_sig = None
        self.notice(f"{self.s.name} 보기" + (" (파티 묶음 켜짐: 전리품·수익은 합계)" if self.party_on() else ""), ms=2500)
        if self.loot_win and self.loot_win.winfo_exists():
            self.refresh_loot_list()

    def reset_session(self):
        """저장·초기화: 파티 묶음이 켜져 있으면 모든 클라, 아니면 지금 클라"""
        targets = list(self.sessions) if self.party_on() else [self.s]
        who = "모든 클라(파티 묶음)" if len(targets) > 1 else targets[0].name
        total = sum(t.profit(self.db) for t in targets)
        self.root.lift()
        ans = messagebox.askyesnocancel(
            APP_NAME, f"[{who}] 기록을 초기화합니다. (수익 {total:,}원)\n\n예: 사냥 기록에 저장한 뒤 초기화\n"
                      "아니오: 저장하지 않고 초기화", parent=self.root)
        if ans is None:
            return
        saved, failed = 0, []
        if ans:
            for t in targets:
                if not (t.elapsed() > 0 or t.loot):
                    continue
                try:
                    path = self._append_log_safe(t)
                    self.ledger.hold(t, self.db)        # 달력 기입은 거상 종료·프로그램 종료 때 (그때까지 맡아 둠)
                    saved += 1
                except Exception as ex:
                    failed.append(f"{t.name}: {ex}")
        if failed:                                      # 저장에 실패하면 초기화하지 않음 (기록이 사라지지 않게)
            messagebox.showerror(APP_NAME, "저장하지 못해서 초기화하지 않았어요.\n\n" + "\n".join(failed), parent=self.root)
            return
        for t in targets:
            t.reset()
        self._chip_sig = None
        self.autosave(reschedule=False)
        if ans and saved:
            self.notice(f"저장 완료 · {fmt_money_short(total)} · 사냥 기록({os.path.basename(path)})에 남기고 초기화했어요"
                        " — 달력에는 거상·프로그램 종료 때 기입", ms=10000)
        if getattr(self, "cal_win", None) and self.cal_win.winfo_exists():
            self._cal_draw()

    def _append_log_safe(self, t):
        """hunt_log.csv 가 엑셀 등에서 열려 있어 쓸 수 없으면 날짜 붙은 새 파일에 저장"""
        try:
            append_log(P_LOG, t, self.db)
            return P_LOG
        except PermissionError:
            alt = os.path.join(DATA, time.strftime("hunt_log_%Y%m%d.csv"))
            append_log(alt, t, self.db)
            return alt

    def handle_hotkeys(self):
        try:
            while True:
                a = self.hk_q.get_nowait()
                if a in ("client1", "client2", "client3"):
                    self.select_client(int(a[-1]) - 1)
                elif a == "bag_geota":
                    self.bag_geota()
        except queue.Empty:
            pass

    # ------------------------------------------------------------ 기본 영역 (처음 켰을 때 쓰는 영역)
    def _load_defaults(self):
        """exe에 들어 있는 defaults.json 과 저장소에서 받은 것 중 version 이 새로운 쪽"""
        bundled = load_json(P_DEFAULTS, {}) or {}
        cached = self.settings.get("defaults_cache") or {}
        best = cached if (cached.get("version") or "") > (bundled.get("version") or "") else bundled
        best.setdefault("sizes", {})
        return best

    def _apply_remote_defaults(self, data):
        self.settings["defaults_cache"] = data
        self.defaults = self._load_defaults()
        if not self.settings.get("game_exe") and self.defaults.get("game_exe"):
            self.wins.default_exe = self.defaults["game_exe"]
        self.detectors.clear()
        self.save_settings()
        self.notice("기본 영역 설정이 갱신됐어요")

    def client_size(self, i):
        h = self.wins.resolve(i)
        cl = client_rect(h) if h else None
        return f"{cl[2]}x{cl[3]}" if cl else None

    def default_cfg(self, i, kind):
        size = self.client_size(i)
        if not size:
            return None
        d = (self.defaults.get("sizes", {}).get(size) or {}).get(kind)
        return d if d and d.get("rel") else None

    def det_effective(self, i):
        """(설정, 출처) — 직접 지정한 영역이 있으면 그것, 없으면 기본 영역. 출처: custom/default/none"""
        u = self.det_cfg(i)
        if u.get("rel"):
            return u, "custom"
        d = self.default_cfg(i, "detect")
        return (d, "default") if d else (u, "none")

    def ocr_effective(self, i):
        u = self.settings["loot_ocr"]["clients"].get(str(i)) or {}
        if u.get("rel"):
            return u, "custom"
        d = self.default_cfg(i, "loot_ocr")
        return (d, "default") if d else (u, "none")

    def src_text(self, src):
        return {"custom": "직접 지정", "default": "기본 영역", "none": ""}[src]

    def export_defaults(self):
        """지금 직접 지정한 영역들을 배포용 기본값 파일로 저장 (창 크기별)"""
        data = load_json(P_DEFAULTS_EXPORT, {}) or {}
        data.setdefault("sizes", {})
        saved = []
        for i in range(len(self.sessions)):
            size = self.client_size(i)
            det_u = self.det_cfg(i)
            ocr_u = self.settings["loot_ocr"]["clients"].get(str(i)) or {}
            if not size or not (det_u.get("rel") or ocr_u.get("rel")):
                continue
            entry = data["sizes"].setdefault(size, {})
            if det_u.get("rel"):
                entry["detect"] = {k: det_u[k] for k in ("rel", "battle", "field") if det_u.get(k)}
            if ocr_u.get("rel"):
                entry["loot_ocr"] = {"rel": ocr_u["rel"], "invert": bool(ocr_u.get("invert"))}
                if ocr_u.get("text_color"):
                    entry["loot_ocr"]["text_color"] = ocr_u["text_color"]
                    entry["loot_ocr"]["tol"] = int(ocr_u.get("tol", 60))
            saved.append(f"{self.sessions[i].name} ({size})")
        if not saved:
            messagebox.showinfo(APP_NAME, "저장할 영역이 없어요.\n거상 창을 켠 상태에서 전투 감지·전리품 인식 영역을 먼저 지정해 주세요.",
                                parent=self.root)
            return
        data["game_exe"] = self.settings.get("game_exe") or self.defaults.get("game_exe", "")
        data["version"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save_json(P_DEFAULTS_EXPORT, data)
        messagebox.showinfo(APP_NAME, "기본 영역 파일을 저장했어요.\n\n" + "\n".join(saved) +
                            f"\n\n{P_DEFAULTS_EXPORT}\n\n이 파일을 저장소의 defaults.json 으로 올리면 모든 사용자의 "
                            "처음 영역이 이 값으로 정해져요. (각자 영역 지정으로 바꿀 수 있음)", parent=self.root)
        try:
            os.startfile(DATA)
        except Exception:
            pass

    # ------------------------------------------------------------ 거상 창 기준 영역
    def region_from_drag(self, rect, parent):
        """드래그한 화면 영역 → 그 아래 거상 창에 현재 클라를 연결하고 창 기준 상대 영역 반환 (실패 시 None)"""
        hwnd = getattr(self, "_drag_hwnd", 0) or root_window_at(rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
        if not hwnd or window_pid(hwnd) == os.getpid():
            messagebox.showwarning(APP_NAME, "거상 게임 창 위를 드래그해 주세요.\n(측정기 창이나 빈 화면이 잡혔어요)",
                                   parent=parent)
            return None
        cl = client_rect(hwnd)
        rel = to_relative(rect, cl) if cl else None
        if not rel:
            messagebox.showwarning(APP_NAME, "선택한 부분이 게임 창 안에 있지 않아요.", parent=parent)
            return None
        old = self.wins.info(self.cur) or {}
        if old.get("hwnd") and old.get("hwnd") != hwnd:
            others = [k for k in ("detect", "loot_ocr") if self.settings[k]["clients"].get(str(self.cur), {}).get("rel")]
            if others and not messagebox.askyesno(
                    APP_NAME, f"[{self.s.name}]을(를) 다른 게임 창에 연결합니다.\n"
                              "이미 지정한 다른 영역도 새 창 기준으로 바뀌어요. 계속할까요?", parent=parent):
                return None
        self.wins.bind(self.cur, hwnd)
        exe = (self.wins.info(self.cur) or {}).get("exe")
        if exe and not self.settings.get("game_exe"):
            self.settings["game_exe"] = exe          # 다른 클라도 이 exe 창에 자동 연결
            self.wins.default_exe = exe
        self.save_settings()
        return rel

    def win_desc(self, i):
        info = self.wins.info(i)
        if not info:
            return "연결된 거상 창 없음", DIM
        found = self.wins.resolve(i)
        name = info.get("title") or info.get("exe") or "?"
        if found:
            return f"연결된 창: {name}", GREEN
        return f"⚠ '{name}' 창을 찾을 수 없음 (게임이 꺼졌거나 최소화)", GOLD

    # ------------------------------------------------------------ 자동 감지
    def det_cfg(self, i):
        return self.settings["detect"]["clients"].setdefault(str(i), {})

    def get_detector(self, i):
        cfg, _ = self.det_effective(i)
        d = self.detectors.get(i)
        if d is None or d.cfg is not cfg:        # 직접 지정 ↔ 기본 영역이 바뀌면 새로
            d = self.detectors[i] = Detector(cfg)
        return d

    def toggle_detect(self):
        dc = self.settings["detect"]
        if not self.get_detector(self.cur).ready():
            dc["enabled"] = True
            self.open_detect_settings()
        else:
            dc["enabled"] = not dc["enabled"]
        for d in self.detectors.values():
            d.state, d.cand, d.cand_n = None, None, 0
        self.save_settings()

    def detect_loop(self):
        dc = self.settings["detect"]
        try:                                              # 프로그램을 또 실행하면 → 켜져 있는 이 창을 보여 줌
            if os.path.exists(SHOW_REQ):
                os.remove(SHOW_REQ)
                self.show_from_tray()
                self.notice("프로그램이 이미 켜져 있어요 (두 개를 동시에 켜면 전리품이 두 번 세져서 하나만 실행)", ms=6000)
        except Exception:
            pass
        try:
            for i, sess in enumerate(self.sessions):
                self.check_idle(sess)                # 감지 설정 여부와 관계없이 항상 검사
                det = self.get_detector(i)
                if not (dc["enabled"] and det.ready()):
                    continue
                rect = self.wins.abs_rect(i, det.cfg["rel"])   # 거상 창 위치를 따라감
                thumb = capture_thumb(rect, self.wins.resolve(i)) if rect else None   # 창이 없거나 최소화면 '판정 불가'
                tr = det.update(thumb, dc["max_diff"], dc["single_th"], dc["confirm"])
                if tr:
                    prev, new = tr
                    if new == "battle":
                        sess.battle_start()          # 사냥이 멈춰 있으면 자동 시작
                    elif new == "field" and prev == "battle":
                        sess.battle_end()            # 완료 전투 +1
            self.refresh_detect_status()
            self.apply_top()
            self.check_game_exit()
            self._pos_tick = getattr(self, "_pos_tick", 0) + 1
            if self._pos_tick % 3 == 0:              # 1.2초마다 창 위치 확인
                self.apply_win_pos()
        except Exception as ex:  # 감지 오류로 프로그램이 멈추지 않도록
            print("detect error:", ex)
        self.root.after(400, self.detect_loop)

    # ------------------------------------------------------------ 가방 시세: 아이템에 마우스를 올리면 커서 옆에 육의전·상재 가격
    def _paint_bag_btn(self):
        if getattr(self, "var_bag", None) is not None:   # 설정 메뉴의 체크 표시
            self.var_bag.set(bool(self.settings.get("bag_price", True)))

    def toggle_bag_price(self, on=None):
        self.settings["bag_price"] = (not self.settings.get("bag_price", True)) if on is None else bool(on)
        self.save_settings()
        self._paint_bag_btn()
        if not self.settings["bag_price"]:
            self._bag_hide()

    def bag_price_worker(self):
        """가방 아이템에 마우스를 올리면(0.25초 멈춤) 거상 아이템 설명창을 찾아
        ① 설명창의 아이템 그림을 학습한 그림·거타 그림과 비교 ② 그림 아래 흰 글씨 이름을 읽음
        → 둘을 합쳐 확실할 때만 커서 옆에 육의전 가격 표시 (틀린 가격을 보여 주지 않게)"""
        import difflib
        from PIL import Image
        from ocr import WinOcr, norm
        from icons import find_tooltip_icon
        from fuse import base_name
        time.sleep(5)
        eng = WinOcr()
        last_pos, still_since, done_at = None, 0.0, None
        while True:
            time.sleep(0.08)
            try:
                if not self.settings.get("bag_price", True):
                    continue
                pos = cursor_pos()
                if not pos:
                    continue
                now = time.monotonic()
                if last_pos is None or abs(pos[0] - last_pos[0]) > 6 or abs(pos[1] - last_pos[1]) > 6:
                    last_pos, still_since = pos, now
                    if done_at and (abs(pos[0] - done_at[0]) > 14 or abs(pos[1] - done_at[1]) > 14):
                        done_at = None
                        self._bag_cur = None
                        self.root.after(0, self._bag_hide)
                    continue
                if done_at or now - still_since < 0.25:
                    continue
                if now - still_since > 1.5:              # 1.5초 동안 설명창이 안 보이면 이 자리는 포기
                    done_at = pos
                    continue
                fg = foreground_window()
                exe = (window_exe(fg) or "").lower() if fg else ""
                if exe != (self.wins.default_exe or "gersang.exe").lower():
                    continue
                cl = client_rect(fg)
                if not cl:
                    continue
                x0, x1 = max(cl[0], pos[0] - 320), min(cl[0] + cl[2], pos[0] + 340)
                y0, y1 = max(cl[1], pos[1] - 60), min(cl[1] + cl[3], pos[1] + 300)
                if x1 - x0 < 120 or y1 - y0 < 120:
                    continue
                from detect import grab_window
                buf = grab_window(fg, x0, y0, x1 - x0, y1 - y0)
                if not buf:
                    continue
                img = Image.frombuffer("RGBA", (x1 - x0, y1 - y0), buf, "raw", "BGRA", 0, 1).convert("RGB")
                fr = find_tooltip_icon(img)
                if not fr:
                    continue                             # 아직 설명창이 안 떴음 → 조금 뒤 다시
                fx, fy, fs = fr
                L = round(fs * 63 / 56)                  # 테두리 바깥 크기
                bx, by = fx - (L - fs) // 2, fy - (L - fs) // 2
                # ① 그림: 설명창 그림은 테두리 안에서 약 3/4 크기 (뒤가 반투명이라 가방 칸이 비침)
                img_name, img_diff, img_gap, img_alts = None, 999, 0, []
                idb = getattr(self, "icon_db", None)
                if idb:
                    best = None
                    for k in (0.72, 0.75, 0.79):
                        sz = round(L * k)
                        r = idb.match_at(img, bx + (L - sz) // 2, by + (L - sz) // 2, sz)
                        if r[0] and (best is None or r[1] < best[1]):
                            best = r
                    if best:
                        img_name, img_diff, img_gap, img_alts = best
                img_ok = bool(img_name) and img_diff <= 70 and img_gap >= 10
                # ② 글자: 그림 칸 바로 아래 흰 글씨 이름
                txt_name, exact = None, False
                if eng.ok:
                    tx0 = x0 + max(0, bx - 90)
                    ty0 = y0 + by + L + 2
                    tw = min(L + 180, x1 - tx0)
                    th = min(70, y1 - ty0)
                    if tw > 40 and th > 15:
                        lines = eng.read((tx0, ty0, tw, th), scale=3, bright=200, hwnd=fg) or []
                        txt_name = self._bag_match(lines, difflib, norm)
                        exact = bool(txt_name) and any(norm(ln) == norm(txt_name) for ln in lines)
                # ③ 합치기
                name = None
                if txt_name and img_name and (base_name(txt_name) in {base_name(x) for x in (img_alts or [img_name])}):
                    name = txt_name                      # 둘이 같은 아이템 → 확정 (글자 이름 사용: 거래불가 등 구분)
                elif txt_name and exact and not img_ok:
                    name = txt_name                      # 글자가 정확히 읽힘 + 그림은 확실하지 않음
                elif img_ok and not txt_name:
                    name = img_name                      # 글자를 못 읽음 + 그림은 확실
                elif txt_name and img_ok:                # 둘이 다름 → 정확한 글자 > 아주 확실한 그림 > 표시 안 함
                    name = txt_name if exact else (img_name if img_diff <= 55 and img_gap >= 20 else None)
                elif txt_name:
                    name = txt_name if exact else None
                done_at = pos
                if not name:
                    continue
                name = same_item(name)
                self._bag_cur = (name, time.monotonic())
                self.root.after(0, lambda n=name, p=pos: self._bag_show(n, p))
            except Exception as ex:
                print("bag price:", ex)
                time.sleep(1)

    def set_yuk_price(self, name, price):
        """육의전 가격 저장 (거타에서 복사한 값 등) → 시세표·전리품 목록·가방 툴팁에 바로 적용"""
        if not name or not price:
            return
        self.db.set_price(name, int(price), "육의전")
        self.settings.setdefault("yuk_time", {})[name] = time.strftime("%m/%d %H:%M")
        self.save_settings()
        self.yuk_live[name] = (int(price), time.strftime("%H:%M"))
        self._prices_changed()

    def clip_price(self, t):
        """복사한 글자에서 가격 찾기: 숫자만 복사 → 그 숫자 / 거타 페이지 전체 복사 → 매물 가격('400,000냥') 중 최저가"""
        t = (t or "").strip()
        if not t or len(t) > 200000:
            return None
        one = re.fullmatch(r"[^\d]{0,6}(\d[\d,]*)\s*(원|냥)?\s*", t)
        if one:
            v = int(one.group(1).replace(",", ""))
            return v if v > 0 else None
        vals = [int(x.replace(",", "")) for x in re.findall(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{3,})냥", t)]
        vals = [v for v in vals if v >= 100]
        return min(vals) if vals else None

    def open_geota_for(self, name, on_price=None):
        """거타 청룡 육의전 매물 페이지를 열고, 5분 동안 복사(Ctrl+C)한 내용에서 가격을 찾으면 저장"""
        from market import URL
        import urllib.parse as _up
        q = re.sub(r"\(?거래불가\)?", "", name).strip()
        webbrowser.open(URL.format(_up.quote(q)))

        def clip():
            try:
                return self.root.clipboard_get()
            except Exception:
                return ""
        tok = object()
        self._clip_tok = tok
        until = time.monotonic() + 300

        def watch(base):
            if getattr(self, "_clip_tok", None) is not tok or time.monotonic() > until:
                return
            t = clip()
            if t != base:
                pr = self.clip_price(t)
                if pr:
                    self.set_yuk_price(name, pr)
                    self.notice(f"{name} 육의전 {pr:,}원 저장 (거타에서 복사)", ms=6000)
                    if on_price:
                        on_price(pr)
                    return
                base = t
            self.root.after(600, lambda: watch(base))
        watch(clip())
        self.notice(f"{name}: 거타에서 최저가를 드래그해 Ctrl+C (또는 Ctrl+A → Ctrl+C) 하면 자동 저장", ms=10000)

    def bag_geota(self):
        """단축키(기본 F1): 지금 가방에서 마우스를 올린 아이템의 거타 육의전 페이지 열기"""
        cur = getattr(self, "_bag_cur", None)
        if not cur or time.monotonic() - cur[1] > 20:
            self.notice("가방 아이템에 마우스를 올려 가격 창이 뜬 상태에서 눌러 주세요", ms=4000)
            return
        name = cur[0]
        pos = cursor_pos()
        self.open_geota_for(name, on_price=lambda pr: pos and self._bag_show(name, pos, refresh=True))

    def _bag_match(self, lines, difflib, norm):
        """읽은 줄 중 시세표 아이템 이름과 맞는 첫 줄 (능력치·무게 줄은 건너뜀)"""
        if not hasattr(self, "_bag_names") or self._bag_names[0] != len(self.db.items):
            mp = {norm(n): n for n in self.db.items}
            self._bag_names = (len(self.db.items), mp, list(mp))
        _, mp, keys = self._bag_names
        for ln in lines:
            k = norm(ln)
            if len(k) < 2 or re.search(r"무게|레벨|요구|저항|:|\d{2,}", ln):
                continue
            if k in mp:
                return mp[k]
            close = difflib.get_close_matches(k, keys, n=1, cutoff=0.8)
            if close:
                return mp[close[0]]
        return None

    def _bag_fetch(self, name, pos):
        err = ""
        try:
            from market import yuk_price
            price, err = yuk_price(name)
        except Exception as ex:
            price, err = None, f"접속 거부 ({ex})"
        if err and not price:                       # 조회 자체가 안 됨 ≠ 매물 없음
            self.yuk_fail = (err, time.strftime("%H:%M"))
        else:
            self.yuk_fail = None
            self.yuk_live[name] = (price or 0, time.strftime("%H:%M"))
        self.root.after(0, lambda: self._bag_show(name, pos, refresh=True))

    def _bag_show(self, name, pos, refresh=False):
        w = getattr(self, "_bag_win", None)
        if refresh and not (w and w.winfo_exists() and getattr(w, "_name", None) == name):
            return
        if not (w and w.winfo_exists()):
            w = self._bag_win = tk.Toplevel(self.root)
            w.overrideredirect(True)
            w.attributes("-topmost", True)
            w.configure(bg="#5a4c2c")
            inner = tk.Frame(w, bg="#1b1d23", padx=10, pady=5)
            inner.pack(padx=1, pady=1)
            w._t = tk.Label(inner, bg="#1b1d23", fg=TEXT, font=F(9, True))
            w._t.pack(anchor="w")
            w._p = tk.Label(inner, bg="#1b1d23", fg=YUK, font=F(11, True))
            w._p.pack(anchor="w")
            w._s = tk.Label(inner, bg="#1b1d23", fg=GOLD, font=F(8))
            w._s.pack(anchor="w")
        w._name = name
        it = self.db.items.get(name, {})
        sang = self.db.sang_price(name)
        when = (self.settings.get("yuk_time") or {}).get(name)
        key = (self.settings.get("hotkeys") or {}).get("bag_geota") or "F1"
        w._t.config(text=name)
        if it.get("kind") == "육의전" and it.get("price"):
            old = True
            try:                                         # 하루 넘은 가격은 흐리게
                import datetime as _dt
                tt = _dt.datetime.strptime(f"{_dt.date.today().year}/{when}", "%Y/%m/%d %H:%M") if when else None
                old = not tt or (_dt.datetime.now() - tt).total_seconds() > 86400
            except Exception:
                pass
            w._p.config(text=f"육의전 {it['price']:,}원" + (f"  ({when})" if when else "  (기본 시세표)"),
                        fg=(SUB if old else YUK))
            w._s.config(text=(f"상재 {fmt_money_short(sang)} · " if sang else "") + f"{key} = 거타에서 새 가격 보기")
        else:
            w._p.config(text="육의전 가격 없음", fg=SUB)
            w._s.config(text=(f"상재 {fmt_money_short(sang)} · " if sang else "") + f"{key} = 거타에서 보기")
        w.update_idletasks()
        x, y = pos[0] + 22, pos[1] - w.winfo_reqheight() - 8     # 커서 오른쪽 위 (설명창을 가리지 않게)
        x, y = self._clamp_pos(x, y, w.winfo_reqwidth(), w.winfo_reqheight(), pos[0], pos[1])
        w.geometry(f"+{x}+{y}")
        w.deiconify()
        w.lift()

    def _bag_hide(self):
        w = getattr(self, "_bag_win", None)
        if w and w.winfo_exists():
            w.withdraw()

    def maybe_sync_geota(self, force=False):
        last = float(self.settings.get("geota_sync", 0) or 0)
        if not force and time.time() - last < 7 * 86400:
            return
        if getattr(self, "_geota_running", False):
            return
        self._geota_running = True
        threading.Thread(target=self._geota_worker, daemon=True).start()

    def _geota_worker(self):
        """백그라운드: 거타 던전 도감 176곳 → 드랍 아이템 전체 + 상점 판매가 → 시세표에 합침"""
        try:
            from market import geota_drop_items
            items = geota_drop_items(progress=lambda k, n, c: setattr(self, "_geota_prog", (k, n, c)))
        except Exception as ex:
            print("geota sync error:", ex)
            items = {}
        self.root.after(0, lambda: self._geota_merge(items))

    def _geota_merge(self, items):
        self._geota_running = False
        if len(items) < 200:                        # 거의 못 받았으면 다음에 다시
            return
        key = lambda n: n.replace(" ", "")
        have = {key(n): n for n in self.db.items}
        added = fixed = 0
        for name, base in items.items():
            sang = int(base * 1.3) if base else 0
            cur_name = have.get(key(name))
            if cur_name is None:
                self.db.items[name] = {"price": sang, "kind": "상재x1.3", "sang": sang, "user": False}
                have[key(name)] = name
                added += 1
                continue
            v = self.db.items[cur_name]
            if sang and not v.get("sang"):
                v["sang"] = sang
                fixed += 1
            if not v.get("user") and (v.get("kind") == "거래불가" or (not v.get("price") and sang)):
                v["price"], v["kind"] = sang, "상재x1.3"
                fixed += 1
        self.db.save()
        self.settings["geota_sync"] = time.time()
        self.save_settings()
        self._chip_sig = None
        self.notice(f"거타 도감에서 아이템 목록 갱신 · 새 아이템 {added}개 · 상재가 보충 {fixed}개 (총 {len(self.db.items):,}개)",
                    ms=10000)

    def fix_item_table(self):
        """① 시세표에 없는(인식 오류로 생긴) 단가 0 아이템을 시세표·전리품에서 삭제
        ② 거래불가 아이템은 원래 아이템의 상재가로 (모든 아이템은 상재가가 있음)"""
        seed_names = set()
        try:
            sp = os.path.join(getattr(sys, "_MEIPASS", BASE), "prices_seed.csv")
            seed_names = set(PriceDB(sp).items) if os.path.exists(sp) else set()
        except Exception:
            pass
        bad = [n for n, v in self.db.items.items()
               if v.get("kind") in ("직접입력", "") and not v.get("price") and not v.get("user") and n not in seed_names]
        changed = False
        try:                                        # 예전 버전이 시세표를 합치며 빠뜨린 상재가 채우기
            seed = PriceDB(sp) if os.path.exists(sp) else None
        except Exception:
            seed = None
        if seed:
            for n, sv in seed.items.items():
                v = self.db.items.get(n)
                if v is not None and sv.get("sang") and not v.get("sang"):
                    v["sang"] = sv["sang"]
                    changed = True
        for n in bad:
            self.db.items.pop(n, None)
            for ss in self.sessions:
                ss.loot.pop(n, None)
            changed = True
        for n, v in list(self.db.items.items()):
            if "거래불가" in n and not v.get("price") and not v.get("user"):
                base = re.sub(r"\(?거래불가\)?", "", n).strip()
                cand = [base] + [k for k in self.db.items if k.replace(" ", "") == base.replace(" ", "")]
                b = next((c for c in cand if c in self.db.items and c != n), None)
                if b:
                    v["price"] = self.db.sang_price(b) or self.db.items[b].get("price", 0)
                    v["kind"] = "상재x1.3"
                    changed = True
        if changed:
            self.db.save()
            self._chip_sig = None
            self.autosave(reschedule=False)

    def cleanup_data(self):
        """오래 쓰면 쌓이는 파일 정리 (하루 한 번): 인식 기록 글 7일, 캡처 그림 600장, 기록 묶음 zip 7일,
        남은 업데이트 파일. 사냥 기록·달력·시세표는 작아서 그대로 둠"""
        now = time.time()
        try:
            if os.path.isdir(P_OCRLOG):
                for f in os.listdir(P_OCRLOG):
                    fp = os.path.join(P_OCRLOG, f)
                    if f.startswith("ocr_") and f.endswith(".txt") and now - os.path.getmtime(fp) > 7 * 86400:
                        os.remove(fp)
                d = os.path.join(P_OCRLOG, "img")
                if os.path.isdir(d):
                    files = sorted(f for f in os.listdir(d) if f.endswith(".png"))
                    for f in files[:-600]:
                        os.remove(os.path.join(d, f))
            for f in os.listdir(DATA):
                fp = os.path.join(DATA, f)
                if f.startswith("인식기록_") and f.endswith(".zip") and now - os.path.getmtime(fp) > 7 * 86400:
                    os.remove(fp)
                elif f.endswith(".update.exe") and not self.pending_update and now - os.path.getmtime(fp) > 86400:
                    os.remove(fp)
        except OSError:
            pass
        self.root.after(24 * 3600 * 1000, self.cleanup_data)

    def yuk_live_worker(self):
        """육의전 아이템 가격을 거타 청룡 최저가로 계속 갱신.
        지금 획득한 육의전 아이템은 2분마다, 시세표의 나머지 육의전 아이템은 1시간마다 (요청 간격 1.5초).
        거타가 막으면(너무 잦은 요청) 20분 쉬었다가 다시"""
        from market import Blocked, yuk_price
        last_full = 0.0
        time.sleep(8)
        while True:
            try:
                now = time.time()
                looted = {n for ss in self.sessions for n in ss.loot if self.db.kind(n) == "육의전"}
                names = list(looted)
                if now - last_full > 3600:
                    names += [n for n, v in list(self.db.items.items()) if v.get("kind") == "육의전" and n not in looted]
                    last_full = now
                changed = False
                for n in names:
                    try:
                        price, err = yuk_price(n)
                    except Blocked as ex:
                        self._yuk_note(f"거타가 요청을 막음 (HTTP {ex}) → 3시간 뒤 다시", n, bad=True)
                        time.sleep(3 * 3600)                     # 막힌 상태에서 자꾸 요청하지 않음
                        break
                    except Exception as ex:
                        price, err = None, f"접속 오류 {ex}"
                    if err and not price:
                        self._yuk_note(f"조회 실패: {err}", n, bad=True)
                    elif price:
                        self._yuk_note(f"{price:,}원", n)
                    else:
                        self._yuk_note("매물 없음", n)
                    if price:
                        self.yuk_live[n] = (price, time.strftime("%H:%M"))
                        v = self.db.items.get(n)
                        if v and v.get("kind") == "육의전" and v.get("price") != price:
                            v["price"] = price
                            changed = True
                    time.sleep(1.5)
                if changed:
                    self.db.save()
                    self.root.after(0, self._prices_changed)
            except Exception as ex:
                print("yuk live error:", ex)
            time.sleep(120)

    def _yuk_note(self, msg, name="", bad=False):
        """육의전 실시간 조회 결과 기록 (전리품 수정 창에 표시 + 내 문서\\GersangHunt\\yuk_log.txt, 최근 300줄)"""
        t = time.strftime("%H:%M")
        if bad:
            self.yuk_fail = (msg, t)
        else:
            self.yuk_fail = None
            self.yuk_ok = t
        try:
            p = os.path.join(DATA, "yuk_log.txt")
            lines = open(p, encoding="utf-8").read().splitlines()[-299:] if os.path.exists(p) else []
            lines.append(f"{time.strftime('%m-%d %H:%M:%S')}  {name}  {msg}")
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except Exception:
            pass

    def _prices_changed(self):
        self._chip_sig = None
        if self.loot_win and self.loot_win.winfo_exists():
            self.refresh_loot_list()

    # ------------------------------------------------------------ 전리품 인식 상태 (하단, 전리품인식 불 옆)
    def _paint_ocr_state(self, ocr_ok, lc):
        """지금 인식이 제대로 되고 있는지 한눈에: 읽는 중 / 대기 / 가려짐 / 창 없음 / 오류 + 마지막 획득"""
        now = time.monotonic()
        last = f"마지막 {self.last_loot[0]} {self.last_loot[1]}" if self.last_loot else "아직 획득 없음"
        if not lc.get("enabled"):
            txt, col = "", DIM
        elif not ocr_ok:
            txt, col = "영역을 지정해 주세요 (눌러서 설정)", RED
        elif getattr(self, "ocr_engine_bad", False):
            txt, col = "글자 인식 기능을 쓸 수 없어요 (눌러서 확인)", RED
        else:
            states = []
            for i in range(len(self.sessions)):
                st = self.ocr_state.get(i)
                if st and now - st[1] < 6:
                    states.append(st[0])
            if "error" in states:
                txt, col = "인식 오류 — 눌러서 확인", RED
            elif "blocked" in states:
                txt, col = f"거상 창이 가려져 못 읽는 클라 있음 · {last}", NOPRICE
            elif "ok" in states:
                txt, col = f"읽는 중 · {last}", GREEN
            elif "nowin" in states and len(set(states)) == 1:
                txt, col = "거상 창을 찾는 중 (최소화·꺼짐)", NOPRICE
            else:
                txt, col = f"대기 중 (전투가 시작되면 읽음) · {last}", SUB
        if len(txt) > 34:
            txt = txt[:33] + "…"
        if self.lb_ocr_state.cget("text") != txt or self.lb_ocr_state.cget("fg") != col:
            self.lb_ocr_state.config(text=txt, fg=col)

    # ------------------------------------------------------------ 500만 이상 획득 알림
    def show_big_drop(self, name, val, i):
        try:
            host = self._outer
            n = len([w for w in host.place_slaves() if getattr(w, "_bigdrop", False)])
            who = f"[{self.sessions[i].name}] " if len(self.sessions) > 1 else ""
            lb = tk.Label(host, text=f"★ {who}{name}  +{fmt_money_short(val)}", bg="#4a3a1a", fg=GOLD,
                          font=F(11, True), padx=14, pady=4, highlightthickness=1, highlightbackground=GOLD)
            lb._bigdrop = True
            lb.place(relx=0.5, rely=0.42, y=n * 34, anchor="center")
            lb.lift()
            blink = {"k": 0}

            def flash():
                if not lb.winfo_exists():
                    return
                blink["k"] += 1
                lb.config(bg="#6a5424" if blink["k"] % 2 else "#4a3a1a")
                if blink["k"] < 8:
                    lb.after(350, flash)
            flash()
            lb.after(7000, lb.destroy)
        except Exception as ex:
            print("big drop:", ex)

    # ------------------------------------------------------------ 사냥터 (대표 몬스터 이름, 달력에만 표시)
    def _paint_place_btn(self):
        pl = self.settings.get("hunt_place") or ""
        self.bt_place.config(text=f"사냥터 {pl}" if pl else "사냥터 입력", fg=(TEXT if pl else SUB))
        self.bt_place._fg = TEXT if pl else SUB

    def open_place_menu(self, widget):
        m = tk.Menu(self.root, tearoff=0)
        cur = self.settings.get("hunt_place") or ""
        m.add_command(label="대표 몬스터 이름 입력…", command=self.ask_place)
        recent = [p for p in self.settings.get("recent_places", []) if p]
        if recent:
            m.add_separator()
            for p in recent[:8]:
                m.add_command(label=("● " if p == cur else "   ") + p, command=lambda p=p: self.set_place(p))
        if cur:
            m.add_separator()
            m.add_command(label="사냥터 비우기", command=lambda: self.set_place(""))
        self._popup_under(widget, m)

    def ask_place(self):
        w = tk.Toplevel(self.root)
        w.title("사냥터")
        w.configure(bg=BG, padx=12, pady=10)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        x, y = self.root.winfo_pointerxy()
        w.geometry(f"+{x - 80}+{y + 10}")
        tk.Label(w, text="대표 몬스터 이름 (달력에 표시돼요)", bg=BG, fg=TEXT, font=F(10, True)).pack(anchor="w")
        v = tk.StringVar(value=self.settings.get("hunt_place") or "")
        en = tk.Entry(w, textvariable=v, width=22, font=F(11), bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat")
        en.pack(pady=6, fill="x")
        en.focus_set()
        en.select_range(0, "end")

        def ok(_=None):
            self.set_place(v.get().strip()[:20])
            w.destroy()
        bb = tk.Frame(w, bg=BG)
        bb.pack(fill="x")
        self._btn(bb, "저장 (Enter)", ok)
        self._btn(bb, "취소", w.destroy, side="right", fg=SUB)
        en.bind("<Return>", ok)

    def set_place(self, place):
        self.settings["hunt_place"] = place
        if place:
            rec = [p for p in self.settings.get("recent_places", []) if p != place]
            self.settings["recent_places"] = ([place] + rec)[:8]
        self.save_settings()
        self._paint_place_btn()

    # ------------------------------------------------------------ 사냥 리포트 저장 (프로그램 화면 캡처)
    def save_report(self):
        try:
            from PIL import Image
        except Exception:
            self.notice("Pillow가 없어 리포트를 저장할 수 없어요", ms=5000)
            return
        r = self.root
        r.lift()
        r.update()
        x, y, w, h = r.winfo_rootx(), r.winfo_rooty(), r.winfo_width(), r.winfo_height()

        def shot():
            try:
                from detect import grab_window
                hwnd = int(r.wm_frame(), 16) if r.wm_frame() else None
                buf = grab_window(hwnd, x, y, w, h) if hwnd else grab(x, y, w, h)
                if not buf:
                    buf = grab(x, y, w, h)
                if not buf:
                    raise RuntimeError("화면을 받지 못함")
                img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
                d = os.path.join(DATA, "리포트")
                os.makedirs(d, exist_ok=True)
                pl = self.settings.get("hunt_place") or ""
                safe = re.sub(r'[\\/:*?"<>|]', "", pl)[:20]
                path = os.path.join(d, time.strftime("사냥리포트_%Y%m%d_%H%M%S") + (f"_{safe}" if safe else "") + ".png")
                img.save(path)
                self._last_report = path
                self.notice(f"리포트 저장됨 · {os.path.basename(path)} (리포트 폴더 열기: ⚙ 설정)", ms=8000)
            except Exception as ex:
                self.notice(f"리포트 저장 실패: {ex}", ms=6000)
        r.after(150, shot)                               # 버튼 눌림 표시가 사라진 뒤 캡처

    def _diag_ok(self, i, h):
        """창은 찾았을 때: 10분에 한 번 화면을 제대로 받아오는지(검은 화면 등) 인식 기록에 남김"""
        try:
            now = time.monotonic()
            d = self.__dict__.setdefault("_diag_ok_at", {})
            if now - d.get(i, -1e9) < 600:
                return
            d[i] = now
            from detect import client_rect, grab_window, region_visible, window_pid, window_exe
            cl = client_rect(h)
            if not cl:
                self.ocr_debug(i, f"  [창 진단] 창{h} 최소화 상태")
                return
            x, y, w, hh = cl
            bw, bh = min(400, w), min(200, hh)
            bx, by = x + (w - bw) // 2, y + (hh - bh) // 2
            raw = grab_window(h, bx, by, bw, bh)
            if raw:
                smp = raw[1::16]                              # 픽셀 4개마다 G 값
                mean = sum(smp) / max(1, len(smp))            # 대충 밝기 (0이면 검은 화면)
                mx = max(smp) if smp else 0
                shot = f"밝기 평균{mean:.0f} 최대{mx}"
            else:
                shot = "화면 받기 실패"
            self.ocr_debug(i, f"  [창 진단] 연결 OK 창{h} pid{window_pid(h)} exe='{window_exe(h)}' 영역={cl} "
                              f"보임={region_visible(h, x, y, w, hh)} {shot}")
        except Exception as ex:
            self.ocr_debug(i, f"  [창 진단] 오류 {ex}")

    def _diag_missing(self, i):
        """클라 창을 1분 넘게 못 찾으면 인식 기록에 원인 진단을 남김 (10분에 한 번)"""
        try:
            from detect import game_window_report
            ms = self.__dict__.setdefault("_miss_since", {})
            now = time.monotonic()
            t0 = ms.setdefault(i, now)
            last = self.__dict__.setdefault("_diag_at", {}).get(i, 0)
            if now - t0 < 60 or now - last < 600:
                return
            self._diag_at[i] = now
            info = self.wins.info(i) or {}
            self.ocr_debug(i, f"  [창 진단] 클라 {i + 1} 거상 창을 못 찾는 중 · 연결 정보 hwnd={info.get('hwnd')} "
                              f"pid={info.get('pid')} exe={info.get('exe')} 제목={info.get('title')}")
            for row in game_window_report(info.get("exe") or self.wins.default_exe or "gersang.exe"):
                self.ocr_debug(i, "  [창 진단] " + row)
        except Exception as ex:
            print("diag:", ex)

    def check_game_exit(self):
        """거상 창이 닫히면(접속 종료) 그 클라의 수익을 오늘 달력에 기입 + 사냥 기록에 저장하고 초기화
        (거상을 다시 켜면 0부터 새로 측정)"""
        for i, sess in enumerate(self.sessions):
            h = self.wins.resolve(i)
            if h:
                self._alive_h[i] = h
                self._miss_since = {k: v for k, v in getattr(self, "_miss_since", {}).items() if k != i}
                self._diag_ok(i, h)
                continue
            self._diag_missing(i)
            old = self._alive_h.get(i)
            if old and not window_alive(old):
                del self._alive_h[i]
                if sess.running:
                    sess.pause()
                got = self.ledger.credit(sess, self.db, place=self.settings.get('hunt_place'))
                saved = False
                if sess.elapsed() > 0 or sess.loot:     # 거상 종료 = 이번 사냥 끝 → 사냥 기록에 저장하고 새로 시작
                    try:
                        self._append_log_safe(sess)
                        saved = True
                    except Exception:
                        saved = False
                    if saved:
                        sess.reset()                     # 다시 켜면 0부터 새로 측정
                        self._chip_sig = None
                self.autosave(reschedule=False)
                msg = f"[{sess.name}] 거상 종료 — "
                msg += f"오늘 수익에 {fmt_money_short(got)} 기입" if got else "기입할 수익 없음"
                msg += " · 사냥 기록 저장 후 초기화 (다시 켜면 새로 측정)" if saved else ""
                self.notice(msg, ms=10000)
                if getattr(self, "cal_win", None) and self.cal_win.winfo_exists():
                    self._cal_draw()

    def open_calendar(self):
        """달력: 날짜마다 그날 번 수익 (거상 종료·저장·프로그램 종료 때 자동 기입, 날짜 눌러서 직접 수정)"""
        import calendar as _cal
        import datetime as _dt
        if getattr(self, "cal_win", None) and self.cal_win.winfo_exists():
            self.cal_win.lift()
            return
        w = tk.Toplevel(self.root)
        w.title("수익 달력")
        w.configure(bg=BG, padx=12, pady=10)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        self.cal_win = w
        today = _dt.date.today()
        self._cal_ym = [today.year, today.month]
        CW, CH = 96, 58

        top = tk.Frame(w, bg=BG)
        top.pack(fill="x")

        def nav(d):
            y, m = self._cal_ym
            m += d
            if m < 1:
                y, m = y - 1, 12
            if m > 12:
                y, m = y + 1, 1
            self._cal_ym = [y, m]
            self._cal_draw()

        def navbtn(t, d):
            b = tk.Label(top, text=t, bg=CHIP, fg=TEXT, font=F(11, True), padx=10, cursor="hand2")
            b.bind("<Button-1>", lambda e: nav(d))
            return b
        navbtn("◀", -1).pack(side="left")
        lb_title = tk.Label(top, text="", bg=BG, fg=TEXT, font=F(14, True), width=12)
        lb_title.pack(side="left", padx=6)
        navbtn("▶", 1).pack(side="left")
        bt_today = tk.Label(top, text="오늘", bg=CHIP, fg=SUB, font=F(9), padx=8, pady=2, cursor="hand2")
        bt_today.pack(side="left", padx=8)
        bt_today.bind("<Button-1>", lambda e: (self._cal_ym.__setitem__(slice(None), [today.year, today.month]),
                                               self._cal_draw()))
        lb_sum = tk.Label(top, text="", bg=BG, fg=GOLD, font=F(11, True))
        lb_sum.pack(side="right")

        grid = tk.Frame(w, bg=BG)
        grid.pack(pady=(8, 4))
        for k, name in enumerate("일월화수목금토"):
            tk.Label(grid, text=name, bg=BG, fg=(RED if k == 0 else "#7fb3ff" if k == 6 else SUB),
                     font=F(9, True)).grid(row=0, column=k, pady=(0, 3))
        cells = []
        for r in range(6):
            for k in range(7):
                cv = tk.Canvas(grid, width=CW, height=CH, bg=PANEL, highlightthickness=1,
                               highlightbackground=BORDER, cursor="hand2")
                cv.grid(row=r + 1, column=k, padx=1, pady=1)
                cells.append(cv)
        lb_info = tk.Label(w, text="날짜에 마우스를 올리면 자세히, 누르면 직접 수정", bg=BG, fg=DIM, font=F(9), anchor="w")
        lb_info.pack(fill="x")
        tk.Label(w, text="거상을 종료하거나 프로그램을 끌 때(트레이·설정 → 종료) 그날 수익이 자동으로 기입돼요",
                 bg=BG, fg=DIM, font=F(8), anchor="w").pack(fill="x")

        def info(day):
            d = self.ledger.days.get(day)
            total, parts = self.day_sum(day)
            if not d and not parts:
                return f"{day}  ·  기록 없음"
            if parts:                                     # 같은 계정의 다른 PC 몫까지 합계
                mine = int((d or {}).get("total", 0))
                t = f"{day}  ·  합계 {total:,}원  (이 PC {fmt_money_short(mine)}" + "".join(
                    f" + {dev} {fmt_money_short(v)}" for dev, v in parts) + ")"
                d = d or {}
            else:
                t = f"{day}  ·  수익 {int(d.get('total', 0)):,}원"
            if d.get("sang") or d.get("yuk"):
                t += f"  (상재 {fmt_money_short(d.get('sang', 0))} · 육의전 {fmt_money_short(d.get('yuk', 0))})"
            if d.get("secs"):
                t += f"  ·  사냥 {fmt_hms(d['secs'])}"
            if d.get("battles"):
                t += f"  ·  전투 {d['battles']}회"
            if d.get("places"):
                t += "  ·  사냥터 " + ", ".join(d["places"])
            if d.get("manual"):
                t += "  ·  직접 수정함"
            return t

        def edit(day):
            d = self.ledger.days.get(day) or {}
            e = tk.Toplevel(w)
            e.title("수익 수정")
            e.configure(bg=BG, padx=12, pady=10)
            e.attributes("-topmost", True)
            e.resizable(False, False)
            px, py = w.winfo_pointerxy()
            e.geometry(f"+{px - 60}+{py - 20}")
            tk.Label(e, text=f"{day} 수익(원)", bg=BG, fg=TEXT, font=F(10, True)).pack(anchor="w")
            v = tk.StringVar(value=f"{int(d.get('total', 0)):,}" if d else "")
            en = tk.Entry(e, textvariable=v, width=16, font=F(12), bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat")
            en.pack(pady=6)
            tk.Label(e, text="사냥터 (대표 몬스터, 여러 개면 쉼표로)", bg=BG, fg=SUB, font=F(9)).pack(anchor="w")
            vp = tk.StringVar(value=", ".join(d.get("places") or []))
            tk.Entry(e, textvariable=vp, width=22, font=F(10), bg=PANEL, fg=TEXT, insertbackground=TEXT,
                     relief="flat").pack(pady=(2, 6), fill="x")
            en.focus_set()
            bb = tk.Frame(e, bg=BG)
            bb.pack(fill="x")

            def ok(_=None):
                try:
                    val = int(float(v.get().replace(",", "").strip() or 0))
                except ValueError:
                    return
                self.ledger.set_manual(day, val)
                self.ledger.set_places(day, [x.strip() for x in vp.get().split(",")])
                e.destroy()
                self._cal_draw()

            def clear():
                self.ledger.set_manual(day, None)
                e.destroy()
                self._cal_draw()
            self._btn(bb, "저장", ok)
            self._btn(bb, "기록 삭제", clear, fg=RED)
            self._btn(bb, "취소", e.destroy, side="right", fg=SUB)
            en.bind("<Return>", ok)

        def draw():
            if not w.winfo_exists():
                return
            y, m = self._cal_ym
            lb_title.config(text=f"{y}년 {m}월")
            weeks = _cal.Calendar(firstweekday=6).monthdatescalendar(y, m)
            month_total = days_n = 0
            for idx, cv in enumerate(cells):
                cv.delete("all")
                r, k = divmod(idx, 7)
                if r >= len(weeks):
                    cv.grid_remove()
                    continue
                cv.grid()
                dt = weeks[r][k]
                day = dt.isoformat()
                inside = dt.month == m
                d0 = self.ledger.days.get(day)
                total, parts = self.day_sum(day)
                d = d0 or ({"total": total} if parts else None)   # 이 PC 기록이 없어도 다른 PC 몫이 있으면 표시
                if inside and d:
                    month_total += total
                    days_n += 1
                is_today = dt == today
                cv.config(bg=(PANEL if inside else BG), highlightbackground=(GOLD if is_today else BORDER),
                          highlightthickness=(2 if is_today else 1))
                num_col = RED if k == 0 else "#7fb3ff" if k == 6 else TEXT
                cv.create_text(6, 4, text=str(dt.day), anchor="nw", fill=(num_col if inside else DIM), font=F(9, True))
                pend = self.ledger.days.get("_pending") if is_today else None
                if pend and pend.get("total") and inside:            # 저장했지만 아직 기입 전인 몫
                    cv.create_text(CW - 5, CH - 4, text=f"+{fmt_money_short(pend['total'])} 대기", anchor="se",
                                   fill=GREEN, font=F(7))
                if d and inside:
                    pls = d.get("places") or []
                    cv.create_text(CW / 2, CH / 2 + (2 if pls else 7), text=fmt_money_short(total), fill=GOLD,
                                   font=F(11, True))
                    if parts:                             # 다른 PC 몫이 합쳐진 날
                        cv.create_text(5, CH - 4, text=f"PC {len(parts) + (1 if d0 else 0)}대", anchor="sw",
                                       fill=YUK, font=F(7))
                    if pls:                               # 사냥터(대표 몬스터)
                        ptxt = pls[0] if len(pls) == 1 else f"{pls[0]} 외 {len(pls) - 1}"
                        if len(ptxt) > 9:
                            ptxt = ptxt[:8] + "…"
                        cv.create_text(CW / 2, CH - 9, text=ptxt, fill=SUB, font=F(7))
                    if d.get("secs"):
                        cv.create_text(CW - 5, 5, text=fmt_hms(d["secs"])[:-3], anchor="ne", fill=DIM, font=F(7))
                cv.bind("<Enter>", lambda e, day=day: lb_info.config(text=info(day), fg=SUB))
                cv.bind("<Button-1>", lambda e, day=day, inside=inside: edit(day) if inside else None)
            avg = month_total // days_n if days_n else 0
            lb_sum.config(text=f"이번 달 {fmt_money_short(month_total)}" + (f"  ·  {days_n}일  ·  하루 평균 {fmt_money_short(avg)}"
                                                                         if days_n else ""))
        self._cal_draw = draw
        draw()
        w.update_idletasks()
        x, y = self._clamp_pos(self.root.winfo_x(), self.root.winfo_y() + self.root.winfo_height() + 4,
                               w.winfo_reqwidth(), w.winfo_reqheight() + 30)
        w.geometry(f"+{x}+{y}")

    def check_idle(self, sess):
        """전투가 아닌 상태로 idle_minutes(기본 1분)가 지나면 사냥 일시정지.
        멈춘 시각은 마지막 전투가 끝난 시각(전투가 없었으면 사냥 시작 시각)으로 되돌려서 기다린 시간은 빠짐"""
        try:
            idle = float(self.settings["detect"].get("idle_minutes") or 0)
        except (TypeError, ValueError):
            idle = 1.0
        if idle > 0 and sess.running and not sess.battle_active and sess.idle_seconds() > idle * 60:
            sess.pause(at=sess.last_battle_end)
            self.notice(f"[{sess.name}] 전투 없이 {idle:g}분 지나 사냥 일시정지")

    def select_region(self, done, msg="전투 중에만 바뀌는 부분을 드래그하세요  (Esc 취소)"):
        """화면 전체를 어둡게 덮고 드래그로 영역 선택 → done((x,y,w,h)) / 취소 시 done(None)"""
        vx, vy, vw, vh = virtual_screen()
        self.root.withdraw()
        if self.det_win and self.det_win.winfo_exists():
            self.det_win.withdraw()
        ov = tk.Toplevel(self.root)
        ov.overrideredirect(True)
        ov.geometry(f"{vw}x{vh}+{vx}+{vy}")
        ov.attributes("-topmost", True)
        try:
            ov.attributes("-alpha", 0.35)
        except tk.TclError:
            pass
        cv = tk.Canvas(ov, bg="black", highlightthickness=0, cursor="crosshair")
        cv.pack(fill="both", expand=True)
        cv.create_text(vw // 2, 60, fill="white", font=F(16, True),
                       text=msg)
        st = {}

        def finish(rect):
            ov.destroy()
            self._drag_hwnd = 0
            if rect:   # 측정기 창이 다시 나타나기 전에, 드래그한 곳 아래의 게임 창을 먼저 확인
                try:
                    self.root.update()
                    self._drag_hwnd = root_window_at(rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
                except Exception:
                    pass
            self.root.deiconify()
            self.root.after(50, self.show_in_taskbar)
            if self.det_win and self.det_win.winfo_exists():
                self.det_win.deiconify()
            done(rect)

        def down(e):
            st["x0"], st["y0"] = e.x, e.y
            st["r"] = cv.create_rectangle(e.x, e.y, e.x, e.y, outline="#ff4d4d", width=2)

        def move(e):
            if "r" in st:
                cv.coords(st["r"], st["x0"], st["y0"], e.x, e.y)

        def up(e):
            if "x0" not in st:
                return
            x0, x1 = sorted((st["x0"], e.x))
            y0, y1 = sorted((st["y0"], e.y))
            if x1 - x0 < 8 or y1 - y0 < 8:
                return finish(None)
            finish((vx + x0, vy + y0, x1 - x0, y1 - y0))

        cv.bind("<ButtonPress-1>", down)
        cv.bind("<B1-Motion>", move)
        cv.bind("<ButtonRelease-1>", up)
        ov.bind("<Escape>", lambda e: finish(None))
        ov.after(50, ov.focus_force)

    def open_detect_settings(self):
        if self.det_win and self.det_win.winfo_exists():
            self.det_win.lift()
            return
        w = tk.Toplevel(self.root)
        w.title("자동 전투 감지 설정")
        w.configure(bg=BG, padx=10, pady=8)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        w.geometry(f"+{self.root.winfo_x()}+{self.root.winfo_y() + self.root.winfo_height() + 4}")
        self.det_win = w
        dc = self.settings["detect"]

        self.lb_det_title = tk.Label(w, bg=BG, fg=TEXT, font=F(10, True))
        self.lb_det_title.grid(row=0, column=0, columnspan=3, sticky="w")
        tk.Label(w, text="게임 화면에서 '전투 중'과 '필드'일 때 확실히 달라 보이는 부분을 고르세요.\n"
                         "(전투 때만 나타나는 버튼·창 등. 이 측정기 창이 그 위를 가리지 않게 두세요)",
                 bg=BG, fg=SUB, font=F(8), justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 8))

        def step(r, num, text, btn, cmd):
            tk.Label(w, text=num, bg=BADGE, fg=TEXT, font=F(9, True), width=2).grid(row=r, column=0, sticky="w", pady=3)
            tk.Label(w, text=text, bg=BG, fg=TEXT, font=F(9)).grid(row=r, column=1, sticky="w", padx=6)
            b = self._btn(w, btn, cmd, pack=False)
            b.grid(row=r, column=2, sticky="e")
            v = tk.Label(w, text="", bg=BG, fg=DIM, font=F(8))
            v.grid(row=r + 1, column=1, columnspan=2, sticky="w", padx=6)
            return v

        def set_rect():
            def done(rect):
                rel = self.region_from_drag(rect, w) if rect else None
                if rel:
                    cfg = self.det_cfg(self.cur)
                    cfg.clear()                      # 영역이 바뀌면 저장 화면도 다시
                    cfg["rel"] = rel
                    self.detectors.pop(self.cur, None)
                    self.save_settings()
                self.refresh_detect_status(full=True)
            self.select_region(done, "거상 창 안에서 전투 중에만 바뀌는 부분을 드래그하세요  (Esc 취소)")

        def save_ref(kind):
            cfg, src = self.det_effective(self.cur)
            if not cfg.get("rel"):
                messagebox.showinfo(APP_NAME, "먼저 ① 영역을 지정하세요.", parent=w)
                return
            rect = self.wins.abs_rect(self.cur, cfg["rel"])
            th = capture_thumb(rect) if rect else None
            if not th:
                messagebox.showerror(APP_NAME, "거상 창을 찾지 못했거나 캡처에 실패했어요.\n게임 창이 켜져 있는지 확인해 주세요.",
                                     parent=w)
                return
            if src == "default":                  # 기본 영역을 쓰다가 기준 화면을 새로 저장 → 내 설정으로 복사
                u = self.det_cfg(self.cur)
                u.clear()
                u.update({k: list(v) for k, v in cfg.items() if k in ("rel", "battle", "field") and v})
                cfg = u
            cfg[kind] = th
            self.detectors.pop(self.cur, None)
            self.save_settings()
            self.refresh_detect_status(full=True)

        self.lb_det_rect = step(2, "1", "감지할 화면 영역", "영역 지정", set_rect)
        self.lb_det_b = step(4, "2", "전투 중일 때 누르기", "전투 화면 저장", lambda: save_ref("battle"))
        self.lb_det_f = step(6, "3", "필드(전투 아닐 때) 누르기", "필드 화면 저장", lambda: save_ref("field"))

        box = tk.Frame(w, bg=PANEL, padx=8, pady=6)
        box.grid(row=8, column=0, columnspan=3, sticky="we", pady=(8, 4))
        tk.Label(box, text="현재 판정", bg=PANEL, fg=SUB, font=F(8)).pack(anchor="w")
        self.lb_det_live = tk.Label(box, text="-", bg=PANEL, fg=TEXT, font=F(11, True))
        self.lb_det_live.pack(anchor="w")
        self.lb_det_nums = tk.Label(box, text="", bg=PANEL, fg=DIM, font=F(8))
        self.lb_det_nums.pack(anchor="w")

        opt = tk.Frame(w, bg=BG)
        opt.grid(row=9, column=0, columnspan=3, sticky="w", pady=(4, 0))
        tk.Label(opt, text="전투 없이", bg=BG, fg=TEXT, font=F(9)).pack(side="left")
        v_idle = tk.StringVar(value=str(dc["idle_minutes"]))
        tk.Spinbox(opt, from_=0, to=60, width=4, textvariable=v_idle, font=F(9)).pack(side="left", padx=4)
        tk.Label(opt, text="분 지나면 사냥 자동 일시정지 (0 = 끔)", bg=BG, fg=TEXT, font=F(9)).pack(side="left")
        opt2 = tk.Frame(w, bg=BG)
        opt2.grid(row=10, column=0, columnspan=3, sticky="w", pady=(4, 0))
        tk.Label(opt2, text="판정 허용 차이", bg=BG, fg=TEXT, font=F(9)).pack(side="left")
        v_max = tk.StringVar(value=str(dc["max_diff"]))
        tk.Spinbox(opt2, from_=5, to=120, width=4, textvariable=v_max, font=F(9)).pack(side="left", padx=4)
        tk.Label(opt2, text="(판정 불가가 자주 뜨면 올리기)", bg=BG, fg=DIM, font=F(8)).pack(side="left")

        def apply_opts(*_):
            try:
                dc["idle_minutes"] = max(0, int(v_idle.get()))
                dc["max_diff"] = max(1, int(v_max.get()))
                self.save_settings()
            except ValueError:
                pass
        v_idle.trace_add("write", apply_opts)
        v_max.trace_add("write", apply_opts)

        bar = tk.Frame(w, bg=BG)
        bar.grid(row=11, column=0, columnspan=3, sticky="we", pady=(10, 0))

        def clear():
            if messagebox.askyesno(APP_NAME, f"[{self.s.name}] 직접 지정한 감지 영역을 지우고 기본 영역으로 돌아갈까요?",
                                   parent=w):
                self.det_cfg(self.cur).clear()
                self.detectors.pop(self.cur, None)
                self.save_settings()
                self.refresh_detect_status(full=True)

        self._btn(bar, "클라 전환", lambda: (self.next_client(), self.refresh_detect_status(full=True)))
        self._btn(bar, "기본 영역으로 되돌리기", clear)
        self._btn(bar, "닫기", w.destroy, side="right")
        self.refresh_detect_status(full=True)

    def refresh_detect_status(self, full=False):
        w = self.det_win
        if not (w and w.winfo_exists()):
            return
        cfg, src = self.det_effective(self.cur)
        det = self.get_detector(self.cur)
        if full:
            self.lb_det_title.config(text=f"[{self.s.name}] 자동 전투 감지")
            r = cfg.get("rel")
            wd, wc = self.win_desc(self.cur)
            self.lb_det_rect.config(text=(f"✔ [{self.src_text(src)}] 창 안 {r[0]},{r[1]}  {r[2]}x{r[3]}  ·  {wd}"
                                          if r else f"미지정  ·  {wd}"), fg=(wc if r else DIM))
            self.lb_det_b.config(text="✔ 저장됨" if cfg.get("battle") else "미저장", fg=GREEN if cfg.get("battle") else DIM)
            self.lb_det_f.config(text="✔ 저장됨" if cfg.get("field") else "미저장", fg=GREEN if cfg.get("field") else DIM)
        if not det.ready():
            self.lb_det_live.config(text="설정 필요", fg=DIM)
            self.lb_det_nums.config(text="①~③을 순서대로 해주세요 (②③ 둘 다 저장하면 가장 정확해요)")
            return
        if not self.settings["detect"]["enabled"]:
            rect = self.wins.abs_rect(self.cur, cfg["rel"])
            th = capture_thumb(rect) if rect else None
            if th:
                det.classify(th, self.settings["detect"]["max_diff"], self.settings["detect"]["single_th"])
        raw = det.last.get("raw") if self.settings["detect"]["enabled"] else None
        name = {"battle": ("전투 중", RED), "field": ("필드", GREEN), None: ("판정 불가", GOLD)}[raw]
        if not self.settings["detect"]["enabled"]:
            name = ("자동감지 꺼짐", DIM)
        self.lb_det_live.config(text=name[0], fg=name[1])
        b, f = det.last.get("battle"), det.last.get("field")
        fmt = lambda v: "-" if v is None or v >= 999 else f"{v:.1f}"
        self.lb_det_nums.config(text=f"전투 화면과 차이 {fmt(b)}  ·  필드 화면과 차이 {fmt(f)}  (작을수록 비슷)")

    # ------------------------------------------------------------ 전리품 자동 인식 (OCR)
    def loot_worker(self):
        """별도 스레드: 클라별 메시지 영역을 주기적으로 OCR → 새 줄에서 아이템 찾기 → loot_q"""
        eng = WinOcr()
        self.ocr_status = "OCR 사용 가능" if eng.ok else eng.err
        self.ocr_engine_bad = not eng.ok
        if eng.ok and not eng.pil:
            self.ocr_status += " (Pillow 없음: 확대·반전 안 됨)"
        trackers = {}
        img_trackers = {}                      # 그림 방식: 클라별 칸 추적
        fusers = {}                            # 그림 방식: 클라별 글자+그림 합치기
        xdedup = CrossDedup()                  # 여러 클라가 같은 메시지를 보면 한 번만
        idle = set()
        last_lines = {}
        parser = LootParser(self.db)

        def known_item(ln):                   # 시세표에 있는 아이템으로 확실히 맞춰진 줄만 아이템으로 비교
            r = parser.parse(ln)
            return r if r and r[0] in self.db.items and (r[2] or (len(r) > 3 and r[3] == "거래불가")) else None
        while True:
            lc = self.settings["loot_ocr"]
            try:
                interval = max(0.3, float(lc.get("interval", 0.5)))
            except (TypeError, ValueError):
                interval = 1.0
            if lc.get("enabled") and eng.ok:
                parser.keywords = [k.replace(" ", "") for k in lc.get("keywords", []) if k.strip()]
                for i in range(len(self.sessions)):
                    cfg, _ = self.ocr_effective(i)      # 직접 지정 영역, 없으면 기본 영역
                    rel = cfg.get("rel")
                    if not rel:
                        continue
                    key = (i, tuple(rel))
                    if lc.get("battle_only", True) and not self._loot_window_open(i, lc):
                        trackers.pop(key, None)           # 다음 전투가 시작되면 그때 화면을 기준으로 새로 셈
                        img_trackers.pop(i, None)
                        if i in fusers:                    # 기다리던 결과는 마저 셈
                            self._fuse_emit(i, fusers.pop(i).flush(time.monotonic(), force=True), xdedup, lc.get("debug"))
                        if i not in idle:
                            idle.add(i)
                            self.loot_q.put(("idle", i, None))
                            self.ocr_debug(i, "── 인식 멈춤 (전투 중 아님)")
                        continue
                    if i in idle:
                        self.ocr_debug(i, "── 인식 시작 (전투 시작) · 이 순간 화면은 기준으로만 쓰고 세지 않음")
                    idle.discard(i)
                    rect = self.wins.abs_rect(i, rel)    # 거상 창 위치를 따라감
                    if not rect:
                        self.loot_q.put(("nowin", i, None))
                        continue                          # 창이 없거나 최소화
                    try:
                        lines = eng.read(rect, int(lc.get("scale", 3)), bool(cfg.get("invert")),
                                         cfg.get("text_color"), int(cfg.get("tol", 60)),
                                         int(lc.get("bright", 185) or 0), hwnd=self.wins.resolve(i))
                    except Exception as ex:
                        self.loot_q.put(("error", i, str(ex)))
                        continue
                    if lines is None:
                        self.loot_q.put(("blocked", i, None))   # 거상 창이 가려졌는데 그려 받기도 안 됨
                        continue
                    tr = trackers.get(key)
                    if tr is None:
                        tr = trackers[key] = LineTracker(key=known_item)
                    new = tr.feed(lines)
                    self.loot_q.put(("lines", i, lines))
                    dbg = lc.get("debug")
                    if dbg and lines != last_lines.get(i):
                        last_lines[i] = lines
                        self.ocr_debug(i, "읽은 글자: " + (" | ".join(lines) if lines else "(없음)"))
                    if dbg and new:
                        shot = self.ocr_debug_shot(eng, i)
                        self.ocr_debug(i, f"새 줄 {len(new)}개" + (f" · 캡처 {shot}" if shot else ""))
                    img_mode = lc.get("mode", "image") == "image"
                    if img_mode:                         # 그림 방식: 글자 결과와 그림 결과를 합쳐서 셈
                        from fuse import LootFuser, text_conf
                        fz = fusers.get(i)
                        if fz is None:
                            fz = fusers[i] = LootFuser()
                        now = time.monotonic()
                        for ln in new:
                            r, why = parser.explain(ln)
                            if dbg:
                                self.ocr_debug(i, f"  [글자] {ln}  → {why}")
                            if r:
                                self._fuse_emit(i, fz.add_text(now, r[0], text_conf(why), ln), xdedup, dbg)
                            elif "획득" in ln:
                                fz.note_unparsed(now)
                        new = []
                        self._loot_image_step(i, lc, img_trackers, xdedup, dbg, lines, parser, fz)
                        self._fuse_emit(i, fz.flush(time.monotonic()), xdedup, dbg)
                    for ln in new:
                        r, why = parser.explain(ln)
                        if r and not xdedup.allow(i, char_of(ln), r[0], r[1], time.monotonic()):
                            self.loot_q.put(("party_dup", i, None))
                            if dbg:
                                self.ocr_debug(i, f"  [중복] {ln}  → 다른 클라에서 이미 센 같은 메시지 (파티원 메시지·겹친 창)")
                            continue
                        if dbg:
                            self.ocr_debug(i, f"  [{'추가' if r else '무시'}] {ln}  → {why}")
                        if r:
                            self.loot_q.put(("loot", i, r, ln))
            else:
                trackers.clear()   # 다시 켤 때 화면에 남은 메시지를 중복으로 세지 않게
            time.sleep(interval)

    # ------------------------------------------------------------ 전리품 그림 인식 (화면 위쪽 가운데 '획득 아이템 칸')
    IMG_DEFAULT_REL = [300, 0, 424, 120]       # 1024x768 거상 창 기준 (칸이 가운데 정렬로 늘어남)
    IMG_MAX_DIFF = 65                          # 아이템 그림과 차이가 이보다 작아야 인정 (맞는 그림 13~61)
    IMG_MIN_GAP = 7.0                          # 1등과 2등 차이가 이보다 커야 인정 (맞는 그림은 보통 9 이상)

    def img_rel(self, i):
        c = self.settings.setdefault("loot_img", {}).setdefault("clients", {}).get(str(i)) or {}
        return c.get("rel") or self.IMG_DEFAULT_REL

    def _loot_image_step(self, i, lc, img_trackers, xdedup, dbg, lines=(), parser=None, fz=None):
        from icons import SlotTracker, find_slots, occupied
        idb = getattr(self, "icon_db", None)
        if not idb or not idb.templates:
            now = time.monotonic()
            if dbg and now - getattr(self, "_icon_wait_logged", 0) > 30:
                self._icon_wait_logged = now
                pg = idb.progress if idb else (0, 0)
                self.ocr_debug(i, f"  [그림] 아이템 그림 받는 중 ({pg[0]}/{pg[1]}) — 받은 그림부터 바로 인식해요")
            return
        rect = self.wins.abs_rect(i, self.img_rel(i))
        if not rect:
            return
        from PIL import Image
        from detect import grab_window
        buf = grab_window(self.wins.resolve(i), *rect)
        if not buf:
            return
        img = Image.frombuffer("RGBA", (rect[2], rect[3]), buf, "raw", "BGRA", 0, 1).convert("RGB")
        from detect import client_rect
        try:
            cl = client_rect(self.wins.resolve(i))
        except Exception:
            cl = None
        cx = (cl[0] + cl[2] / 2 - rect[0]) if cl else img.width / 2     # 영역 안에서 거상 화면 가운데 (칸 줄 가운데)
        hints = None
        names, notes, info = [], [], []
        for (x, y, sz) in find_slots(img, cx):
            crop = img.crop((x, y, x + sz, y + sz))
            if not occupied(crop):
                names.append(None)
                info.append((None, 999, None, []))
                continue
            name, diff, gap, alts = idb.match_at(img, x, y, sz)
            pick = ""
            if len(alts) > 1:                            # 그림이 똑같은 아이템 → 획득 문구 글자로 고르고, 없으면 이름이 짧은 것
                if hints is None:
                    hints = set()
                    for ln in lines or []:
                        try:
                            r = parser.parse(ln) if parser else None
                        except Exception:
                            r = None
                        if r:
                            hints.add(r[0].replace(" ", ""))
                byhint = [a for a in alts if a.replace(" ", "") in hints]
                name = byhint[0] if byhint else min(alts, key=len)
                pick = f"·같은 그림 {len(alts)}개 중 {'글자로' if byhint else '짧은 이름'} 선택"
            ok = name and diff <= self.IMG_MAX_DIFF and gap >= self.IMG_MIN_GAP
            notes.append(f"{name}(차이 {diff:.1f}·여유 {gap:.1f}{pick}{'' if ok else '·불확실'})")
            names.append(name if ok else None)
            info.append((name if ok else None, diff, crop, alts))
        if fz is not None:
            fz.set_frame(time.monotonic(), [(n, c) for n, _, c, _ in info])
        tr = img_trackers.get(i)
        if tr is None:
            tr = img_trackers[i] = SlotTracker()
            tr.feed(names, base=True)              # 전투 시작 순간 화면은 기준으로만
            return
        key = tuple(notes)
        if dbg and key != getattr(self, "_img_last", {}).get(i):
            self.__dict__.setdefault("_img_last", {})[i] = key
            shot = ""
            if notes:                                  # 칸이 보이면 그 순간 영역 그림도 남김 (확인용)
                try:
                    d = os.path.join(P_OCRLOG, "img")
                    os.makedirs(d, exist_ok=True)
                    shot = time.strftime("%Y%m%d_%H%M%S") + f"_c{i + 1}_slots.png"
                    img.save(os.path.join(d, shot))
                except Exception:
                    shot = ""
            self.ocr_debug(i, "  [그림] 칸: " + (" | ".join(notes) if notes else "(없음)") + (f" · 캡처 {shot}" if shot else ""))
        added = tr.feed(names)
        for k, name in enumerate(added):
            _, diff, crop, alts = info[tr.add_from + k]
            if fz is not None:
                self._fuse_emit(i, fz.add_image(time.monotonic(), name, diff, crop, alts), xdedup, dbg)
            else:
                self._fuse_emit(i, [(name, "그림", None)], xdedup, dbg)

    def _fuse_emit(self, i, results, xdedup, dbg):
        """합친 결과를 실제로 셈 + 배울 그림 저장"""
        idb = getattr(self, "icon_db", None)
        for name, src, learn in results:
            if learn and idb and idb.learn(*learn) and dbg:
                self.ocr_debug(i, f"  [그림 배움] {learn[0]} — 게임 화면 그림을 저장, 다음부터 이 그림으로 비교")
            if not xdedup.allow(i, "", name, 1, time.monotonic()):
                self.loot_q.put(("party_dup", i, None))
                if dbg:
                    self.ocr_debug(i, f"  [중복] {name}  → 다른 클라에서 이미 셈")
                continue
            if dbg:
                self.ocr_debug(i, f"  [추가·{src}] {name}")
            if name not in self.db.items and name + "(거래불가)" in self.db.items:
                name = name + "(거래불가)"                  # 배운 그림 이름(기본 이름) → 시세표의 거래불가 이름으로
            if name in self.db.items or "(거래불가)" not in name:
                item = (name, 1, True)
            else:                                        # 시세표에 없는 거래불가 → 기본 아이템 상재가로
                item = (name, 1, False, "base=" + name.replace("(거래불가)", "").strip())
            self.loot_q.put(("loot", i, item, f"[{src}] {name}"))

    def icon_worker(self):
        """백그라운드: 시세표 아이템의 그림을 거타 그림 저장소에서 한 번만 받아 두고 불러옴"""
        from icons import IconDB
        time.sleep(3)
        urls = load_json(os.path.join(getattr(sys, "_MEIPASS", BASE), "icon_urls.json"), {}) or {}
        shutil.rmtree(os.path.join(DATA, "icons"), ignore_errors=True)   # 옛 그림 폴더 (투명 처리 전)
        idb = IconDB(os.path.join(DATA, "icons2"), urls)
        names = list(self.db.items)
        try:                                              # 잘못 배운 그림(다른 아이템 칸을 배운 것) 먼저 지움
            idb.validate_learned(names, log=lambda m: self.ocr_debug(0, "  [그림 점검] " + m))
        except Exception:
            pass
        n0 = idb.load(names)
        self.icon_db = idb
        # 먼저 받을 것: 지금 전리품·최근 획득·육의전 아이템 → 그다음 나머지
        first = [n for ss in self.sessions for n in ss.loot] + [r[2] for r in list(self.loot_log)]
        first += [n for n, v in self.db.items.items() if v.get("kind") == "육의전"]
        order = list(dict.fromkeys([n for n in first if n in self.db.items] + names))
        log = lambda t: self.ocr_debug(self.cur, "  [그림] " + t)
        log(f"아이템 그림 {n0:,}개 있음 · 없는 그림 받기 시작")
        res = idb.download(order, log=log)
        n = len(idb.templates)
        self.root.after(0, lambda: self.notice(f"전리품 그림 인식 준비됨 · 아이템 그림 {n:,}개"
                                               + (f" (못 찾은 그림 {res[2]}개)" if res and res[2] else ""), ms=8000))

    def ocr_debug(self, i, text):
        """인식 기록 한 줄 남기기 (기록 켜져 있을 때만)"""
        if not self.settings["loot_ocr"].get("debug"):
            return
        try:
            os.makedirs(P_OCRLOG, exist_ok=True)
            name = self.sessions[i].name if i < len(self.sessions) else f"클라 {i + 1}"
            with open(os.path.join(P_OCRLOG, time.strftime("ocr_%Y%m%d.txt")), "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} [{name}] {text}\n")
        except OSError:
            pass

    def ocr_debug_shot(self, eng, i):
        """새 줄이 생긴 순간의 캡처 원본/OCR용 그림 저장 (최근 300장만 유지). 파일 이름 반환"""
        try:
            d = os.path.join(P_OCRLOG, "img")
            os.makedirs(d, exist_ok=True)
            stem = time.strftime("%Y%m%d_%H%M%S") + f"_c{i + 1}"
            eng.save_debug_images(os.path.join(d, stem))
            files = sorted(f for f in os.listdir(d) if f.endswith(".png"))
            for f in files[:-600]:
                os.remove(os.path.join(d, f))
            return stem
        except Exception:
            return ""

    def zip_ocr_log(self):
        """보내기용 압축: 오늘 기록 + 최근 캡처 40쌍 + 설정 요약"""
        import zipfile
        if not os.path.isdir(P_OCRLOG):
            messagebox.showinfo(APP_NAME, "아직 기록이 없어요. '인식 기록 남기기'를 켜고 사냥을 해 주세요.", parent=self.ocr_win)
            return
        out = os.path.join(DATA, time.strftime("인식기록_%Y%m%d_%H%M.zip"))
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(os.listdir(P_OCRLOG))[-3:]:
                if f.endswith(".txt"):
                    z.write(os.path.join(P_OCRLOG, f), f)
            d = os.path.join(P_OCRLOG, "img")
            if os.path.isdir(d):
                for f in sorted(os.listdir(d))[-80:]:
                    z.write(os.path.join(d, f), "img/" + f)
            yp = os.path.join(DATA, "yuk_log.txt")
            if os.path.exists(yp):
                z.write(yp, "yuk_log.txt")                    # 육의전 실시간 조회 결과
            lc = self.settings["loot_ocr"]
            info = {"version": VERSION, "debug": lc.get("debug"), "mode": lc.get("mode", "image"),
                    "loot_img": self.settings.get("loot_img"), "keywords": lc.get("keywords"), "scale": lc.get("scale"),
                    "battle_only": lc.get("battle_only"), "grace_sec": lc.get("grace_sec"),
                    "clients": {str(i): self.ocr_effective(i)[0] for i in range(len(self.sessions))},
                    "ocr_status": self.ocr_status}
            z.writestr("설정.json", __import__("json").dumps(info, ensure_ascii=False, indent=2))
        messagebox.showinfo(APP_NAME, f"보내기용 파일을 만들었어요.\n{out}\n\n이 파일을 Claude에게 보내주세요.", parent=self.ocr_win)
        try:
            os.startfile(DATA)
        except Exception:
            pass

    def _loot_window_open(self, i, lc):
        """전리품 인식을 할 때인지: 전투 중이거나, 전투가 끝난 지 grace_sec 초 이내"""
        if i >= len(self.sessions):
            return False
        sess = self.sessions[i]
        if sess.battle_active:
            return True
        done = getattr(sess, "last_done", None)
        try:
            grace = float(lc.get("grace_sec", 10))
        except (TypeError, ValueError):
            grace = 10.0
        return done is not None and time.monotonic() - done < grace

    def handle_loot_queue(self):
        changed = False
        try:
            while True:
                msg = self.loot_q.get_nowait()
                kind, i = msg[0], msg[1]
                if kind == "lines":
                    self.ocr_lines[i] = msg[2]
                    self.ocr_state[i] = ("ok", time.monotonic())
                elif kind in ("blocked", "nowin"):
                    self.ocr_state[i] = (kind, time.monotonic())
                elif kind == "error":
                    self.ocr_lines[i] = [f"(오류) {msg[2]}"]
                    self.ocr_state[i] = ("error", time.monotonic(), msg[2])
                elif kind == "party_dup":            # 여러 클라에 같은 획득 메시지 = 같은 파티 → 파티 묶음 자동 켜기
                    if not self.settings.get("party") and not self.settings.get("party_auto_done"):
                        self.settings["party"] = True
                        self.settings["party_auto_done"] = True
                        try:
                            self.v_party.set(True)
                        except Exception:
                            pass
                        self._chip_sig = None
                        self.save_settings()
                        self.notice("여러 클라에 같은 획득 메시지가 보여서(같은 파티) '파티 묶음'을 켰어요 — 전리품·수익을 합쳐서 보여줘요",
                                    ms=10000)
                elif kind == "idle":
                    self.ocr_lines[i] = ["(전투 중이 아니라 쉬는 중 — 전투가 시작되면 읽기 시작해요)"]
                    self.ocr_state[i] = ("idle", time.monotonic())
                elif kind == "loot" and i < len(self.sessions):
                    r, line = msg[2], msg[3]
                    name, qty, known = same_item(r[0]), r[1], r[2]
                    if name.endswith("(거래불가)"):        # 원래부터 거래불가인 아이템(소형분노의정수 등)은 같은 이름 하나로
                        b = name[:-len("(거래불가)")].strip()
                        if self.db.items.get(b, {}).get("kind") == "거래불가" or \
                                self.db.items.get(same_item(b), {}).get("kind") == "거래불가":
                            name, known = b, True
                    if not known and name not in self.db.items:
                        tag = r[3] if len(r) > 3 else ""
                        if not str(tag).startswith("base="):     # 시세표에 없는 아이템은 넣지 않음
                            continue
                        base = tag[5:]                            # 거래불가 아이템 → 원래 아이템의 상재가
                        bv = self.db.items.get(base, {})
                        price = self.db.sang_price(base) or bv.get("price", 0)
                        kind = bv.get("kind") if str(bv.get("kind", "")).startswith("상재") else "상재x1.3"
                        self.db.set_price(name, price, kind, user=False)
                    self.sessions[i].add_loot(name, qty)
                    self.loot_log.appendleft((time.strftime("%H:%M:%S"), i, name, qty, line))
                    self.last_loot = (time.strftime("%H:%M"), name, i)
                    val = self.db.price(name) * qty
                    if val >= 5_000_000:                   # 500만 이상 → 화면에 크게 알림
                        self.show_big_drop(name, val, i)
                    changed = True
        except queue.Empty:
            pass
        if changed:
            self._chip_sig = None
            if self.loot_win and self.loot_win.winfo_exists():
                self.refresh_loot_list()
            self.refresh_ocr_window(log=True)

    def toggle_ocr(self):
        lc = self.settings["loot_ocr"]
        if not self.ocr_effective(self.cur)[0].get("rel"):
            lc["enabled"] = True
            self.open_ocr_settings()
        else:
            lc["enabled"] = not lc["enabled"]
        self.save_settings()

    def open_ocr_settings(self):
        if self.ocr_win and self.ocr_win.winfo_exists():
            self.ocr_win.lift()
            return
        lc = self.settings["loot_ocr"]
        w = tk.Toplevel(self.root)
        w.title("전리품 자동 인식 설정")
        w.configure(bg=BG, padx=10, pady=8)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        w.geometry(f"+{self.root.winfo_x()}+{self.root.winfo_y() + self.root.winfo_height() + 4}")
        self.ocr_win = w

        self.lb_ocr_title = tk.Label(w, bg=BG, fg=TEXT, font=F(10, True))
        self.lb_ocr_title.grid(row=0, column=0, columnspan=3, sticky="w")
        tk.Label(w, text="아이템을 얻을 때 '○○을(를) 획득' 같은 메시지가 뜨는 창(채팅/시스템 메시지)을 지정하세요.\n"
                         "새로 올라온 줄만 읽어서 전리품 목록에 자동으로 더해요.",
                 bg=BG, fg=SUB, font=F(8), justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 6))
        self.lb_ocr_status = tk.Label(w, text="", bg=BG, fg=DIM, font=F(8))
        self.lb_ocr_status.grid(row=2, column=0, columnspan=3, sticky="w")

        tk.Label(w, text="1", bg=BADGE, fg=TEXT, font=F(9, True), width=2).grid(row=3, column=0, sticky="w", pady=4)
        tk.Label(w, text="메시지 영역", bg=BG, fg=TEXT, font=F(9)).grid(row=3, column=1, sticky="w", padx=6)

        def set_rect():
            def done(rect):
                rel = self.region_from_drag(rect, w) if rect else None
                if rel:
                    cfg = lc["clients"].setdefault(str(self.cur), {})
                    cfg.pop("rect", None)
                    cfg["rel"] = rel
                    self.save_settings()
                self.refresh_ocr_window(full=True)
            self.select_region(done, "거상 창 안에서 아이템 획득 메시지가 뜨는 부분을 드래그하세요  (Esc 취소)")
        self._btn(w, "영역 지정", set_rect, pack=False).grid(row=3, column=2, sticky="e")
        self.lb_ocr_rect = tk.Label(w, text="", bg=BG, fg=DIM, font=F(8))
        self.lb_ocr_rect.grid(row=4, column=1, columnspan=2, sticky="w", padx=6)

        # 인식 방식: 그림(화면 위쪽 가운데 획득 아이템 칸) / 글자(채팅 메시지)
        mf = tk.Frame(w, bg=GOLD if False else BG, highlightthickness=1, highlightbackground="#5a4c2c", padx=8, pady=6)
        mf.grid(row=30, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        tk.Label(mf, text="인식 방식", bg=BG, fg=GOLD, font=F(9, True)).grid(row=0, column=0, sticky="w")
        v_mode = tk.StringVar(value=lc.get("mode", "image"))

        def set_mode():
            lc["mode"] = v_mode.get()
            self.save_settings()
        tk.Radiobutton(mf, text="그림 (획득 아이템 칸)  · 글자는 비교 기록만", value="image", variable=v_mode, command=set_mode,
                       bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG, font=F(9)).grid(row=1, column=0, sticky="w")
        tk.Radiobutton(mf, text="글자 (채팅 획득 메시지)", value="text", variable=v_mode, command=set_mode,
                       bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG, font=F(9)).grid(row=2, column=0, sticky="w")
        lb_img = tk.Label(mf, text="", bg=BG, fg=DIM, font=F(8))
        lb_img.grid(row=3, column=0, sticky="w", pady=(4, 0))

        def paint_img():
            c = self.settings.setdefault("loot_img", {}).setdefault("clients", {}).get(str(self.cur)) or {}
            idb = getattr(self, "icon_db", None)
            prog = f" · 아이템 그림 {len(idb.templates):,}개 준비" if idb and idb.templates else " · 아이템 그림 받는 중…"
            lb_img.config(text=("그림 영역: 직접 지정" if c.get("rel") else "그림 영역: 기본 (화면 위쪽 가운데)") + prog)

        def set_img_rect():
            def done(rect):
                rel = self.region_from_drag(rect, w) if rect else None
                if rel:
                    self.settings.setdefault("loot_img", {}).setdefault("clients", {})[str(self.cur)] = {"rel": rel}
                    self.save_settings()
                paint_img()
            self.select_region(done, "아이템을 얻을 때 그림 칸이 뜨는 부분(화면 위쪽 가운데)을 넉넉하게 드래그하세요  (Esc 취소)")
        self._btn(mf, "그림 영역 지정", set_img_rect, pack=False).grid(row=3, column=1, sticky="e", padx=(8, 0))
        paint_img()

        opt = tk.Frame(w, bg=BG)
        opt.grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.v_invert = tk.BooleanVar(value=False)

        def set_invert():
            cfg, src = self.ocr_effective(self.cur)
            u = lc["clients"].setdefault(str(self.cur), {})
            if src == "default":                      # 기본 영역을 내 설정으로 복사한 뒤 바꿈
                u["rel"] = list(cfg["rel"])
            u["invert"] = self.v_invert.get()
            self.save_settings()
        tk.Checkbutton(opt, text="색 반전 (어두운 바탕의 밝은 글씨가 잘 안 읽힐 때)", variable=self.v_invert,
                       command=set_invert, bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXT, font=F(8)).pack(side="left")
        opt2 = tk.Frame(w, bg=BG)
        opt2.grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))
        tk.Label(opt2, text="획득 문구", bg=BG, fg=TEXT, font=F(9)).pack(side="left")
        v_kw = tk.StringVar(value=", ".join(lc["keywords"]))
        tk.Entry(opt2, textvariable=v_kw, width=22, font=F(9), bg=PANEL, fg=TEXT, insertbackground=TEXT,
                 relief="flat").pack(side="left", padx=4)
        tk.Label(opt2, text="(쉼표로 구분, 비우면 아이템 이름만 보고 판단)", bg=BG, fg=DIM, font=F(8)).pack(side="left")

        def set_kw(*_):
            lc["keywords"] = [k.strip() for k in v_kw.get().split(",") if k.strip()]
            self.save_settings()
        v_kw.trace_add("write", set_kw)

        # ── 글자색 필터 (정확도 핵심)
        opt3 = tk.Frame(w, bg=BG)
        opt3.grid(row=7, column=0, columnspan=3, sticky="w", pady=(6, 0))
        tk.Label(opt3, text="획득 메시지 글자색", bg=BG, fg=TEXT, font=F(9)).pack(side="left")
        self.sw_color = tk.Label(opt3, text="   없음   ", bg=PANEL, fg=DIM, font=F(8), relief="flat")
        self.sw_color.pack(side="left", padx=4)
        self._btn(opt3, "글자색 고르기", self.pick_text_color)
        self._btn(opt3, "지우기", lambda: self._set_ocr_cfg(text_color=None))
        tk.Label(opt3, text="허용 차이", bg=BG, fg=TEXT, font=F(8)).pack(side="left", padx=(6, 2))
        self.v_tol = tk.StringVar(value="60")
        sp = tk.Spinbox(opt3, from_=10, to=150, increment=5, width=4, textvariable=self.v_tol, font=F(8))
        sp.pack(side="left")
        def on_tol(*_):
            v = self.v_tol.get()
            if v.isdigit() and int(v) != int(self.ocr_effective(self.cur)[0].get("tol", 60)):
                self._set_ocr_cfg(tol=int(v))       # 값이 실제로 바뀔 때만 저장
        self.v_tol.trace_add("write", on_tol)
        opt3b = tk.Frame(w, bg=BG)
        opt3b.grid(row=8, column=0, columnspan=3, sticky="w", pady=(2, 0))
        self.v_bright = tk.BooleanVar(value=bool(lc.get("bright", 185)))

        def set_bright():
            lc["bright"] = 185 if self.v_bright.get() else 0
            self.save_settings()
        tk.Checkbutton(opt3b, text="밝은(흰) 글씨만 읽기 — 거상 획득 메시지용 기본값 (글자색을 고르면 그쪽 우선)",
                       variable=self.v_bright, command=set_bright, bg=BG, fg=TEXT, selectcolor=PANEL,
                       activebackground=BG, activeforeground=TEXT, font=F(8)).pack(side="left")
        # ── 전투 중에만
        opt4 = tk.Frame(w, bg=BG)
        opt4.grid(row=9, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.v_bonly = tk.BooleanVar(value=bool(lc.get("battle_only", True)))

        def set_bonly():
            lc["battle_only"] = self.v_bonly.get()
            self.save_settings()
        tk.Checkbutton(opt4, text="전투 중에만 인식 · 전투가 끝난 뒤", variable=self.v_bonly, command=set_bonly,
                       bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG, activeforeground=TEXT,
                       font=F(8)).pack(side="left")
        v_grace = tk.StringVar(value=str(lc.get("grace_sec", 10)))
        tk.Spinbox(opt4, from_=0, to=60, width=3, textvariable=v_grace, font=F(8)).pack(side="left", padx=2)
        tk.Label(opt4, text="초까지 (전투 감지나 F9로 전투를 알려줘야 동작)", bg=BG, fg=DIM, font=F(8)).pack(side="left")

        def set_grace(*_):
            if v_grace.get().isdigit():
                lc["grace_sec"] = int(v_grace.get())
                self.save_settings()
        v_grace.trace_add("write", set_grace)

        box = tk.Frame(w, bg=PANEL, padx=8, pady=6)
        box.grid(row=10, column=0, columnspan=3, sticky="we", pady=(8, 4))
        tk.Label(box, text="지금 읽히는 글자 (OCR 결과)", bg=PANEL, fg=SUB, font=F(8)).pack(anchor="w")
        self.tx_ocr = tk.Text(box, width=58, height=6, bg=PANEL, fg=TEXT, font=F(8), relief="flat",
                              highlightthickness=0)
        self.tx_ocr.pack(fill="x")
        box2 = tk.Frame(w, bg=PANEL, padx=8, pady=6)
        box2.grid(row=11, column=0, columnspan=3, sticky="we", pady=(0, 4))
        tk.Label(box2, text="자동으로 추가된 전리품 (잘못 들어갔으면 골라서 취소)", bg=PANEL, fg=SUB, font=F(8)).pack(anchor="w")
        self.lst_ocr_log = tk.Listbox(box2, height=6, bg=PANEL, fg=TEXT, font=F(8), relief="flat",
                                      highlightthickness=0, selectbackground=BADGE, activestyle="none")
        self.lst_ocr_log.pack(fill="x")

        def undo():
            sel = self.lst_ocr_log.curselection()
            if not sel:
                return
            t, i, name, qty, line = list(self.loot_log)[sel[0]]
            self.sessions[i].add_loot(name, -qty)
            del self.loot_log[sel[0]]
            self._chip_sig = None
            self.refresh_ocr_window(log=True)

        bar = tk.Frame(w, bg=BG)
        bar.grid(row=12, column=0, columnspan=3, sticky="we", pady=(6, 0))
        self._btn(bar, "선택 취소", undo)
        dbgbar = tk.Frame(w, bg=BG)
        dbgbar.grid(row=13, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.v_dbg = tk.BooleanVar(value=bool(lc.get("debug")))

        def set_dbg():
            lc["debug"] = self.v_dbg.get()
            self.save_settings()
            if lc["debug"]:
                self.ocr_debug(self.cur, f"===== 기록 시작 (v{VERSION}) =====")
        tk.Checkbutton(dbgbar, text="인식 기록 남기기 (읽은 글자·판정·캡처 그림 저장)", variable=self.v_dbg,
                       command=set_dbg, bg=BG, fg=GOLD, selectcolor=PANEL, activebackground=BG,
                       activeforeground=GOLD, font=F(8, True)).pack(side="left")
        self._btn(dbgbar, "보내기용 압축", self.zip_ocr_log, side="right")
        self._btn(dbgbar, "기록 폴더", lambda: (os.makedirs(P_OCRLOG, exist_ok=True), self._open(P_OCRLOG)), side="right")

        def revert():
            if messagebox.askyesno(APP_NAME, f"[{self.s.name}] 직접 지정한 메시지 영역을 지우고 기본 영역으로 돌아갈까요?",
                                   parent=w):
                lc["clients"].pop(str(self.cur), None)
                self.save_settings()
                self.refresh_ocr_window(full=True)
        self._btn(bar, "기본 영역으로 되돌리기", revert)
        self._btn(bar, "클라 전환", lambda: (self.next_client(), self.refresh_ocr_window(full=True)))
        self._btn(bar, "닫기", w.destroy, side="right")
        self.refresh_ocr_window(full=True, log=True)
        self._ocr_live()

    def _set_ocr_cfg(self, **kv):
        """현재 클라의 전리품 인식 설정 값 변경 (기본 영역을 쓰는 중이면 내 설정으로 복사한 뒤 변경)"""
        lc = self.settings["loot_ocr"]
        cfg, src = self.ocr_effective(self.cur)
        if not cfg.get("rel"):
            return
        u = lc["clients"].setdefault(str(self.cur), {})
        if src == "default":
            for k in ("rel", "invert", "text_color", "tol"):
                if k in cfg and k not in u:
                    u[k] = list(cfg[k]) if isinstance(cfg[k], list) else cfg[k]
        for k, v in kv.items():
            if v is None:
                u.pop(k, None)
            else:
                u[k] = v
        self.save_settings()
        if "text_color" in kv:
            self.refresh_ocr_window(full=True)

    def pick_text_color(self):
        """지금 메시지 영역을 크게 보여주고, 아이템 획득 메시지 글자를 클릭하면 그 색만 읽게 함"""
        cfg, _ = self.ocr_effective(self.cur)
        rect = self.wins.abs_rect(self.cur, cfg["rel"]) if cfg.get("rel") else None
        buf = grab(*rect) if rect else None
        if not buf:
            messagebox.showinfo(APP_NAME, "먼저 메시지 영역을 지정하고, 거상 창이 화면에 보이게 해 주세요.", parent=self.ocr_win)
            return
        try:
            from PIL import Image, ImageTk
            from ocr import color_mask
        except Exception:
            messagebox.showerror(APP_NAME, "Pillow가 없어 글자색 기능을 쓸 수 없어요.", parent=self.ocr_win)
            return
        img = Image.frombuffer("RGBA", (rect[2], rect[3]), buf, "raw", "BGRA", 0, 1).convert("RGB")
        sc = max(1, min(4, 700 // max(1, img.width)))
        pw = tk.Toplevel(self.ocr_win)
        pw.title("글자색 고르기 — 아이템 획득 메시지의 글자를 클릭하세요")
        pw.configure(bg=BG, padx=8, pady=8)
        pw.attributes("-topmost", True)
        tk.Label(pw, text="아이템 획득 메시지 글자 위를 클릭하세요 (글자 가운데를 누르면 정확해요)",
                 bg=BG, fg=SUB, font=F(9)).pack(anchor="w")
        ph = ImageTk.PhotoImage(img.resize((img.width * sc, img.height * sc), Image.NEAREST))
        lb = tk.Label(pw, image=ph, cursor="crosshair", bd=0)
        lb.image = ph
        lb.pack(pady=4)
        tk.Label(pw, text="미리보기 (검은 글씨만 읽어요)", bg=BG, fg=SUB, font=F(9)).pack(anchor="w")
        pv = tk.Label(pw, bg=BG, bd=0)
        pv.pack(pady=4)
        info = tk.Label(pw, text="", bg=BG, fg=GOLD, font=F(9))
        info.pack(anchor="w")

        def click(e):
            x = min(img.width - 1, max(0, e.x // sc))
            y = min(img.height - 1, max(0, e.y // sc))
            c = list(img.getpixel((x, y)))[:3]
            tol = int(self.v_tol.get()) if self.v_tol.get().isdigit() else 60
            m = color_mask(img, c, tol).resize((img.width * sc, img.height * sc), Image.NEAREST)
            p2 = ImageTk.PhotoImage(m)
            pv.config(image=p2)
            pv.image = p2
            self._set_ocr_cfg(text_color=c)
            info.config(text=f"글자색 RGB{tuple(c)} 저장됨 · 미리보기에 글자가 끊기면 '허용 차이'를 올리고 다시 클릭")
        lb.bind("<Button-1>", click)
        self._btn(pw, "닫기", pw.destroy, side="right")

    def _ocr_live(self):
        if self.ocr_win and self.ocr_win.winfo_exists():
            self.refresh_ocr_window()
            self.ocr_win.after(700, self._ocr_live)

    def refresh_ocr_window(self, full=False, log=False):
        w = self.ocr_win
        if not (w and w.winfo_exists()):
            return
        lc = self.settings["loot_ocr"]
        cfg, src = self.ocr_effective(self.cur)
        if full:
            self.lb_ocr_title.config(text=f"[{self.s.name}] 전리품 자동 인식")
            r = cfg.get("rel")
            wd, wc = self.win_desc(self.cur)
            self.lb_ocr_rect.config(text=(f"✔ [{self.src_text(src)}] 창 안 {r[0]},{r[1]}  {r[2]}x{r[3]}  ·  {wd}"
                                          if r else f"미지정  ·  {wd}"), fg=(wc if r else DIM))
            self.v_invert.set(bool(cfg.get("invert")))
            c = cfg.get("text_color")
            if c:
                hx = "#%02x%02x%02x" % tuple(c[:3])
                self.sw_color.config(text="        ", bg=hx)
            else:
                self.sw_color.config(text="   없음   ", bg=PANEL)
            self.v_tol.set(str(cfg.get("tol", 60)))
        on = "켜짐" if lc["enabled"] else "꺼짐 (하단 버튼으로 켜기)"
        self.lb_ocr_status.config(text=f"상태: {on} · {self.ocr_status}",
                                  fg=RED if "못" in self.ocr_status or "없어요" in self.ocr_status else DIM)
        lines = self.ocr_lines.get(self.cur)
        txt = "\n".join(lines[-6:]) if lines else ("영역을 지정하면 여기에 읽힌 글자가 보여요" if not cfg.get("rel") else "(읽힌 글자 없음 · 거상 창이 켜져 있는지 확인)")
        if self.tx_ocr.get("1.0", "end-1c") != txt:
            self.tx_ocr.delete("1.0", "end")
            self.tx_ocr.insert("1.0", txt)
        if log or full:
            self.lst_ocr_log.delete(0, "end")
            for t, i, name, qty, line in self.loot_log:
                self.lst_ocr_log.insert("end", f"{t}  [{self.sessions[i].name if i < len(self.sessions) else i}]  "
                                               f"{name} x{qty}   ← {line[:28]}")

    # ------------------------------------------------------------ 자동 업데이트
    def notice(self, text, ms=12000):
        self.lb_notice.config(text=text)
        if text and not self.notice_row.winfo_ismapped():
            self.notice_row.grid(row=5, column=0, sticky="ew", pady=(0, 2))   # 아랫줄 버튼 바로 위
        if ms:
            def clear():
                if self.lb_notice.cget("text") == text:
                    self.lb_notice.config(text="")
                    self.notice_row.grid_forget()
            self.root.after(ms, clear)

    def schedule_update_check(self):
        if self.settings.get("check_update", True) and REPO:
            threading.Thread(target=self.update_worker, daemon=True).start()
        self.root.after(UPDATE_INTERVAL_MS, self.schedule_update_check)

    def update_worker(self):
        """백그라운드: ① 새 시세표 받기 ② 새 프로그램 받기 (자동 업데이트 켜져 있으면 버튼 없이 진행)"""
        auto = self.settings.get("auto_update", True)
        # ① 시세표: exe를 바꾸지 않고 저장소의 prices_seed.csv 만 받아서 합침
        try:
            seed = updater.check_seed(REPO, self.settings.get("seed_version", SEED_VERSION)) if auto else None
        except Exception:
            seed = None
        if seed:
            self.root.after(0, lambda: self._apply_seed(*seed))
        try:
            dflt = updater.check_defaults(REPO, self.defaults.get("version", "")) if auto else None
        except Exception:
            dflt = None
        if dflt:
            self.root.after(0, lambda: self._apply_remote_defaults(dflt))
        # ② 프로그램
        try:
            info = updater.check(REPO, VERSION)
        except Exception:
            return
        if not info:
            return
        if self.pending_update and updater.parse_ver(info["version"]) <= updater.parse_ver(self.pending_version):
            return                                   # 받아 둔 게 이미 최신
        self.pending_update = None                    # 받아 둔 것보다 더 새 버전 → 다시 받기
        self.update_info = info
        if not (auto and updater.can_self_update()):
            self.root.after(0, self._show_update)
            return
        try:
            new = updater.download(info)
        except Exception:
            self.root.after(0, self._show_update)   # 자동으로 못 받으면 버튼으로
            return
        self.root.after(0, lambda: self._auto_ready(new))

    def _apply_seed(self, ver, text):
        import tempfile
        try:
            fd, tmp = tempfile.mkstemp(suffix=".csv")
            with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
                f.write(text)
            seed = PriceDB(tmp)
            os.remove(tmp)
            if len(seed.items) < 100:          # 받다가 잘린 파일이면 무시
                return
            added, updated = self.db.merge_seed(seed)
        except Exception:
            return
        self.settings["seed_version"] = ver
        self.save_settings()
        self._chip_sig = None
        self._build_menu()
        self.notice(f"시세표 자동 갱신 ({ver}) · 새 아이템 {added} · 가격 변경 {updated}")

    def _auto_ready(self, new):
        """새 버전을 받아 둠 → 전투 중이 아닐 때 바로 재시작해서 적용 (사냥 중이면 다시 켜진 뒤 이어서 진행)"""
        self.pending_update = new
        self.pending_version = self.update_info["version"]
        v = self.pending_version
        self.bt_update.config(text=f"⬆ v{v} 지금 재시작")
        self.bt_update.pack(side="right", padx=(0, 3), after=self.bt_check)
        self._wait_safe_update(new, v)

    def _wait_safe_update(self, new, v):
        if self.pending_update != new:
            return
        now = time.monotonic()
        busy = any(s.battle_active or (s.last_done and now - s.last_done < 15) for s in self.sessions)
        if busy:                                       # 전투 중·전리품 인식 중에는 기다렸다가
            self.notice(f"v{v} 준비됨 · 전투가 끝나면 자동으로 적용돼요", ms=0)
            self.root.after(3000, lambda: self._wait_safe_update(new, v))
            return
        self.notice(f"v{v} 업데이트 적용 중… 잠시 후 다시 켜져요", ms=0)
        self.root.after(2000, lambda: self._finish_update(new))

    def _show_update(self):
        v = self.update_info["version"]
        self.bt_update.config(text=f"⬆ v{v} 업데이트")
        self.bt_update.pack(side="right", padx=(0, 3), after=self.bt_check)

    def check_update_now(self):
        """업데이트 버튼: 묻지 않고 바로 확인 → 새 버전이 있으면 받아서 다시 켬 (기록은 자동 저장)"""
        if not REPO:
            messagebox.showinfo(APP_NAME, f"현재 버전 v{VERSION}\n직접 빌드한 버전이라 자동 업데이트를 쓰지 않아요.",
                                parent=self.root)
            return
        if getattr(self, "_updating", False):
            return
        self._updating = True
        self.bt_check.config(text="확인 중…")

        def done(msg=None):
            self._updating = False
            self.bt_check.config(text="업데이트")
            if msg:
                self.notice(msg, ms=6000)

        def work():
            try:
                seed = updater.check_seed(REPO, self.settings.get("seed_version", SEED_VERSION))
                if seed:
                    self.root.after(0, lambda: self._apply_seed(*seed))
                info = updater.check(REPO, VERSION)
            except Exception as ex:
                err = str(ex)
                self.root.after(0, lambda: done(f"업데이트 확인 실패: {err}"))
                return
            if not info:
                sv = self.settings.get("seed_version", SEED_VERSION)
                self.root.after(0, lambda: done(f"최신 버전이에요 (v{VERSION}) · 시세 기준일 {sv}"))
                return
            self.update_info = info
            if self.pending_update and os.path.exists(self.pending_update) and \
                    updater.parse_ver(self.pending_version) >= updater.parse_ver(info["version"]):
                self.root.after(0, lambda: self._finish_update(self.pending_update))   # 받아 둔 게 최신 → 바로 재시작
                return
            if not updater.can_self_update():
                self.root.after(0, lambda: (done(), webbrowser.open(f"https://github.com/{REPO}/releases")))
                return
            v = info["version"]
            self.root.after(0, lambda: self.notice(f"v{v} 받는 중… 다 받으면 자동으로 다시 켜져요", ms=0))

            def prog(got, total):
                if total:
                    self.root.after(0, lambda: self.bt_check.config(text=f"받는 중 {got * 100 // total}%"))
            try:
                new = updater.download(info, prog)
            except Exception as ex:
                err = str(ex)
                self.root.after(0, lambda: done(f"업데이트 받기 실패: {err}"))
                return
            self.root.after(0, lambda: (self.notice(f"v{v} 적용 중… 잠시 후 다시 켜져요", ms=0),
                                        self.root.after(800, lambda: self._finish_update(new))))
        threading.Thread(target=work, daemon=True).start()

    def start_update(self):
        """'⬆ 새 버전' 버튼도 묻지 않고 바로 진행"""
        self.check_update_now()

    def _finish_update(self, new):
        self.autosave(reschedule=False, resume=True)
        self.save_settings()
        self._stop_tray()
        updater.apply_and_restart(new)
        self.root.destroy()

    # ------------------------------------------------------------ 화면 갱신
    def tick(self):
        self.handle_hotkeys()
        self.handle_loot_queue()
        s = self.s
        self.lb_time.config(text=fmt_hms(s.elapsed()), fg=TEXT if s.running else DIM)
        self.lb_btime.config(text=fmt_hms(s.battle_time()), fg=RED if s.battle_active else TEXT)
        self.lb_ntime.config(text=fmt_hms(s.nonbattle_time()))
        st = (s.started_at or "")[11:16]
        en = (s.ended_at or "")[11:16]
        if not st:
            clk = "시작 전"
        elif s.running:
            clk = f"{st} 시작"
        else:
            clk = f"{st} 시작 · {en} 멈춤" if en else f"{st} 시작"
        if self._show_bt:
            clk = f"전투 {fmt_hms(s.battle_time())} · 비전투 {fmt_hms(s.nonbattle_time())}"
        self.lb_clock.config(text=clk)
        dc = self.settings["detect"]
        lc = self.settings["loot_ocr"]
        det_ok = dc["enabled"] and self.get_detector(self.cur).ready()
        ocr_ok = lc["enabled"] and bool(self.ocr_effective(self.cur)[0].get("rel"))
        self._set_lamp(self.lamp_det, det_ok, "전투감지" if (det_ok or not dc["enabled"]) else "전투감지 미설정")
        self._set_lamp(self.lamp_ocr, ocr_ok, "전리품인식" if (ocr_ok or not lc["enabled"]) else "전리품인식 미설정")
        self._paint_ocr_state(ocr_ok, lc)
        self.lb_battles.config(text=str(s.battles))
        if s.battle_active:
            cur = s.battle_time() - getattr(s, "_battle_start_acc", 0)
            self.lb_battles_sub.config(text=f"전투 중 {cur:.0f}초", fg=RED)
        else:
            if s.running and dc["idle_minutes"]:
                left = dc["idle_minutes"] * 60 - s.idle_seconds()
                left = max(0, left)
                self.lb_battles_sub.config(text=f"대기 (일시정지까지 {int(left // 60)}:{int(left % 60):02d})", fg=DIM)
            else:
                self.lb_battles_sub.config(text="대기" if s.running else "일시정지", fg=DIM)
        self.lb_avg.config(text=f"{s.avg_battle():.2f}")
        a = s.avg_battle()
        at = f"{int(a // 60)}:{int(a % 60):02d}" if a >= 60 else f"{a:.1f}초"
        rt = f"{s.battles}회 · {at}"
        if self.lb_right.cget("text") != rt:
            self.lb_right.config(text=rt)
        self.lb_avg_sub.config(text=f"최근 {s.last_battle:.2f}초" if s.battles else " ")
        self._update_profit_display(s)
        self.lb_profit_sub.config(text=self._per_hour_text(s))

        self.dot.itemconfig(self.dot_id, fill=RED if s.battle_active else (GREEN if s.running else DIM))
        self.render_chips()
        self.root.after(200, self.tick)

    # ------------------------------------------------------------ 파티 묶음 보기
    def party_on(self):
        return bool(self.settings.get("party")) and len(self.sessions) > 1

    def toggle_party(self):
        self.settings["party"] = self.v_party.get()
        self._chip_sig = None
        self.save_settings()
        self.notice("파티 묶음: 모든 클라의 전리품·수익을 합쳐서 보여요" if self.settings["party"]
                    else "파티 묶음 해제: 지금 클라만 보여요", ms=4000)

    def view_loot(self):
        """화면에 보여줄 전리품 {이름: 수량} — 파티 묶음이면 모든 클라 합계"""
        if not self.party_on():
            return dict(self.s.loot)
        out = {}
        for ss in self.sessions:
            for n, q in ss.loot.items():
                out[n] = out.get(n, 0) + q
        return out

    def view_split(self):
        sang = yuk = 0
        for n, q in self.view_loot().items():
            if self.db.kind(n) == "육의전":
                yuk += self.db.price(n) * q
            else:
                sang += self.db.price(n) * q
        return sang, yuk

    def view_elapsed(self):
        return max(ss.elapsed() for ss in self.sessions) if self.party_on() else self.s.elapsed()

    def _per_hour_text(self, s):
        """시간당 예상수익: 1분마다만 다시 계산 (사냥 1분 전에는 '1분 후 계산')"""
        st = getattr(self, "_ph", None)
        now = time.monotonic()
        key = ("party" if self.party_on() else self.cur, id(s))
        if st is None or st["key"] != key:
            st = self._ph = {"key": key, "t": -1e9, "val": None}
        el = self.view_elapsed()
        if el < 60:
            st["val"], st["t"] = None, -1e9
            return "시간당 예상수익 · 1분 후 계산"
        if now - st["t"] >= 60 or st["val"] is None:
            st["val"], st["t"] = sum(self.view_split()) / (el / 3600), now
        return f"시간당 예상수익 {fmt_money_short(st['val'])}"

    def _update_profit_display(self, s):
        """누적수익: 전리품이 늘면 목표 금액까지 숫자가 차오르듯 올라가고, 늘어난 금액을 잠깐 표시"""
        sang, yuk = self.view_split()
        target = (sang, yuk)
        view_key = "party" if self.party_on() else self.cur
        st = getattr(self, "_pd", None)
        if st is None or st["client"] != view_key:          # 처음이거나 클라 전환·묶음 전환 → 바로 표시
            st = self._pd = {"client": view_key, "shown": [float(sang), float(yuk)], "target": target,
                             "delta_until": 0}
        if target != st["target"]:
            gain = (sang + yuk) - sum(st["target"])
            if gain > 0:                                      # 늘어난 금액 2.5초 표시
                g_sang, g_yuk = sang - st["target"][0], yuk - st["target"][1]
                self.lb_profit_delta.config(text=f"+{fmt_money_short(gain)}", fg=YUK if g_yuk > g_sang else GOLD)
                st["delta_until"] = time.monotonic() + 2.5
            st["target"] = target
        # 0.2초마다 남은 차이의 45%씩 다가가고, 차이가 0.5% 안쪽이면 딱 맞춤 → 약 1.5~2초에 목표 도달
        for k in (0, 1):
            diff = target[k] - st["shown"][k]
            snap = max(1.0, abs(target[k]) * 0.005)
            st["shown"][k] = float(target[k]) if abs(diff) < snap else st["shown"][k] + diff * 0.45
        shown_sang, shown_yuk = st["shown"]
        n, u = fmt_money(shown_sang + shown_yuk)
        rising = abs(sum(target) - (shown_sang + shown_yuk)) >= 1
        self.lb_profit.config(text=n, fg=GREEN if rising else GOLD)
        self.lb_profit_u.config(text=u)
        self.lb_sang.config(text=f"상재 {fmt_money_short(shown_sang)}")
        self.lb_yuk.config(text=f"육의전 {fmt_money_short(shown_yuk)}")
        if st["delta_until"] and time.monotonic() > st["delta_until"]:
            self.lb_profit_delta.config(text="")
            st["delta_until"] = 0

    # 값어치 등급별 태그 색 (배경, 금액 글자색, 테두리)
    TAG_TIERS = ((5_000_000, "#4a3a1a", "#f0c46a", "#f0c46a"),
                 (1_000_000, "#34284a", "#be96ff", "#be96ff"),
                 (100_000, "#1c3a46", "#6ec8e6", "#465060"),
                 (1, "#2d3139", "#c8ccd4", "#464b56"),
                 (0, "#26282d", "#6e727a", "#3c4049"))

    def _kind_color(self, name):
        if self.db.items.get(name, {}).get("kind") == "거래불가":
            return NOTRADE
        if not self.db.price(name):
            return NOPRICE
        return YUK if self.db.kind(name) == "육의전" else GOLD

    def render_chips(self):
        loot = self.view_loot()
        items = sorted(loot.items(), key=lambda kv: (-self.db.price(kv[0]) * kv[1], kv[0]))   # 수익 큰 순서
        sig = ("party" if self.party_on() else self.cur, tuple(items),
               tuple(self.db.price(n) for n, _ in items))
        if sig == self._chip_sig:
            return
        self._chip_sig = sig
        total = sum(self.db.price(n) * q for n, q in items)
        self.lb_loot_sum.config(text=(f"{len(items)}종 · {sum(q for _, q in items):,}개 · 합계 " if items else ""))
        self.lb_loot_total.config(text=fmt_money_short(total) if items else "")
        self._loot_rows = [(n, q, self.db.price(n), self._kind_color(n),
                            self.db.items.get(n, {}).get("kind") == "거래불가") for n, q in items]
        self._rows_drawn = None
        self._layout_chips()

    def _layout_chips(self):
        """장부형 2열: 수익 큰 순서로 왼쪽→오른쪽, 다음 줄 왼쪽→오른쪽 … (창은 그대로, 넘치면 휠로 스크롤)"""
        rows = getattr(self, "_loot_rows", None)
        if rows is None:
            return
        width = max(120, self.chips.winfo_width())
        RH, GX = 23, 10                                  # 줄 높이, 두 열 사이 간격
        key = (width, id(rows))
        if self._rows_drawn != key:                      # 폭이 바뀌었거나 내용이 바뀌면 다시 그림
            self._rows_drawn = key
            for w in self.chips.winfo_children():
                if w is not getattr(self, "_lb_more", None):
                    w.destroy()
            self._chip_widgets = []
            if not rows:
                lb = tk.Label(self.chips, text="전리품 없음", bg=BG, fg=DIM, font=F(8))
                lb.place(x=0, y=0)
                self._chip_widgets.append(lb)
            else:
                from tkinter import font as tkfont
                fn, fv, fu, fb = F(9), F(9, True), F(7), F(7, True)
                mn = tkfont.Font(font=fn)
                cw = (width - GX) // 2
                shade = PANEL
                for idx, (name, qty, unit, kc, notrade) in enumerate(rows):
                    c = tk.Canvas(self.chips, width=cw, height=RH, bg=BG, highlightthickness=0, cursor="hand2")
                    if (idx // 2) % 2 == 0:              # 한 줄 걸러 옅은 바탕 (두 열 같이)
                        c.create_rectangle(0, 1, cw, RH - 1, fill=shade, outline="")
                    c.create_oval(7, RH / 2 - 3, 13, RH / 2 + 3, fill=kc, outline="")
                    val = unit * qty
                    vtxt = fmt_money_short(val) if val else "0원"
                    c.create_text(cw - 6, RH / 2, text=vtxt, anchor="e", fill=(kc if val else DIM), font=fv)
                    utxt = "거래불가" if notrade else (f"@{fmt_money_short(unit)}" if unit else "단가 없음")
                    ux = int(cw * 0.62)
                    c.create_text(ux, RH / 2 + 1, text=utxt, anchor="w", fill=DIM, font=fu)
                    room = ux - 20 - (18 if qty > 1 else 4)
                    nm = name
                    while mn.measure(nm) > room and len(nm) > 2:      # 너무 길면 … 으로 줄임
                        nm = nm[:-1]
                    if nm != name:
                        nm = nm[:-1] + "…"
                    c.create_text(18, RH / 2, text=nm, anchor="w", fill=TEXT, font=fn)
                    if qty > 1:                           # 수량: 이름 오른쪽 위 빨간 배지
                        bx = 18 + mn.measure(nm) + 9
                        t = str(qty) if qty < 100 else "99+"
                        bw = max(13, 6 + len(t) * 6)
                        c.create_oval(bx - bw / 2, 1, bx + bw / 2, 14, fill="#e65050", outline="")
                        c.create_text(bx, 7.5, text=t, fill="#ffffff", font=fb)
                    c.bind("<Button-3>", lambda e, n=name: (self.open_chip_edit(n), "break")[1])
                    c._idx = idx
                    self._chip_widgets.append(c)
        cells = [c for c in self._chip_widgets if isinstance(c, tk.Canvas)]
        if cells:
            cw = (width - GX) // 2
            nrows = (len(cells) + 1) // 2
            need = nrows * RH
            view = max(RH, self.chips.winfo_height())
            prev = getattr(self, "_chip_count", 0)
            self._chip_count = len(cells)
            self._chip_step = RH
            self._chip_max = max(0, need - view)
            off = min(max(0, getattr(self, "_chip_off", 0)), self._chip_max)
            self._chip_off = off
            for c in cells:
                r, k = divmod(c._idx, 2)
                c.place(x=k * (cw + GX), y=r * RH - off)
                if not getattr(c, "_wheel", False):
                    self._bind_wheel(c)
                    c._wheel = True
            above = sum(2 for r in range(nrows) if (r + 1) * RH <= off)
            below = sum(1 for c in cells if (c._idx // 2) * RH >= off + view)
            self._chip_more2(min(above, len(cells)), below, need > view)
            need = RH
        else:
            need = RH
            self._chip_max = self._chip_off = 0
            if getattr(self, "_lb_more", None) is not None and self._lb_more.winfo_exists():
                self._lb_more.place_forget()
        if abs(int(self.chips.cget("height")) - need) > 1:
            self.chips.config(height=need)

    def _bind_wheel(self, w):
        w.bind("<MouseWheel>", self._chip_wheel, add="+")
        for c in w.winfo_children():
            self._bind_wheel(c)

    def _chip_wheel(self, e):
        if not getattr(self, "_chip_max", 0):
            return
        self._chip_off = min(max(0, getattr(self, "_chip_off", 0) - (1 if e.delta > 0 else -1) * self._chip_step),
                             self._chip_max)
        self._layout_chips()

    def _chip_more2(self, above, below, overflow):
        """안 보이는 전리품이 있으면 오른쪽 아래에 '▼ N개 더' 표시 (휠로 스크롤, 누르면 맨 아래/맨 위)"""
        lb = getattr(self, "_lb_more", None)
        if lb is None or not lb.winfo_exists():
            lb = self._lb_more = tk.Label(self.chips, bg=CHIP, fg=GOLD, font=F(8, True), padx=5)
            lb.bind("<MouseWheel>", self._chip_wheel)
            lb.bind("<Button-1>", lambda e: (setattr(self, "_chip_off", getattr(self, "_chip_max", 0)
                                                     if getattr(self, "_chip_off", 0) < getattr(self, "_chip_max", 0)
                                                     else 0), self._layout_chips()))
        if not overflow or not (above or below):
            lb.place_forget()
            return
        txt = (f"▼ {below}개 더" if below else "") + ("  " if below and above else "") + (f"▲ {above}개" if above else "")
        lb.config(text=txt + "  (휠)")
        lb.place(relx=1.0, rely=1.0, anchor="se")
        lb.lift()

    def open_chip_edit(self, name):
        """전리품 칩 우클릭: 수량·단가·상재/육의전을 직접 고치는 작은 창"""
        s = self.s
        it = self.db.items.get(name, {"price": 0, "kind": ""})
        w = tk.Toplevel(self.root)
        w.title("전리품 수정")
        w.configure(bg=BG, padx=12, pady=10)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        px, py = self.root.winfo_pointerxy()
        w.geometry(f"+{px - 40}+{py - 20}")
        tk.Label(w, text=name, bg=BG, fg=TEXT, font=F(11, True), wraplength=260).grid(row=0, column=0, columnspan=3, sticky="w")
        tk.Label(w, text="수량", bg=BG, fg=SUB, font=F(9)).grid(row=1, column=0, sticky="w", pady=(8, 0))
        tk.Label(w, text="단가(원)", bg=BG, fg=SUB, font=F(9)).grid(row=1, column=1, sticky="w", pady=(8, 0), padx=(8, 0))
        party = self.party_on()
        v_q = tk.StringVar(value=str(self.view_loot().get(name, 0) if party else s.loot.get(name, 0)))
        v_p = tk.StringVar(value=f"{it['price']:,}")
        e_q = tk.Entry(w, textvariable=v_q, width=8, font=F(11), bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat")
        e_p = tk.Entry(w, textvariable=v_p, width=14, font=F(11), bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat")
        e_q.grid(row=2, column=0, sticky="w")
        if party:                                  # 묶음 보기 중에는 합계라 수량은 못 고침 (클라별로 고치기)
            e_q.config(state="disabled", disabledbackground=PANEL, disabledforeground=DIM)
            per = " · ".join(f"{ss.name} {ss.loot.get(name, 0)}" for ss in self.sessions if ss.loot.get(name))
            tk.Label(w, text=f"파티 합계 ({per}) — 수량은 묶음을 끄고 클라별로 수정", bg=BG, fg=DIM,
                     font=F(8)).grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 0))
        e_p.grid(row=2, column=1, sticky="w", padx=(8, 0))
        v_k = tk.StringVar(value=self.db.kind(name))
        kb = tk.Frame(w, bg=BG)
        kb.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))
        lb_yuk = tk.Label(w, text="", bg=BG, fg=DIM, font=F(8))
        lb_yuk.grid(row=5, column=0, columnspan=3, sticky="w")
        orig = {"kind": v_k.get(), "price": it["price"]}
        live = self.yuk_live.get(name)
        if orig["kind"] == "육의전":
            fail = getattr(self, "yuk_fail", None)
            if live:
                lb_yuk.config(text=f"거타 청룡 육의전 최저가 {live[0]:,}원 · 2분마다 자동 갱신 (마지막 {live[1]})", fg=YUK)
            elif fail:
                lb_yuk.config(text="거타 자동 조회가 막혀 있어요 — '거타에서 보기'로 최저가를 보고 입력해 주세요", fg=RED)
            else:
                lb_yuk.config(text="거타 청룡 육의전 최저가 · 2분마다 자동 갱신 (곧 첫 조회)", fg=YUK)

        def kind_changed():
            if v_k.get() == "육의전":                   # 육의전으로 바꾸면 거타 청룡 최저가를 받아와서 단가에 넣음
                lb_yuk.config(text="거타 청룡 육의전 최저가 조회 중…", fg=SUB)
                tok = object()
                w._yuk_tok = tok

                def work():
                    from market import yuk_price
                    try:
                        price, err = yuk_price(name)
                    except Exception as ex:
                        price, err = None, f"거타가 요청을 막음 ({ex})"
                    self._yuk_note(f"{price:,}원" if price else (f"조회 실패: {err}" if err else "매물 없음"), name,
                                   bad=bool(err and not price))

                    def done():
                        if not w.winfo_exists() or getattr(w, "_yuk_tok", None) is not tok or v_k.get() != "육의전":
                            return
                        if price:
                            v_p.set(f"{price:,}")
                            self.yuk_live[name] = (price, time.strftime("%H:%M"))
                            lb_yuk.config(text=f"거타 청룡 육의전 최저가 {price:,}원 ({time.strftime('%H:%M')}) · 이후 2분마다 자동 갱신", fg=YUK)
                        elif err:
                            lb_yuk.config(text=f"거타 자동 조회가 막혀 있어요 ({err[-5:]}) — '거타에서 보기'로 최저가를 보고 입력해 주세요", fg=RED)
                        else:
                            lb_yuk.config(text="육의전에 등록된 매물이 없어요 (거타 청룡) — 단가를 직접 입력해 주세요", fg=RED)
                    self.root.after(0, done)
                threading.Thread(target=work, daemon=True).start()
            else:                                          # 상재로 바꾸면 상재가(상점 판매가 ×1.3)로 바로
                w._yuk_tok = None
                sp = self.db.sang_price(name)
                if sp:
                    v_p.set(f"{sp:,}")
                    lb_yuk.config(text=f"상재가 {sp:,}원 (상점 판매가 ×1.3)", fg=GOLD)
                elif orig["kind"] == "상재":
                    v_p.set(f"{orig['price']:,}")
                    lb_yuk.config(text="")
                else:
                    lb_yuk.config(text="상재가 정보가 없어요 — 단가를 직접 입력해 주세요", fg=RED)
        for k, col in (("상재", GOLD), ("육의전", YUK)):
            tk.Radiobutton(kb, text=k, value=k, variable=v_k, bg=BG, fg=col, selectcolor=PANEL, command=kind_changed,
                           activebackground=BG, activeforeground=col, font=F(9, True)).pack(side="left", padx=(0, 6))

        def clip():
            try:
                return w.clipboard_get()
            except Exception:
                return ""

        def clip_price(t):
            """복사한 글자에서 가격 찾기: 숫자만 복사 → 그 숫자 / 페이지 전체 복사 → 쉼표 붙은 금액 중 가장 작은 값"""
            t = (t or "").strip()
            if not t or len(t) > 200000:
                return None
            one = re.fullmatch(r"[^\d]{0,6}(\d[\d,]*)\s*(원|냥)?\s*", t)
            if one:
                v = int(one.group(1).replace(",", ""))
                return v if v > 0 else None
            # 거타 매물 목록의 가격은 '400,000냥' 모양 (위쪽 '41.0 만냥' 요약·'9,360 개 등록' 같은 숫자는 제외)
            vals = [int(x.replace(",", "")) for x in re.findall(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{3,})냥", t)]
            vals = [v for v in vals if v >= 100]
            return min(vals) if vals else None

        def watch_clip(base, until):
            """'거타에서 보기' 뒤 몇 분 동안 복사한 내용을 지켜보다가 가격이 보이면 단가에 자동 입력"""
            if not w.winfo_exists() or time.monotonic() > until:
                return
            t = clip()
            if t != base:
                pr = clip_price(t)
                if pr:
                    v_k.set("육의전")
                    v_p.set(f"{pr:,}")
                    self.yuk_live[name] = (pr, time.strftime("%H:%M"))
                    lb_yuk.config(text=f"복사한 내용에서 최저가 {pr:,}원을 넣었어요 · 저장(Enter)을 누르면 적용", fg=YUK)
                    w.lift()
                    return
                base = t
            w.after(600, lambda: watch_clip(base, until))

        def open_geota():                                  # 브라우저에서 거타 청룡 육의전 매물 보기 → 가격을 복사하면 자동 입력
            from market import URL
            import urllib.parse as _up
            q = re.sub(r"\(?거래불가\)?", "", name).strip()
            webbrowser.open(URL.format(_up.quote(q)))
            lb_yuk.config(text="사이트에서 최저가 숫자를 드래그해 Ctrl+C 하세요 (페이지 전체 Ctrl+A → Ctrl+C 도 됨) → 자동 입력", fg=YUK)
            watch_clip(clip(), time.monotonic() + 300)
        tk.Button(kb, text="거타에서 보기", command=open_geota, bg=PANEL, fg=YUK, activebackground=BADGE,
                  activeforeground=YUK, relief="flat", bd=0, font=F(8, True), cursor="hand2", padx=6).pack(side="left", padx=(4, 0))
        tot = tk.Label(w, text="", bg=BG, fg=DIM, font=F(9))
        tot.grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))

        def nums():
            try:
                q = max(0, int(v_q.get().replace(",", "") or 0))
            except ValueError:
                q = None
            try:
                p = max(0, int(float(v_p.get().replace(",", "") or 0)))
            except ValueError:
                p = None
            return q, p

        def show(*_):
            q, p = nums()
            tot.config(text=f"합계 {q * p:,}원" if q is not None and p is not None else "숫자만 입력해 주세요")
        v_q.trace_add("write", show)
        v_p.trace_add("write", show)
        show()

        def save(_=None):
            q, p = nums()
            if q is None or p is None:
                return
            old = self.db.items.get(name, {})
            if v_k.get() == "육의전":
                kind = "육의전"
            elif old.get("kind") not in ("", "육의전", None):
                kind = old.get("kind")
            else:
                kind = "상재x1.3" if self.db.sang_price(name) else "직접입력"
            if p != old.get("price") or kind != old.get("kind"):
                self.db.set_price(name, p, kind)      # 직접 고친 단가 → 업데이트로 덮어쓰지 않음
                if kind == "육의전":                    # 가방 가격 창에 '언제 넣은 가격인지' 표시용
                    self.settings.setdefault("yuk_time", {})[name] = time.strftime("%m/%d %H:%M")
                    self.save_settings()
            if not party:
                s.add_loot(name, q - s.loot.get(name, 0))
            self._chip_sig = None
            if self.loot_win and self.loot_win.winfo_exists():
                self.refresh_loot_list()
            w.destroy()

        def delete():
            for ss in (self.sessions if party else [s]):     # 묶음 보기 중이면 모든 클라에서 삭제
                ss.add_loot(name, -10 ** 9)
            self._chip_sig = None
            if self.loot_win and self.loot_win.winfo_exists():
                self.refresh_loot_list()
            w.destroy()
        bb = tk.Frame(w, bg=BG)
        bb.grid(row=7, column=0, columnspan=3, sticky="we", pady=(10, 0))
        self._btn(bb, "저장 (Enter)", save)
        self._btn(bb, "이 전리품 삭제", delete)
        self._btn(bb, "닫기", w.destroy, side="right")
        w.bind("<Return>", save)
        w.bind("<Escape>", lambda e: w.destroy())
        w.after(50, lambda: (e_p.focus_force(), e_p.select_range(0, "end")))

    # ------------------------------------------------------------ 전리품 추가 창
    def open_add_loot(self, preset="", qty=1):
        w = tk.Toplevel(self.root)
        w.title("전리품 추가")
        w.configure(bg=BG)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        x, y = self.root.winfo_x(), self.root.winfo_y() + self.root.winfo_height() + 4
        w.geometry(f"+{x}+{y}")

        def lab(t):
            return tk.Label(w, text=t, bg=BG, fg=SUB, font=F(9))

        lab("아이템 (검색)").grid(row=0, column=0, sticky="w", padx=8, pady=(8, 0))
        v_name = tk.StringVar(value=preset)
        e_name = tk.Entry(w, textvariable=v_name, font=F(10), width=26, bg=PANEL, fg=TEXT,
                          insertbackground=TEXT, relief="flat")
        e_name.grid(row=1, column=0, columnspan=3, padx=8, sticky="we")
        lst = tk.Listbox(w, height=8, font=F(9), bg=PANEL, fg=TEXT, selectbackground=BADGE,
                         relief="flat", highlightthickness=0, activestyle="none")
        lst.grid(row=2, column=0, columnspan=3, padx=8, pady=4, sticky="we")

        lab("수량").grid(row=3, column=0, sticky="w", padx=8)
        lab("단가(원)").grid(row=3, column=1, sticky="w")
        v_qty = tk.StringVar(value=str(qty))
        v_price = tk.StringVar()
        e_qty = tk.Entry(w, textvariable=v_qty, font=F(10), width=6, bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat")
        e_price = tk.Entry(w, textvariable=v_price, font=F(10), width=14, bg=PANEL, fg=TEXT,
                           insertbackground=TEXT, relief="flat")
        e_qty.grid(row=4, column=0, sticky="w", padx=8)
        e_price.grid(row=4, column=1, columnspan=2, sticky="w")
        info = tk.Label(w, text=" ", bg=BG, fg=DIM, font=F(8))
        info.grid(row=5, column=0, columnspan=3, sticky="w", padx=8)
        v_kind = tk.StringVar(value="상재")
        kbox = tk.Frame(w, bg=BG)
        kbox.grid(row=4, column=2, sticky="e", padx=8)
        for k, col in (("상재", GOLD), ("육의전", YUK)):
            tk.Radiobutton(kbox, text=k, value=k, variable=v_kind, bg=BG, fg=col, selectcolor=PANEL,
                           activebackground=BG, activeforeground=col, font=F(8, True)).pack(side="left")

        recent_box = tk.Frame(w, bg=BG)
        recent_box.grid(row=6, column=0, columnspan=3, sticky="w", padx=6, pady=(2, 0))
        for name in self.recent[:8]:
            b = tk.Label(recent_box, text=name if len(name) <= 7 else name[:6] + "…", bg=CHIP, fg=TEXT,
                         font=F(8), padx=4, pady=1, cursor="hand2")
            b.pack(side="left", padx=2)
            b.bind("<Button-1>", lambda e, n=name: (v_name.set(n), fill_price(n), e_qty.focus_set(),
                                                    e_qty.select_range(0, "end")))

        def fill_price(name):
            if name in self.db.items:
                it = self.db.items[name]
                v_price.set(f"{it['price']:,}" if it["price"] else "")
                v_kind.set(self.db.kind(name))
                info.config(text=f"구분: {it['kind'] or '-'}" + ("" if it["price"] else "  ⚠ 단가 미등록 — 입력하면 저장돼요"),
                            fg=DIM if it["price"] else RED)
            else:
                v_price.set("")
                info.config(text="새 아이템 — 단가를 입력하면 시세표에 저장돼요", fg=GOLD)

        def refresh(*_):
            lst.delete(0, "end")
            for n in self.db.search(v_name.get()):
                lst.insert("end", f"{n}   ({self.db.price(n):,})" if self.db.price(n) else f"{n}   (단가 없음)")
            n = v_name.get().strip()
            if n in self.db.items:
                fill_price(n)
            else:
                v_price.set("")
                info.config(text="새 아이템이면 단가를 입력하세요 (시세표에 저장)" if n else " ", fg=GOLD)

        def pick(_=None):
            sel = lst.curselection()
            if not sel and lst.size():
                sel = (0,)
            if sel:
                n = lst.get(sel[0]).split("   (")[0]
                v_name.set(n)
                fill_price(n)
            e_qty.focus_set()
            e_qty.select_range(0, "end")

        def submit(_=None):
            name = v_name.get().strip()
            if not name:
                return
            try:
                q = int(v_qty.get() or "0")
            except ValueError:
                q = 1
            ptxt = v_price.get().replace(",", "").strip()
            try:
                p = int(float(ptxt)) if ptxt else self.db.price(name)
            except ValueError:
                p = self.db.price(name)
            old_kind = self.db.items.get(name, {}).get("kind", "")
            if v_kind.get() == "육의전":
                kind = "육의전"
            else:
                kind = old_kind if old_kind and old_kind != "육의전" else "직접입력"
            if name not in self.db.items or p != self.db.price(name) or kind != old_kind:
                self.db.set_price(name, p, kind)
            if q:
                self.s.add_loot(name, q)
                if name in self.recent:
                    self.recent.remove(name)
                self.recent.insert(0, name)
                del self.recent[12:]
            self._chip_sig = None
            if self.loot_win and self.loot_win.winfo_exists():
                self.refresh_loot_list()
            w.destroy()

        v_name.trace_add("write", refresh)
        e_name.bind("<Down>", lambda e: (lst.focus_set(), lst.selection_set(0)))
        e_name.bind("<Return>", pick)
        lst.bind("<Return>", pick)
        lst.bind("<Double-Button-1>", pick)
        e_qty.bind("<Return>", submit)
        e_price.bind("<Return>", submit)
        w.bind("<Escape>", lambda e: w.destroy())

        btns = tk.Frame(w, bg=BG)
        btns.grid(row=7, column=0, columnspan=3, sticky="e", padx=8, pady=8)
        self._btn(btns, "추가 (Enter)", submit)
        self._btn(btns, "닫기 (Esc)", w.destroy)

        refresh()
        if preset:
            fill_price(preset)
            (e_price if qty == 0 else e_qty).focus_force()
        else:
            w.after(50, e_name.focus_force)

    # ------------------------------------------------------------ 전리품 전체 목록
    def open_loot_list(self):
        if self.loot_win and self.loot_win.winfo_exists():
            self.loot_win.lift()
            self.refresh_loot_list()
            return
        w = tk.Toplevel(self.root)
        w.title("전리품 획득 목록")
        w.configure(bg=BG)
        w.attributes("-topmost", True)
        st = ttk.Style(w)
        st.theme_use("clam")
        st.configure("L.Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                     font=F(9), rowheight=22, borderwidth=0)
        st.configure("L.Treeview.Heading", background=CHIP, foreground=SUB, font=F(9, True))
        st.map("L.Treeview", background=[("selected", BADGE)])
        tv = ttk.Treeview(w, columns=("k", "q", "p", "t"), style="L.Treeview", height=14)
        tv.heading("#0", text="아이템")
        tv.heading("k", text="구분")
        tv.column("k", width=60, anchor="center")
        tv.tag_configure("yuk", foreground=YUK)
        tv.heading("q", text="수량")
        tv.heading("p", text="단가")
        tv.heading("t", text="합계")
        tv.column("#0", width=190)
        tv.column("q", width=60, anchor="e")
        tv.column("p", width=110, anchor="e")
        tv.column("t", width=110, anchor="e")
        tv.pack(fill="both", expand=True, padx=6, pady=6)
        self.lb_list_total = tk.Label(w, text="", bg=BG, fg=GOLD, font=F(10, True))
        self.lb_list_total.pack(anchor="e", padx=10)
        bar = tk.Frame(w, bg=BG)
        bar.pack(fill="x", padx=6, pady=6)

        def sel_name():
            s = tv.selection()
            return tv.item(s[0], "text") if s else None

        def change(d):
            n = sel_name()
            if n:
                self.s.add_loot(n, d)
                self.refresh_loot_list(keep=n)

        self._btn(bar, "＋ 추가", lambda: self.open_add_loot())
        self._btn(bar, "+1", lambda: change(1))
        self._btn(bar, "-1", lambda: change(-1))
        self._btn(bar, "+10", lambda: change(10))
        self._btn(bar, "삭제", lambda: change(-10 ** 9))
        self._btn(bar, "단가 수정", lambda: sel_name() and self.open_add_loot(sel_name(), qty=0))
        self._btn(bar, "닫기", w.destroy, side="right")
        tv.bind("<Double-Button-1>", lambda e: change(1))
        self.loot_win, self.loot_tv = w, tv
        self.refresh_loot_list()

    def refresh_loot_list(self, keep=None):
        tv = self.loot_tv
        tv.delete(*tv.get_children())
        items = sorted(self.s.loot.items(), key=lambda kv: (self.db.kind(kv[0]) != "육의전", -self.db.price(kv[0]) * kv[1]))
        for n, q in items:
            p = self.db.price(n)
            k = self.db.kind(n)
            iid = tv.insert("", "end", text=n, values=(k, f"{q:,}", f"{p:,}" if p else "미등록", f"{p * q:,}"),
                            tags=("yuk",) if k == "육의전" else ())
            if n == keep:
                tv.selection_set(iid)
        self.loot_win.title(f"전리품 획득 목록 - {self.s.name}")
        sang, yuk = self.s.profit_split(self.db)
        self.lb_list_total.config(text=f"상재 {sang:,}원   ·   육의전 {yuk:,}원   ·   합계 {sang + yuk:,}원")
        self._chip_sig = None

    # ------------------------------------------------------------ 저장/종료
    def _remember_geom(self, e=None):
        """창이 실제로 화면에 보일 때만 위치·크기를 기억 (숨김·트레이·켜지는 중에는 0,0 으로 잘못 저장되던 문제)"""
        r = self.root
        try:
            if e is not None and e.widget is not r:
                return
            if not r.winfo_viewable() or r.state() != "normal":
                return
            x, y, w, h = r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height()
        except tk.TclError:
            return
        if w < 50 or h < 50:
            return
        self._last_pos = [x, y]
        if getattr(self, "_resized", False):
            self._last_size = [w, h]

    def save_settings(self):
        self._remember_geom()
        if getattr(self, "_last_pos", None):
            self.settings["pos"] = list(self._last_pos)
        if getattr(self, "_last_size", None):
            self.settings["size"] = list(self._last_size)
        try:
            save_json(P_SETTINGS, self.settings)
        except OSError:
            pass

    def autosave(self, reschedule=True, resume=False):
        try:
            save_json(P_SESSION, {"current": self.cur, "recent": self.recent, "resume_after_update": resume,
                                  "sessions": [s.to_dict() for s in self.sessions]})
        except OSError:
            pass
        if reschedule:
            self.root.after(15000, self.autosave)

    def quit(self):
        self._stop_tray()
        for ss in self.sessions:                         # 프로그램을 꺼도 그날 수익은 달력에 남게
            try:
                self.ledger.credit(ss, self.db, place=self.settings.get('hunt_place'))
            except Exception:
                pass
        self.autosave(reschedule=False)
        self.save_settings()
        self.cloud_push(wait=True)                       # 끄기 전에 계정에 마지막으로 올림 (최대 몇 초)
        if self.pending_update and os.path.exists(self.pending_update):
            try:
                updater.apply_and_restart(self.pending_update, restart=False)   # 끄는 김에 교체만
            except Exception:
                pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def ensure_files():
    if not os.path.exists(P_SETTINGS):
        save_json(P_SETTINGS, DEFAULT_SETTINGS)
    seed_path = os.path.join(getattr(sys, "_MEIPASS", BASE), "prices_seed.csv")
    st = load_json(P_SETTINGS, {})
    if not os.path.exists(P_PRICES) or (st.get("seed_version") or "") < SEED_VERSION:
        db = PriceDB(P_PRICES)
        if os.path.exists(seed_path) and os.path.abspath(seed_path) != os.path.abspath(P_PRICES):
            db.merge_seed(PriceDB(seed_path))
        db.save()
        st["seed_version"] = SEED_VERSION
        save_json(P_SETTINGS, {**DEFAULT_SETTINGS, **st})
    else:                                     # 시세표가 예전 폴더에서 옮겨 오는 등으로 빠진 아이템이 있으면 채움 (있는 줄은 그대로)
        try:
            db = PriceDB(P_PRICES)
            seed = PriceDB(seed_path) if os.path.exists(seed_path) else None
            miss = [n for n in (seed.items if seed else {}) if n not in db.items]
            for n in miss:
                v = seed.items[n]
                db.items[n] = {"price": v["price"], "kind": v["kind"], "sang": v.get("sang", 0), "user": False}
            if miss:
                db.save()
        except Exception:
            pass


def single_instance():
    """프로그램이 이미 켜져 있으면 False (두 개가 동시에 돌면 전리품을 두 번 셈).
    업데이트 직후처럼 이전 프로그램이 막 꺼지는 중일 수 있어 몇 초 기다려 봄"""
    if os.name != "nt":
        return True
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    for _ in range(16):
        h = k.CreateMutexW(None, False, "Local\\GersangHunt_single_instance")
        if h and ctypes.get_last_error() != 183:          # 183 = 이미 있음
            globals()["_SINGLE_MUTEX"] = h                # 프로그램이 끝날 때까지 쥐고 있음
            return True
        if h:
            k.CloseHandle(h)
        time.sleep(0.5)
    return False


SHOW_REQ = os.path.join(DATA, "_show_request")


if __name__ == "__main__":
    set_dpi_aware()
    if not single_instance():
        try:                                              # 이미 켜진 프로그램에 '창 보여 줘' 요청만 남기고 끝냄
            os.makedirs(DATA, exist_ok=True)
            open(SHOW_REQ, "w").close()
        except OSError:
            pass
        sys.exit(0)
    migrate_data_folder()                                 # 예전 위치(exe 옆) 기록 → 내 문서\GersangHunt
    migrate_old_files()
    ensure_files()
    App().run()
