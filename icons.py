"""전리품 그림 인식: 화면 위쪽 가운데에 뜨는 '획득 아이템 칸'의 그림을 아이템 그림과 비교해서 이름을 찾음.

칸 모양 (1024x768 기준): 금빛 테두리 네모 약 84x84, 칸 사이 간격 약 9, 여러 개면 가운데 정렬로 옆으로 늘어남.
테두리 안쪽 가운데에 아이템 그림(약 56x56)이 들어 있음.
아이템 그림 = 거타 그림 저장소(geota.s3…/item/<이름>.jpg|png)의 56x56 그림 (검은 바탕)."""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ICON = 56            # 원본 아이템 그림 크기
SLOT = 84            # 칸 테두리 크기 (1024x768 기준)
S3 = "https://geota.s3.ap-northeast-2.amazonaws.com/item/"


_FRAME = None


def _frame_tpl():
    """칸 테두리 그림(1024x768 기준 86x86, slot_frame.png)과 테두리 부분 마스크 (반 크기로 비교)"""
    global _FRAME
    if _FRAME is None:
        import sys
        from PIL import Image, ImageDraw
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        f = Image.open(os.path.join(base, "slot_frame.png")).convert("RGB")
        s = f.width
        m = Image.new("L", (s, s), 0)
        d = ImageDraw.Draw(m)
        d.rectangle([0, 0, s - 1, s - 1], fill=255)
        d.rectangle([9, 9, s - 10, s - 10], fill=0)
        _FRAME = (s, f.resize((s // 2, s // 2)), m.resize((s // 2, s // 2)).point(lambda v: 255 if v > 128 else 0))
    return _FRAME


def find_slots(img, strong=22, weak=24):
    """그림(영역 캡처)에서 획득 아이템 칸을 찾아 [(x, y, 크기)] (아이템 그림 부분, 영역 기준 좌표).
    칸 테두리 그림과 비교 → 테두리 모양이 거의 같은 곳만 칸으로 인정 (바닥 무늬·불빛에 안 속게)"""
    from PIL import ImageChops, ImageStat
    S, F, M = _frame_tpl()
    h = 2
    small = img.resize((img.width // h, img.height // h))
    W, H = small.size
    s = S // h
    if W < s or H < s:
        return []
    res = []
    for y in range(0, H - s + 1):
        for x in range(0, W - s + 1):
            c = small.crop((x, y, x + s, y + s))
            res.append((sum(ImageStat.Stat(ImageChops.difference(c, F), M).mean) / 3, x * h, y * h))
    res.sort()
    if not res or res[0][0] > strong:
        return []
    top_y = res[0][2]
    picks = []
    for sc, x, y in res:
        if sc > weak:
            break
        if abs(y - top_y) > 6 or (sc > strong and abs(y - top_y) > 2):
            continue                                   # 칸은 모두 같은 줄에 뜸
        if all(abs(x - px) > S * 0.7 for _, px, _ in picks):
            picks.append((sc, x, y))
    off = (S - ICON) // 2
    out = []
    for sc, x, y in sorted(picks, key=lambda p: p[1]):
        x0, y0 = x + off, y + off
        if x0 + ICON <= img.width and y0 + ICON <= img.height:
            out.append((x0, y0, ICON))
    return out


def occupied(crop):
    """칸 안에 그림이 있는지 (거의 까만 칸 = 빈 칸)"""
    from PIL import ImageStat
    st = ImageStat.Stat(crop.convert("L"))
    return st.mean[0] > 12 and st.stddev[0] > 12


class IconDB:
    """아이템 그림 모음. 처음엔 거타 그림 저장소에서 받아 icons/ 폴더에 보관 (한 번만)"""

    def __init__(self, folder, url_map=None):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self.url_map = url_map or {}           # {이름: 그림 주소} (없으면 이름으로 주소를 만듦)
        self.templates = {}                    # {이름: (그림 28x28, 마스크)}
        self.lock = threading.Lock()
        self.missing = set()
        self.progress = (0, 0)

    def _path(self, name):
        safe = "".join(c if c not in '\\/:*?"<>|' else "_" for c in name)
        return os.path.join(self.folder, safe + ".png")

    def _urls(self, name):
        """거타 그림 파일 이름은 띄어쓰기·괄호·확장자가 제각각이라 몇 가지를 차례로 시도"""
        if self.url_map.get(name):
            yield self.url_map[name]
        bases = [name, name.replace(" ", ""), name.replace("(", " (", 1), name.replace("<", "[").replace(">", "]")]
        seen = set()
        for b in bases:
            for ext in ("jpg", "png", "webp"):
                for q in (urllib.parse.quote(b), urllib.parse.quote_plus(b)):
                    u = S3 + q + "." + ext
                    if u not in seen:
                        seen.add(u)
                        yield u

    def download(self, names, pause=0.03, stop=None, log=None, workers=4):
        """없는 그림만 받기 (거타 그림 저장소, 4개씩 동시에). 받는 대로 바로 비교 대상에 추가"""
        from PIL import Image
        import io
        from concurrent.futures import ThreadPoolExecutor
        todo = [n for n in names if not os.path.exists(self._path(n)) and n not in self.missing]
        done = [0, 0, 0]                          # 처리, 성공, 실패
        first_err = []

        def one(n):
            if stop and stop():
                return
            ok = False
            for u in self._urls(n):
                try:
                    req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 GersangHunt"})
                    with urllib.request.urlopen(req, timeout=10) as r:
                        data = r.read()
                    _on_black(Image.open(io.BytesIO(data))).resize((ICON, ICON), Image.BOX).save(self._path(n))
                    self._add(n)
                    ok = True
                    break
                except urllib.error.HTTPError as ex:
                    if ex.code not in (403, 404) and not first_err:
                        first_err.append(f"{n}: HTTP {ex.code}")
                    continue
                except Exception as ex:
                    if not first_err:
                        first_err.append(f"{n}: {ex}")
                    continue
            with self.lock:
                done[0] += 1
                done[1 if ok else 2] += 1
                self.progress = (done[0], len(todo))
            if not ok:
                self.missing.add(n)
            if log and done[0] % 200 == 0:
                log(f"아이템 그림 받는 중 {done[0]}/{len(todo)} (성공 {done[1]}, 없음 {done[2]})")
            time.sleep(pause)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(one, todo))
        if log:
            log(f"아이템 그림 받기 끝: 새로 {done[1]}개, 못 찾음 {done[2]}개"
                + (f" · 첫 오류 {first_err[0]}" if first_err else ""))
        return done

    def _add(self, n):
        t = _tpl(self._path(n))
        if t is not None:
            with self.lock:
                self.templates[n] = t
                self._arr = None

    def load(self, names):
        t = {}
        for n in names:
            p = self._path(n)
            if os.path.exists(p):
                a = _tpl(p)
                if a is not None:
                    t[n] = a
        with self.lock:
            self.templates = t
            self._arr = None
        return len(t)

    def _array(self):
        import numpy as np
        with self.lock:
            if getattr(self, "_arr", None) is None:
                names = list(self.templates)
                self._arr = (names, np.stack([self.templates[n] for n in names]) if names else None)
            return self._arr

    def match_at(self, img, x, y, sz, top=30):
        """칸 위치(x, y, 크기)의 그림을 모든 아이템 그림과 비교 → (이름, 차이, 2등과의 차이).
        28칸 크기로 줄인 뒤 ±4칸씩 옮겨 가며 가장 잘 맞는 위치에서 비교 (그림이 칸 가운데에서 벗어나도 찾음).
        칸 안의 어두운 바닥은 검은색으로 보고 비교 (거타 그림도 배경이 검은색)"""
        import numpy as np
        from PIL import Image
        names, T = self._array()
        if T is None:
            return None, 999, 0
        R = 4
        m = sz * R / 28
        box = (round(x - m), round(y - m), round(x + sz + m), round(y + sz + m))
        reg = Image.new("RGB", (box[2] - box[0], box[3] - box[1]))
        reg.paste(img.crop((max(0, box[0]), max(0, box[1]), min(img.width, box[2]), min(img.height, box[3]))),
                  (max(0, -box[0]), max(0, -box[1])))
        c = np.asarray(reg.resize((28 + 2 * R, 28 + 2 * R), Image.BOX), dtype=np.float32)
        lum = c[..., 0] * 0.299 + c[..., 1] * 0.587 + c[..., 2] * 0.114
        c[lum < 45] = 0
        key = (c[::3, ::3] // 24).astype(np.uint8).tobytes()
        hit = self._cache.get(key) if hasattr(self, "_cache") else None
        if hit and hit[0] is T:
            return hit[1]

        def diff(idx, shifts):
            sub = T if idx is None else T[idx]
            best = np.full(len(sub), 1e9, dtype=np.float32)
            for dy, dx in shifts:
                win = c[R + dy:R + dy + 28, R + dx:R + dx + 28]
                np.minimum(best, np.abs(sub - win).mean(axis=(1, 2, 3)), out=best)
            return best

        coarse = diff(None, [(dy, dx) for dy in range(-R, R + 1, 2) for dx in range(-R, R + 1, 2)])
        idx = np.argsort(coarse)[:top]
        fine = diff(idx, [(dy, dx) for dy in range(-R, R + 1) for dx in range(-R, R + 1)])
        order = np.argsort(fine)
        b = float(fine[order[0]])
        g = float(fine[order[1]] - b) if len(order) > 1 else 999.0
        res = (names[idx[order[0]]], b, g)
        if not hasattr(self, "_cache") or len(self._cache) > 300:
            self._cache = {}
        self._cache[key] = (T, res)
        return res


def _on_black(im):
    """투명한 부분은 검은색으로 (거상 칸 바닥도 검은색에 가까움)"""
    from PIL import Image
    im = im.convert("RGBA")
    bg = Image.new("RGB", im.size, (0, 0, 0))
    bg.paste(im, mask=im.split()[3])
    return bg


def _tpl(path):
    """그림 파일 → 28x28 숫자 배열 (비교용)"""
    import numpy as np
    from PIL import Image
    try:
        im = Image.open(path).convert("RGB").resize((28, 28), Image.BOX)
        a = np.asarray(im, dtype=np.float32)
        lum = a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114
        if (lum > 22).sum() < 15:
            return None
        return a
    except Exception:
        return None


class SlotTracker:
    """칸에 보이는 아이템 이름 모음이 늘어난 만큼만 새 획득으로 셈 (2번 연속 보였을 때 확정)"""

    def __init__(self):
        self.prev = {}
        self.pending = {}

    @staticmethod
    def _count(names):
        c = {}
        for n in names:
            c[n] = c.get(n, 0) + 1
        return c

    def feed(self, names):
        cur = self._count(names)
        new = []
        for n, k in cur.items():
            if k > self.prev.get(n, 0):
                if self.pending.get(n, 0) >= k:          # 지난 화면에도 이만큼 있었음 → 확정
                    new += [n] * (k - self.prev.get(n, 0))
                    self.prev[n] = k
        # 사라진 칸은 줄여 둠 (다음에 다시 뜨면 새로 셈)
        for n in list(self.prev):
            if cur.get(n, 0) < self.prev[n]:
                self.prev[n] = cur.get(n, 0)
        self.pending = cur
        return new
