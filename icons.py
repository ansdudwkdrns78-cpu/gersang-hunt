"""전리품 그림 인식: 화면 위쪽 가운데에 뜨는 '획득 아이템 칸'의 그림을 아이템 그림과 비교해서 이름을 찾음.

칸 모양 (1024x768 기준): 금빛 테두리 네모 약 84x84, 칸 사이 간격 약 9, 여러 개면 가운데 정렬로 옆으로 늘어남.
테두리 안쪽 가운데에 아이템 그림(약 56x56)이 들어 있음.
아이템 그림 = 거타 그림 저장소(geota.s3…/item/<이름>.jpg|png)의 56x56 그림 (검은 바탕)."""
import json
import os
import re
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


PITCH = 93                                        # 칸 사이 간격 (1024x768 기준)


def _frame_np():
    import numpy as np
    S, _, _ = _frame_tpl()
    if not hasattr(_frame_np, "c"):
        import sys
        from PIL import Image
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        F = np.asarray(Image.open(os.path.join(base, "slot_frame.png")).convert("RGB"), dtype=np.float32)
        M = np.zeros((S, S), bool)
        M[:9] = M[-9:] = True
        M[:, :9] = M[:, -9:] = True
        _frame_np.c = (S, M, F[M])
    return _frame_np.c


def _frame_score(a, x, y, rx=2, ry=2):
    """(x, y) 근처에서 칸 테두리와 가장 잘 맞는 곳 → (점수, x, y). 점수 = 테두리 픽셀 차이의 중앙값
    (피해 숫자 등이 테두리 일부를 가려도 영향이 적음)"""
    import numpy as np
    S, M, Fm = _frame_np()
    H, W = a.shape[:2]
    best = (999.0, x, y)
    for dy in range(-ry, ry + 1):
        for dx in range(-rx, rx + 1):
            X, Y = x + dx, y + dy
            if X < 0 or Y < 0 or X + S > W or Y + S > H:
                continue
            v = float(np.median(np.abs(a[Y:Y + S, X:X + S][M] - Fm).mean(axis=1)))
            if v < best[0]:
                best = (v, X, Y)
    return best


def find_slots(img, cx=None, strong=22, anchor_max=20, near_max=35):
    """그림(영역 캡처)에서 획득 아이템 칸을 찾아 [(x, y, 크기)] (아이템 그림 부분, 영역 기준 좌표).
    1) 칸 테두리 그림과 가장 비슷한 곳 하나(기준 칸)를 찾고
    2) 같은 줄에서 칸 간격(93)마다 양옆을 확인 (숫자에 일부 가려져도 인정)
    3) 칸 줄은 거상 화면 가운데 정렬이라, cx(영역 안의 화면 가운데)에 가장 맞는 묶음만 칸으로 인정"""
    from PIL import ImageChops, ImageStat
    import numpy as np
    S, F, M = _frame_tpl()
    h = 2
    small = img.resize((img.width // h, img.height // h))
    W, H = small.size
    s = S // h
    if W < s or H < s:
        return []
    best = (999, 0, 0)
    for y in range(0, H - s + 1):
        for x in range(0, W - s + 1):
            c = small.crop((x, y, x + s, y + s))
            v = sum(ImageStat.Stat(ImageChops.difference(c, F), M).mean) / 3
            if v < best[0]:
                best = (v, x * h, y * h)
    if best[0] > strong:
        return []
    a = np.asarray(img, dtype=np.float32)
    sc, ax, ay = _frame_score(a, best[1], best[2], 3, 3)
    if sc > anchor_max:
        return []
    chain = [(ax, sc)]
    for step in (PITCH, -PITCH):                       # 오른쪽, 왼쪽으로 칸 간격마다 확인
        x = ax
        while True:
            v, X, _ = _frame_score(a, x + step, ay, 4, 1)
            if v > near_max:
                break
            chain.append((X, v))
            x = X
    chain.sort()
    xs = [x for x, _ in chain]
    k0 = xs.index(ax)
    if cx is not None:                                 # 가운데 정렬에 맞는 묶음 고르기
        opts = [(abs((xs[i] + xs[j]) / 2 + S / 2 - cx), -(j - i), i, j)
                for i in range(0, k0 + 1) for j in range(k0, len(xs))]
        _, _, i, j = min(opts)
        xs = xs[i:j + 1]
    off = (S - ICON) // 2
    return [(x + off, ay + off, ICON) for x in xs]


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
        self.use_learned = True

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

    # ── 게임 화면에서 배운 그림 (거타 그림보다 우선) ──
    def _lpath(self, name):
        safe = "".join(c if c not in '\\/:*?"<>|' else "_" for c in name)
        return os.path.join(self.folder + "_learned", safe + ".png")

    def learned(self, name):
        return os.path.exists(self._lpath(name))

    def learn(self, name, crop):
        """칸 그림(crop)을 이 아이템의 그림으로 저장. 이미 배운 아이템이면 그대로 둠 → 새로 배웠으면 True"""
        import numpy as np
        from PIL import Image
        if not name or crop is None or self.learned(name):
            return False
        try:
            os.makedirs(self.folder + "_learned", exist_ok=True)
            a = np.asarray(crop.convert("RGB").resize((ICON, ICON), Image.BOX)).copy()
            lum = a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114
            a[lum < 45] = 0                                 # 칸 바닥은 검은색으로 (비교 방식과 같게)
            Image.fromarray(a).save(self._lpath(name))
            t = _tpl(self._lpath(name))
            if t is None:
                return False
            with self.lock:
                self.templates[name] = t
                self._arr = None
            return True
        except Exception:
            return False

    def _best_path(self, n):
        lp = self._lpath(n)
        return lp if (self.use_learned and os.path.exists(lp)) else self._path(n)

    def validate_learned(self, names, log=None):
        """배운 그림 점검: 배운 그림을 거타 그림 전체와 비교해서, 다른 아이템 그림과 확실히 같으면 잘못 배운 것 → 지움.
        (예: 혈응조도 칸을 '연못거북의 등껍질'로 배운 경우) → 지운 이름 목록"""
        from PIL import Image
        lf = self.folder + "_learned"
        if not os.path.isdir(lf):
            return []
        g = IconDB(self.folder)
        g.use_learned = False
        if not g.load(names):
            return []
        bad = []
        for f in os.listdir(lf):
            if not f.endswith(".png"):
                continue
            name = f[:-4]
            try:
                im = Image.open(os.path.join(lf, f)).convert("RGB").resize((ICON, ICON))
                pad = Image.new("RGB", (ICON + 16, ICON + 16))
                pad.paste(im, (8, 8))
                best, diff, gap, alts = g.match_at(pad, 8, 8, ICON)
            except Exception:
                continue
            same = {re.sub(r"\(거래불가\)", "", a).replace(" ", "") for a in (alts or [best or ""])}
            mine = re.sub(r"\(거래불가\)", "", name).replace(" ", "")
            if best and mine not in same and diff <= 65 and gap >= 7:
                try:
                    os.remove(os.path.join(lf, f))
                    bad.append((name, best))
                except OSError:
                    pass
        if log and bad:
            log("잘못 배운 그림 지움: " + ", ".join(f"{a}(실제는 {b})" for a, b in bad))
        return bad

    def _add(self, n):
        t = _tpl(self._best_path(n))
        if t is not None:
            with self.lock:
                self.templates[n] = t
                self._arr = None

    def load(self, names):
        t = {}
        names = list(names)
        try:                                            # 배운 그림은 시세표 이름 목록에 없어도 불러옴
            for f in os.listdir(self.folder + "_learned"):
                if f.endswith(".png") and f[:-4] not in names:
                    names.append(f[:-4])
        except OSError:
            pass
        for n in names:
            p = self._best_path(n)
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

    def match_at(self, img, x, y, sz, top=60):
        """칸 위치(x, y, 크기)의 그림을 모든 아이템 그림과 비교 → (이름, 차이, 2등과의 차이, 그림이 같은 이름들).
        28칸 크기로 줄인 뒤 ±4칸씩 옮겨 가며 가장 잘 맞는 위치에서 비교 (그림이 칸 가운데에서 벗어나도 찾음).
        칸 안의 어두운 바닥은 검은색으로 보고 비교 (거타 그림도 배경이 검은색)"""
        import numpy as np
        from PIL import Image
        names, T = self._array()
        if T is None:
            return None, 999, 0, []
        R = 4
        m = sz * R / 28
        ph = max(1, round(sz / 56))                      # 28칸으로 줄일 때 1칸 = 원래 2픽셀 → 1픽셀 어긋난 것도 따로 비교

        def prep(ox, oy):
            box = (round(x - m) + ox, round(y - m) + oy, round(x + sz + m) + ox, round(y + sz + m) + oy)
            reg = Image.new("RGB", (box[2] - box[0], box[3] - box[1]))
            reg.paste(img.crop((max(0, box[0]), max(0, box[1]), min(img.width, box[2]), min(img.height, box[3]))),
                      (max(0, -box[0]), max(0, -box[1])))
            c = np.asarray(reg.resize((28 + 2 * R, 28 + 2 * R), Image.BOX), dtype=np.float32)
            lum = c[..., 0] * 0.299 + c[..., 1] * 0.587 + c[..., 2] * 0.114
            c[lum < 45] = 0
            return c

        c = prep(0, 0)
        key = (c[::3, ::3] // 24).astype(np.uint8).tobytes()
        hit = self._cache.get(key) if hasattr(self, "_cache") else None
        if hit and hit[0] is T:
            return hit[1]

        def quick(cs, shifts):
            """빠른 1차 비교 (전체 색 차이만) → 후보 고르기용"""
            best = np.full(len(T), 1e9, dtype=np.float32)
            for cc in cs:
                for dy, dx in shifts:
                    win = cc[R + dy:R + dy + 28, R + dx:R + dx + 28]
                    np.minimum(best, np.abs(T - win).mean(axis=(1, 2, 3)), out=best)
            return best

        def diff(cs, idx, shifts):
            """전체 색 차이 + 칸에 보이는 물체 부분의 색 차이.
            물체 부분 차이를 더해서, 어두운 그림(검은 안대 등)이 아무 칸과나 비슷하게 나오는 것을 막음"""
            sub = T if idx is None else T[idx]
            best = np.full(len(sub), 1e9, dtype=np.float32)
            for cc in cs:
                for dy, dx in shifts:
                    win = cc[R + dy:R + dy + 28, R + dx:R + dx + 28]
                    cb = win.sum(axis=2) > 0
                    d = np.abs(sub - win)
                    v = d.mean(axis=(1, 2, 3))
                    n = int(cb.sum())
                    if n:
                        v = v + d[:, cb, :].sum(axis=(1, 2)) / (3 * n)
                    np.minimum(best, v, out=best)
            return best

        # 1차 후보: 같은 비교 방식(전체+물체 부분)으로 2칸 간격 위치만 → 어두운 칸에서 정답이 1차에서 빠지는 일 방지
        coarse = diff([c], None, [(dy, dx) for dy in range(-R, R + 1, 2) for dx in range(-R, R + 1, 2)])
        idx = np.argsort(coarse)[:top]
        cs = [c, prep(ph, 0), prep(0, ph), prep(ph, ph)]
        fine = diff(cs, idx, [(dy, dx) for dy in range(-R, R + 1) for dx in range(-R, R + 1)])
        order = np.argsort(fine)
        b = float(fine[order[0]])
        t0 = T[idx[order[0]]]
        alts, g = [names[idx[order[0]]]], 999.0
        for o in order[1:]:                              # 그림이 똑같은 아이템(낡은~, 거래불가 등)은 따로 모아 둠
            if float(fine[o]) - b < 12 and float(np.abs(T[idx[o]] - t0).mean()) < 5:
                alts.append(names[idx[o]])
                continue
            g = float(fine[o]) - b
            break
        res = (alts[0], b, g, alts)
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
    """획득 칸 줄 추적. 칸 줄은 새 아이템이 오른쪽에 붙고 오래된 것이 왼쪽부터 사라짐.
    지금 보이는 줄(왼→오, 모르는 칸은 None)과 지금까지 본 줄의 끝부분을 맞춰 보고, 뒤에 새로 붙은 것만 셈.
    한 번만 보여도 바로 셈 (칸이 1~2초만 떠 있어서). 칸이 5초 넘게 안 보이면 줄이 끝난 것으로 봄"""

    GAP = 5.0            # 칸이 이 시간(초) 넘게 안 보이면 줄이 끝난 것으로 봄 (잠깐 가려진 건 같은 줄)

    def __init__(self):
        self.seen = []
        self.empty = 0
        self.last = 0.0
        self.add_from = 0

    @staticmethod
    def _eq(a, b):
        return a is None or b is None or a == b

    def feed(self, names, base=False, now=None):
        import time as _t
        now = _t.monotonic() if now is None else now
        if not names:
            if now - self.last >= self.GAP:
                self.seen = []
            return []
        if now - self.last >= self.GAP:
            self.seen = []
        self.last = now
        if base or not self.seen:
            if base:
                self.seen = list(names)
                return []
        n = len(names)
        # 보이는 줄 전체가 이미 본 줄 안에 있으면 새것 없음 (가운데 칸을 놓친 경우 등)
        for j in range(0, len(self.seen) - n + 1):
            if all(self._eq(names[t], self.seen[j + t]) for t in range(n)):
                return []
        k = 0
        for kk in range(min(n, len(self.seen)), 0, -1):
            if all(self._eq(names[t], self.seen[len(self.seen) - kk + t]) for t in range(kk)):
                k = kk
                break
        add = names[k:]
        self.add_from = k
        if None in add:                                  # 확실하지 않은 칸부터 뒤는 다음 화면에서 다시
            add = add[:add.index(None)]
        self.seen = (self.seen + add)[-12:]
        return add


def find_tooltip_icon(img):
    """거상 아이템 설명창(가방에서 마우스를 올리면 뜨는 창)의 아이템 그림 칸 찾기 → (x, y, 크기) 또는 None.
    설명창의 그림 칸은 회색(127~132) 두 줄짜리 정사각형 테두리 (1024x768 기준 바깥 약 61~63px).
    아이템 그림이 테두리 일부를 덮는 경우가 많아서, 네 변 중 두 변 이상이 뚜렷하고 네 변 합계가 충분하면 인정"""
    import numpy as np
    a = np.asarray(img.convert("RGB"), dtype=np.int16)
    H, W = a.shape[:2]
    mx, mn = a.max(axis=2), a.min(axis=2)
    g = ((abs(a[..., 0] - 130) < 16) & (mx - mn < 8)).astype(np.int32)
    if g.sum() < 60:
        return None
    rc = np.zeros((H, W + 1), np.int32)
    rc[:, 1:] = np.cumsum(g, axis=1)
    cc = np.zeros((H + 1, W), np.int32)
    cc[1:, :] = np.cumsum(g, axis=0)
    best = None
    for L in range(56, 71):
        if L + 2 > H or L + 2 > W:
            break
        hl = (rc[:, L:] - rc[:, :-L]) / L                  # hl[y, x] = 가로줄 y 의 x~x+L 회색 비율
        vl = (cc[L:, :] - cc[:-L, :]) / L                  # vl[y, x] = 세로줄 x 의 y~y+L 회색 비율
        hh = np.maximum(hl[:-1], hl[1:])                   # 두 줄 두께
        vv = np.maximum(vl[:, :-1], vl[:, 1:])
        ny, nx = H - L - 1, W - L - 1
        if ny <= 0 or nx <= 0:
            continue
        top = hh[:ny, :nx]
        bot = hh[L - 2:L - 2 + ny, :nx]
        left = vv[:ny, :nx]
        right = vv[:ny, L - 2:L - 2 + nx]
        tot = top + bot + left + right
        strong = (top > 0.7).astype(np.int8) + (bot > 0.7) + (left > 0.7) + (right > 0.7)
        ok = (tot >= 2.5) & (strong >= 2)
        if not ok.any():
            continue
        t = np.where(ok, tot, 0)
        k = int(np.argmax(t))
        y, x = divmod(k, nx)
        if best is None or t[y, x] > best[0] + 0.05:
            best = (float(t[y, x]), x, y, L)
    if not best:
        return None
    _, x0, y, L = best
    size = round(L * 56 / 63)
    off = (L - size) // 2
    return (x0 + off, y + off, size)
