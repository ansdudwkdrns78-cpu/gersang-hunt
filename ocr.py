# -*- coding: utf-8 -*-
"""전리품 자동 인식: 게임 메시지 영역을 Windows 내장 OCR(한국어)로 읽고 새로 뜬 줄에서 아이템을 찾음"""
import asyncio
import difflib
import re

from detect import grab, grab_window

_SPACE = re.compile(r"\s+")


def norm(s):
    return _SPACE.sub("", s or "")


def jamo(s):
    """한글을 자모로 풀기 (결/혈, 음/응처럼 받침·초성 하나만 잘못 읽은 걸 가깝게 보려고)"""
    out = []
    for ch in s or "":
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            out.append(chr(0x1100 + c // 588))
            out.append(chr(0x1161 + (c % 588) // 28))
            if c % 28:
                out.append(chr(0x11A7 + c % 28))
        else:
            out.append(ch)
    return "".join(out)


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

    def _prep(self, buf, w, h, scale, invert, color=None, tol=60, bright=185):
        if not self.pil:
            return buf, w, h
        from PIL import Image, ImageChops, ImageOps
        img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
        if color:
            img = color_mask(img, color, tol)       # 지정한 글자색만 검은 글씨로, 나머지는 흰 바탕
        elif bright:
            img = bright_mask(img, bright)          # 밝은(흰) 글씨만 검은 글씨로 — 거상 시스템 메시지용 기본값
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

    def read(self, rect, scale=3, invert=False, color=None, tol=60, bright=185, hwnd=None):
        if not self.ok:
            return None
        x, y, w, h = rect
        buf = grab_window(hwnd, x, y, w, h)               # 다른 창에 가려져도 그 거상 창 내용만
        if not buf:
            return None
        self.last_buf = (buf, w, h)                # 디버그 기록용 (캡처 원본)
        data, w2, h2 = self._prep(buf, w, h, scale, invert, color, tol, bright)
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


def bright_mask(img, th=185):
    """R·G·B 중 가장 어두운 값이 th 이상인(= 흰색에 가까운) 픽셀만 검정, 나머지 흰색"""
    from PIL import ImageChops
    r, g, b = img.split()
    m = ImageChops.darker(r, ImageChops.darker(g, b))
    return m.point(lambda v: 0 if v >= th else 255).convert("RGB")


def color_mask(img, color, tol=60):
    """RGB 이미지에서 color 와 비슷한(채널별 차이 < tol) 픽셀만 검정, 나머지 흰색 (numpy 없이 Pillow만)"""
    from PIL import Image, ImageChops
    diff = ImageChops.difference(img, Image.new("RGB", img.size, tuple(color)))
    r, g, b = diff.split()
    m = ImageChops.lighter(r, ImageChops.lighter(g, b))
    return m.point(lambda v: 0 if v < tol else 255).convert("RGB")


# ---------------------------------------------------------------- 새 줄 골라내기
class LineTracker:
    """채팅창은 새 줄이 아래에 붙고 위로 밀려 올라감.
    이전 화면과 겹치는 줄을 맞춰서 '같은 줄'을 추적하고, 한 줄이 연속 confirm 번 보였을 때 한 번만 센다.
    (OCR이 한 번 잘못 읽은 줄이나 깜빡 보인 효과 글씨를 세지 않기 위함)"""

    def __init__(self, threshold=0.75, confirm=2, key=None):
        self.th = threshold
        self.confirm = confirm
        self.key = key            # 줄 → 아이템 이름 (획득 줄이 아니면 None). 같은 줄인지 아이템으로 판단
        self.reset()

    def reset(self):
        self.prev = None
        self.pkeys = []
        self.counted = []
        self.seen = []

    def _same(self, pi, ci, cur, ckeys):
        """prev[pi] 와 cur[ci] 가 같은 줄인지.
        둘 다 획득 줄이면 '아이템이 같은지'로만 판단 — 글자 비교만 하면 앞뒤 문구가 같아서
        [사신의 조각(水)] 과 [사신의 조각(土)] 을 같은 줄로 보고 하나를 놓쳤음"""
        kp, kc = self.pkeys[pi], ckeys[ci]
        if kp and kc:
            return kp == kc
        return sim(self.prev[pi], cur[ci]) >= self.th

    def _carry(self, cur, ckeys):
        """cur 각 줄이 prev 의 몇 번째 줄과 같은 줄인지 (없으면 None)"""
        prev = self.prev
        n = len(prev)
        for m in range(n):                     # m = 위로 밀려난 줄 수 (적은 쪽부터)
            k = n - m
            if k > len(cur):
                continue
            if all(self._same(m + i, i, cur, ckeys) for i in range(k)):
                return [m + i if i < k else None for i in range(len(cur))]
        # 겹침을 못 찾음 → 줄마다 같은 줄을 하나씩 짝지음
        used, out = set(), []
        for ci, c in enumerate(cur):
            j = next((j for j in range(n) if j not in used and self._same(j, ci, cur, ckeys)), None)
            if j is not None:
                used.add(j)
            out.append(j)
        return out

    def feed(self, lines):
        cur = [norm(x) for x in lines if norm(x)]
        ckeys = [self._key(x) for x in cur]
        if self.prev is None:                  # 첫 화면은 이미 있던 메시지로 간주 (세지 않음)
            self.prev, self.pkeys = cur, ckeys
            self.counted, self.seen = [True] * len(cur), [self.confirm] * len(cur)
            return []
        links = self._carry(cur, ckeys) if self.prev else [None] * len(cur)
        counted, seen, out = [], [], []
        # 한 번만 보이고 다음 화면에서 사라진 획득 줄 (인식이 느려서 두 번째를 못 본 경우) → 아이템 이름이 확실하면 셈
        for j in range(len(self.prev)):
            if j not in links and not self.counted[j] and self.pkeys[j]:
                out.append(self.prev[j])
        for line, j in zip(cur, links):
            c = self.counted[j] if j is not None else False
            n = (self.seen[j] + 1) if j is not None else 1
            if not c and n >= self.confirm:
                out.append(line)
                c = True
            counted.append(c)
            seen.append(n)
        self.prev, self.pkeys, self.counted, self.seen = cur, ckeys, counted, seen
        return out

    def _key(self, line):
        if not self.key:
            return None
        try:
            r = self.key(line)
        except Exception:
            return None
        return r[0] if r else None


# ---------------------------------------------------------------- 아이템 찾기
QTY_RE = re.compile(r"(\d{1,5})개|[xX×](\d{1,5})")
# 거상 메시지: "[캐릭터]님이 [아이템이름] 1개를 획득하였습니다."  (공백 제거 후)
BRACKET_ITEM = re.compile(r"\[([^\[\]]{2,40})\](\d{1,5})개")
BRACKET_ITEM_BROKEN = re.compile(r"([^\[\]]{2,40})\](\d{1,5})개")     # 앞쪽 [ 를 못 읽은 경우
BRACKET_ITEM_OPEN = re.compile(r"[\]」][^\[\]]{0,4}\[([^\[\]」]{2,40}?)(\d{1,5})개")  # 뒤쪽 ] 를 못 읽은 경우
HANGUL = re.compile(r"[가-힣]")
CLEAN_NAME = re.compile(r"[가-힣0-9()水火雷風土强國<>·\- ]{2,24}")   # 새 아이템으로 받아줄 만한 깨끗한 이름
NAME_RE = re.compile(r"\[?([^\[\]]{2,30}?)\]?(?:을|를|이|가)?(?:\((?:을|를|이|가)\))?(?:획득|얻)")


class LootParser:
    def __init__(self, db, keywords=("획득", "얻었", "얻음"), cutoff=0.65):
        self.db = db
        self.keywords = [norm(k) for k in keywords if norm(k)]
        self.cutoff = cutoff
        self._cache_key = None

    def _bracket(self, line, m, broken=False):
        """[아이템] N개 형식에서 이름을 떼어 시세표와 맞춤"""
        raw, qty = m.group(1).strip("[]()<>「」'\":·.-_ "), int(m.group(2))
        mp, names = self._names()
        no_trade = "거래불가" in raw
        for c in (raw, raw + ")"):                       # 끝 괄호를 잘라낸 경우까지
            if c in mp:
                return (mp[c], qty, True), f"[{raw}] 시세표와 일치"
        base = re.sub(r"\(?거래불가\)?", "", raw)
        if base and base in mp and not no_trade:
            return (mp[base], qty, True), f"[{raw}] → {mp[base]}"
        if no_trade and base:                             # (거래불가) 아이템: 시세표에 '…(거래불가)' 가 따로 있으면 그 값
            want = base + "(거래불가)"
            if want in mp:
                return (mp[want], qty, True), f"[{raw}] → {mp[want]}"
            close = difflib.get_close_matches(want, [n for n in names if "거래불가" in n], n=1, cutoff=0.75)
            if close:
                return (mp[close[0]], qty, True), f"[{raw}] 비슷한 이름 → {mp[close[0]]} (유사도 {sim(want, close[0]):.2f})"
            # 원래 아이템이 시세표에 있으면 '원래이름(거래불가)' 로, 단가는 원래 아이템의 상재가
            plain = [n for n in names if "거래불가" not in n]
            bmatch = base if base in mp else (difflib.get_close_matches(base, plain, n=1, cutoff=0.86) or [None])[0]
            if bmatch:
                bname = mp[bmatch]
                return (bname + "(거래불가)", qty, False, "base=" + bname), \
                    f"[{raw}] 거래불가 → {bname} 의 상재가로 기록"
        close = difflib.get_close_matches(raw, names, n=1, cutoff=0.6)
        if close and not no_trade:
            return (mp[close[0]], qty, True), f"[{raw}] 비슷한 이름 → {mp[close[0]]} (유사도 {sim(raw, close[0]):.2f})"
        jm = self._jamo_match(raw) if not no_trade else None
        if jm:
            return (mp[jm[0]], qty, True), f"[{raw}] 비슷한 이름 → {mp[jm[0]]} (자모 유사도 {jm[1]:.2f})"
        if broken and len(HANGUL.findall(raw)) < 3:
            return None, f"이름이 깨져서 판단 보류 '{raw}'"
        hangul_ratio = len(HANGUL.findall(raw)) / max(1, len(raw))
        # 시세표(거니버스·거타 아이템 목록)에 없는 이름 = 없는 아이템(글자 인식 오류) → 넣지 않음
        return None, f"[{raw}] 시세표에 없는 아이템이라 무시 (글자 인식 오류로 보임)"

    def _jamo_match(self, raw, cutoff=0.78, margin=0.05):
        """자모 단위로 가장 비슷한 이름 (예: 결음조도 → 혈응조도 0.80, 수정구을 → 수정구슬 0.90).
        1등이 cutoff 이상이고 2등보다 margin 이상 높을 때만 → (이름, 유사도)"""
        mp, names = self._names()
        if not hasattr(self, "_jamo") or self._jamo[0] != self._cache_key:
            self._jamo = (self._cache_key, {n: jamo(n) for n in names})
        jr = jamo(norm(raw))
        if len(jr) < 4:
            return None
        sc = sorted(((difflib.SequenceMatcher(None, jr, jn).ratio(), n) for n, jn in self._jamo[1].items()
                     if abs(len(n) - len(raw)) <= 2), reverse=True)[:2]
        if not sc or sc[0][0] < cutoff:
            return None
        if len(sc) > 1 and sc[0][0] - sc[1][0] < margin:
            return None
        return sc[0][1], sc[0][0]

    def _names(self):
        key = len(self.db.items)
        if key != self._cache_key:
            # 인식 중에 자동으로 들어간 '단가 없는 이름'(오인식 찌꺼기일 수 있음)은 맞출 대상에서 뺌
            self._map = {norm(n): n for n, v in self.db.items.items()
                         if not (v.get("kind") == "직접입력" and not v.get("price") and not v.get("user"))}
            self._sorted = sorted(self._map, key=len, reverse=True)
            self._cache_key = key
        return self._map, self._sorted

    def parse(self, line):
        """line(공백 제거됨) → (아이템명, 수량, 등록여부) 또는 None"""
        return self.explain(line)[0]

    def explain(self, line):
        """거상은 한 줄에 아이템을 1개씩만 얻음 → 수량은 항상 1 (글자 인식이 '11개'처럼 잘못 읽어도)"""
        r, why = self._explain(line)
        if r and r[1] != 1:
            why += f"  (수량 '{r[1]}'로 읽혔지만 1개로 셈)"
            r = (r[0], 1) + tuple(r[2:])
        return r, why

    def _explain(self, line):
        """(결과, 이유) — 디버그 기록에 '왜 넣었는지/안 넣었는지'를 남기기 위함
        결과 = (아이템명, 수량, 시세표에 있음 여부[, 새 아이템 구분])"""
        bm = BRACKET_ITEM.search(line)
        has_kw = (not self.keywords) or any(k in line for k in self.keywords)
        if bm or (has_kw and BRACKET_ITEM_BROKEN.search(line)):
            return self._bracket(line, bm or BRACKET_ITEM_BROKEN.search(line), broken=not bm)
        om = BRACKET_ITEM_OPEN.search(line) if has_kw else None
        if om:
            return self._bracket(line, om, broken=True)
        if not has_kw:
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
        jm = self._jamo_match(chunk)
        if jm:
            return (mp[jm[0]], qty, True), f"비슷한 이름 '{chunk}' → {mp[jm[0]]} (자모 유사도 {jm[1]:.2f})"
        best = difflib.get_close_matches(chunk, names, n=1, cutoff=0.0)
        hint = f", 가장 비슷한 이름 {mp[best[0]]} ({sim(chunk, best[0]):.2f})" if best else ""
        # 3) 시세표에 없는 이름은 넣지 않음 (없는 아이템)
        return None, f"이름을 못 찾음 '{chunk}'{hint}"


CHAR_RE = re.compile(r"^\W*([^\[\]」」\s]{1,14})[\]」]")


def char_of(line):
    """'[문디_]님이 …' 에서 캐릭터 이름 (없으면 '')"""
    m = CHAR_RE.search(line or "")
    return m.group(1) if m else ""


class CrossDedup:
    """여러 클라가 같은 획득 메시지를 보는 경우(파티원 메시지, 겹친 창) 한 번만 세기.
    같은 클라 안에서 같은 메시지가 여러 줄이면 그만큼 셈 (클라별 개수 중 가장 큰 값만큼)"""

    def __init__(self, window=8.0):
        self.window = window
        self.events = []        # (시각, 클라, 캐릭터, 아이템, 수량, 셌는지)

    def allow(self, client, char, item, qty, now):
        self.events = [e for e in self.events if now - e[0] <= self.window]

        # 캐릭터 이름은 글자 인식이 자주 깨져서(밤타저→밤E및) 비교하지 않음. 같은 클라 안의 개수로 여러 개를 구분
        same = [e for e in self.events if e[3] == item and e[4] == qty]
        mine = sum(1 for e in same if e[1] == client) + 1
        counted = sum(1 for e in same if e[5])
        ok = mine > counted
        self.events.append((now, client, char, item, qty, ok))
        return ok
