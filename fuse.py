"""글자 인식 + 그림 인식 결과 합치기

- 같은 획득을 글자와 그림이 둘 다 보면 1개로 셈 (잠깐 기다렸다가 짝을 맞춤)
- 한쪽만 보면 그쪽으로 셈 (글자만 본 경우는 이름이 충분히 확실할 때만)
- 글자가 확실하고 그림이 약하면 그 칸 그림을 '배운 그림'으로 저장하라고 알려 줌
"""
import re


def base_name(n):
    """비교용 이름: 띄어쓰기·(거래불가) 무시"""
    return re.sub(r"\(거래불가\)", "", (n or "")).replace(" ", "")


def text_conf(why):
    """글자 인식 설명 문구 → 확실한 정도 (1.0 = 이름 그대로 일치)"""
    m = re.search(r"유사도 ([0-9.]+)", why or "")
    return float(m.group(1)) if m else 1.0


class LootFuser:
    IMG_SURE = 40.0          # 그림 차이가 이보다 작으면 그림을 믿음

    def __init__(self, hold_img=2.5, hold_txt=3.0, window=4.0, text_min=0.75):
        self.hold_img = hold_img
        self.hold_txt = hold_txt
        self.window = window
        self.text_min = text_min
        self.ev = []                 # dict(t, src, name, diff/conf, crop, done)
        self.frame = None            # (t, [(이름 또는 None, crop)]) 마지막 그림 화면

    def add_image(self, t, name, diff, crop=None, alts=None):
        e = {"t": t, "src": "img", "name": name, "diff": diff, "crop": crop, "done": False,
             "alts": {base_name(a) for a in (alts or [name])}}
        self.ev.append(e)
        return self._pair_same(e)

    def add_text(self, t, name, conf, line=""):
        self._seq = getattr(self, "_seq", 0) + 1
        e = {"t": t, "src": "txt", "name": name, "conf": conf, "line": line, "done": False, "seq": self._seq}
        self.ev.append(e)
        return self._pair_same(e)

    def note_unparsed(self, t):
        """획득 문구인데 아이템 이름을 못 읽은 줄 → 그 무렵엔 그림을 배우지 않음"""
        self.unparsed = [u for u in getattr(self, "unparsed", []) if t - u <= 10] + [t]

    def set_frame(self, t, slots):
        self.frame = (t, slots)
        self.frames = [f for f in getattr(self, "frames", []) if t - f[0] <= 6] + [(t, slots)]

    def _open(self, src, t):
        return [e for e in self.ev if e["src"] == src and not e["done"] and abs(e["t"] - t) <= self.window]

    def _pair_same(self, e):
        """반대쪽에 같은 이름이 기다리고 있으면 바로 짝 → [(이름, 출처, 배울것)]"""
        other = "txt" if e["src"] == "img" else "img"
        for o in self._open(other, e["t"]):
            img_, txt_ = (e, o) if e["src"] == "img" else (o, e)
            if base_name(txt_["name"]) in img_.get("alts", {base_name(img_["name"])}):
                img, txt = (e, o) if e["src"] == "img" else (o, e)
                return [self._emit_pair(img, txt)]
        for o in self.ev:                               # 반대쪽이 먼저 혼자 세어졌으면 (늦게 도착) → 같은 획득, 다시 세지 않음
            if o["src"] == other and o.get("solo") and not o.get("absorbed") \
                    and abs(o["t"] - e["t"]) <= self.window and base_name(o["name"]) == base_name(e["name"]):
                o["absorbed"] = e["done"] = True
                return []
        return []

    def _emit_pair(self, img, txt):
        img["done"] = txt["done"] = True
        same = base_name(txt["name"]) in img.get("alts", {base_name(img["name"])})
        if same and base_name(txt["name"]) != base_name(img["name"]):
            img = dict(img, name=txt["name"].replace("(거래불가)", "").strip())   # 그림이 같은 아이템 → 글자로 고름
        if same:
            # (거래불가) 구분은 그림으로 알 수 없으니 글자를 따름
            name = txt["name"] if "(거래불가)" in txt["name"] and txt["conf"] >= 0.9 else img["name"]
            # 글자와 그림이 같은 아이템이라고 하면 (글자가 조금 깨졌어도) 믿을 만함 → 그 칸 그림을 배움
            learn = (img["name"].replace("(거래불가)", "").strip(), img["crop"]) \
                if img.get("crop") is not None else None
            return (name, "글자+그림", learn)
        # 이름이 다름: 그림이 확실하면 그림, 아니면 확실한 글자
        if img["diff"] <= self.IMG_SURE or txt["conf"] < 0.9:
            return (img["name"], f"그림 (글자는 {txt['name']})", None)
        return (txt["name"], f"글자 (그림은 {img['name']})", None)   # 이름이 다를 땐 배우지 않음 (잘못 배울 위험)

    def flush(self, t, force=False):
        out = []
        for e in sorted(self.ev, key=lambda x: x["t"]):
            if e["done"]:
                continue
            hold = self.hold_img if e["src"] == "img" else self.hold_txt
            if not force and t - e["t"] < hold:
                continue
            other = "txt" if e["src"] == "img" else "img"
            cand = self._open(other, e["t"])
            if cand:                                    # 시간이 겹치는 반대쪽 결과와 짝 (이름이 달라도 같은 획득으로 봄)
                o = min(cand, key=lambda x: abs(x["t"] - e["t"]))
                img, txt = (e, o) if e["src"] == "img" else (o, e)
                out.append(self._emit_pair(img, txt))
                continue
            e["done"] = e["solo"] = True
            if e["src"] == "img":
                out.append((e["name"], "그림", None))
            elif e["conf"] >= self.text_min:
                learn = None
                grp = [x for x in self.ev if x["src"] == "txt" and abs(x["t"] - e["t"]) <= 1.5
                       and (x is e or (x["done"] and x.get("solo")) or not x["done"])]
                grp.sort(key=lambda x: (x["t"], x.get("seq", 0)))
                unparsed = [u for u in getattr(self, "unparsed", []) if abs(u - e["t"]) <= 3]
                if e["conf"] >= 1.0 and grp == [e] and not unparsed:
                    # 그 무렵 획득 문구가 딱 이것 하나(못 읽은 획득 문구도 없음)이고, 화면의 칸도 딱 하나(모르는 칸)일 때만 배움
                    # (전에는 다른 아이템 칸을 이 아이템으로 잘못 배운 적이 있음: 혈응조도 칸 → 연못거북의 등껍질)
                    for ft, slots in sorted(getattr(self, "frames", []), key=lambda f: abs(f[0] - e["t"])):
                        if abs(ft - e["t"]) > 3:
                            break
                        if len(slots) == 1 and slots[0][0] is None and slots[0][1] is not None:
                            learn = (e["name"].replace("(거래불가)", "").strip(), slots[0][1])
                            break
                out.append((e["name"], "글자", learn))
        self.ev = [e for e in self.ev if t - e["t"] < 30 and (not e["done"] or (e.get("solo") and t - e["t"] <= self.window))]
        return out
