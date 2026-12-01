# -*- coding: utf-8 -*-
"""전리품 자동 인식: 게임 메시지 영역을 Windows 내장 OCR(한국어)로 읽고 새로 뜬 줄에서 아이템을 찾음"""
import asyncio
import difflib
import re

from detect import grab

_SPACE = re.compile(r"\s+")


def norm(s):
    return _SPACE.sub("", s or "")


def sim(a, b):
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


# ---------------------------------------------------------------- OCR 엔진
class WinOcr:
    def __init__(self):
        self.ok = False
        self.err = ""
        self.engine = None
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine
            self.engine = OcrEngine.try_create_from_language(Language("ko"))
            if self.engine is None:
                self.err = "Windows 한국어 OCR이 없어요 (설정 → 시간 및 언어 → 언어에서 한국어 추가)"
            else:
                self.ok = True
        except Exception as ex:
            self.err = f"Windows OCR을 불러오지 못했어요: {ex}"
        try:
            from PIL import Image, ImageOps  # noqa
            self.pil = True
        except Exception:
            self.pil = False

    def _prep(self, buf, w, h, scale, invert, color=None, tol=60):
        if not self.pil:
            return buf, w, h
        from PIL import Image, ImageChops, ImageOps
        img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
        if color:
            img = color_mask(img, color, tol)       # 지정한 글자색만 검은 글씨로, 나머지는 흰 바탕
        elif invert:
            img = ImageOps.invert(img)
        if scale > 1:
            img = img.resize((w * scale, h * scale), Image.LANCZOS)
        self.last_prep = img                       # 디버그 기록용 (실제로 OCR에 넣은 그림)
        img = img.convert("RGBA")
        return img.tobytes("raw", "BGRA"), img.width, img.height

    async def _recognize(self, data, w, h):
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter
        dw = DataWriter()
        try:
            dw.write_bytes(data)
        except TypeError:
            dw.write_bytes(list(data))
        sb = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8, w, h,
                                                    BitmapAlphaMode.IGNORE)
        res = await self.engine.recognize_async(sb)
        return [ln.text for ln in res.lines]

    def read(self, rect, scale=3, invert=False, color=None, tol=60):
        if not self.ok:
            return None
        x, y, w, h = rect
        buf = grab(x, y, w, h)
        if not buf:
            return None
        self.last_buf = (buf, w, h)                # 디버그 기록용 (캡처 원본)
        data, w2, h2 = self._prep(buf, w, h, scale, invert, color, tol)
        return asyncio.run(self._recognize(data, w2, h2))

    def save_debug_images(self, path_prefix):
        """마지막 캡처 원본(_raw.png)과 OCR에 넣은 그림(_ocr.png) 저장"""
        if not self.pil or not getattr(self, "last_buf", None):
            return
        from PIL import Image
        buf, w, h = self.last_buf
        Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB").save(path_prefix + "_raw.png")
        if getattr(self, "last_prep", None) is not None:
            self.last_prep.save(path_prefix + "_ocr.png")


def color_mask(img, color, tol=60):
    """RGB 이미지에서 color 와 비슷한(채널별 차이 < tol) 픽셀만 검정, 나머지 흰색 (numpy 없이 Pillow만)"""
    from PIL import Image, ImageChops
    diff = ImageChops.difference(img, Image.new("RGB", img.size, tuple(color)))
    r, g, b = diff.split()
    m = ImageChops.lighter(r, ImageChops.lighter(g, b))
    return m.point(lambda v: 0 if v < tol else 255).convert("RGB")


# ---------------------------------------------------------------- 새 줄 골라내기
class LineTracker:
    """채팅창은 새 줄이 아래에 붙고 위로 밀려 올라감 → 이전 화면과 겹치는 부분을 빼고 새 줄만 반환"""

    def __init__(self, threshold=0.75):
        self.prev = None
        self.th = threshold

    def reset(self):
        self.prev = None

    def feed(self, lines):
        cur = [norm(x) for x in lines if norm(x)]
        prev, self.prev = self.prev, cur
        if prev is None:          # 첫 화면은 이미 있던 메시지로 간주
            return []
        n = len(prev)
        for m in range(n + 1):    # m = 위로 밀려난 줄 수 (적은 쪽부터)
            k = n - m             # 겹치는 줄 수
            if k == 0:
                break
            if k > len(cur):
                continue
            if all(sim(prev[m + i], cur[i]) >= self.th for i in range(k)):
                return cur[k:]
        # 겹침을 못 찾음 (한꺼번에 많이 밀림 등) → 이전 화면에 없던 줄만
        return [c for c in cur if not any(sim(c, p) >= self.th for p in prev)]


# ---------------------------------------------------------------- 아이템 찾기
QTY_RE = re.compile(r"(\d{1,5})개|[xX×](\d{1,5})")
NAME_RE = re.compile(r"\[?([^\[\]]{2,30}?)\]?(?:을|를|이|가)?(?:\((?:을|를|이|가)\))?(?:획득|얻)")


class LootParser:
    def __init__(self, db, keywords=("획득", "얻었", "얻음"), cutoff=0.65):
        self.db = db
        self.keywords = [norm(k) for k in keywords if norm(k)]
        self.cutoff = cutoff
        self._cache_key = None

    def _names(self):
        key = len(self.db.items)
        if key != self._cache_key:
            self._map = {norm(n): n for n in self.db.items}
            self._sorted = sorted(self._map, key=len, reverse=True)
            self._cache_key = key
        return self._map, self._sorted

    def parse(self, line):
        """line(공백 제거됨) → (아이템명, 수량, 등록여부) 또는 None"""
        return self.explain(line)[0]

    def explain(self, line):
        """(결과, 이유) — 디버그 기록에 '왜 넣었는지/안 넣었는지'를 남기기 위함"""
        if self.keywords and not any(k in line for k in self.keywords):
            return None, "획득 문구 없음"
        m = QTY_RE.search(line)
        qty = int(m.group(1) or m.group(2)) if m else 1
        mp, names = self._names()
        for n in names:                       # 1) 시세표 이름이 그대로 들어 있으면
            if len(n) >= 2 and n in line:
                return (mp[n], qty, True), f"이름 그대로 일치 ({mp[n]})"
        mm = NAME_RE.search(line)             # 2) "○○을(를) 획득" 에서 이름 부분만 떼어 비슷한 이름 찾기
        chunk = mm.group(1) if mm else line
        chunk = QTY_RE.sub("", chunk).strip("[]()<>「」'\":")
        close = difflib.get_close_matches(chunk, names, n=1, cutoff=self.cutoff)
        if close:
            r = sim(chunk, close[0])
            return (mp[close[0]], qty, True), f"비슷한 이름 '{chunk}' → {mp[close[0]]} (유사도 {r:.2f})"
        best = difflib.get_close_matches(chunk, names, n=1, cutoff=0.0)
        hint = f", 가장 비슷한 이름 {mp[best[0]]} ({sim(chunk, best[0]):.2f})" if best else ""
        if mm and len(chunk) >= 2:            # 3) 시세표에 없는 새 아이템
            return (chunk, qty, False), f"시세표에 없는 이름 '{chunk}'{hint}"
        return None, f"이름을 못 찾음 '{chunk}'{hint}"
