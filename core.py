# -*- coding: utf-8 -*-
"""거상 사냥 측정기 - 계산/저장 로직 (UI와 분리)"""
import csv
import json
import os
import re
import time
from datetime import datetime, timedelta

# ---------------------------------------------------------------- 시간/금액 표시

def fmt_hms(sec):
    sec = int(max(0, sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def fmt_money(won):
    """(숫자문자열, 단위) — 예: (1.28, '억'), (3,450, '만'), (8,000, '원')"""
    won = int(won)
    if abs(won) >= 100_000_000:
        return f"{won / 100_000_000:.2f}", "억"
    if abs(won) >= 10_000:
        return f"{won / 10_000:,.0f}", "만"
    return f"{won:,}", "원"


def fmt_money_short(won):
    n, u = fmt_money(won)
    return n + u


# ---------------------------------------------------------------- 시세 DB

def expand_names(text):
    """'정기의구슬조각(水/雷/火/風)' -> ['정기의구슬조각(水)', ...]"""
    m = re.fullmatch(r"(.+?)\((.+)\)", text.strip())
    if m and "/" in m.group(2):
        return [f"{m.group(1)}({p.strip()})" for p in m.group(2).split("/")]
    return [text.strip()]



# 같은 아이템인데 이름이 다르게 들어오는 것 → 하나의 이름으로 (전리품 목록에 따로 뜨지 않게)
SAME_ITEM = {
    "별의 원석(거래불가)": "별의 원석",      # 별의 원석은 원래 거래불가 아이템 (0원)
    "소형분노의정수(거래불가)": "소형분노의정수",
}


def same_item(name):
    if not name:
        return name
    if name in SAME_ITEM:
        return SAME_ITEM[name]
    k = name.replace(" ", "")
    for a, b in SAME_ITEM.items():
        if a.replace(" ", "") == k:
            return b
    return name

class PriceDB:
    """prices.csv : 아이템,단가,구분,직접수정
    구분 = 육의전 / 상재x1.3 / 상재(고정가) / 직접입력 / 거래불가
    직접수정 = Y 이면 업데이트로 시세표가 바뀌어도 그 줄은 덮어쓰지 않음"""

    HEADER = ["아이템", "단가", "구분", "직접수정", "상재가"]   # 상재가 = 상재로 팔 때 단가 (육의전 ↔ 상재 바꿀 때 사용)

    def __init__(self, path):
        self.path = path
        self.items = {}  # name -> {"price": int, "kind": str}
        self.load()

    def load(self):
        self.items.clear()
        if not os.path.exists(self.path):
            return
        with open(self.path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                name = (row.get("아이템") or "").strip()
                if not name:
                    continue
                try:
                    price = int(float(str(row.get("단가") or "0").replace(",", "")))
                except ValueError:
                    price = 0
                kind = (row.get("구분") or "").strip()
                try:
                    sang = int(float(str(row.get("상재가") or "0").replace(",", "")))
                except ValueError:
                    sang = 0
                if not sang and kind.startswith("상재"):
                    sang = price
                self.items[name] = {"price": price, "kind": kind, "sang": sang,
                                    "user": (row.get("직접수정") or "").strip().upper() == "Y"}

    def save(self):
        with open(self.path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(self.HEADER)
            for name, v in sorted(self.items.items()):
                w.writerow([name, v["price"], v["kind"], "Y" if v.get("user") else "", v.get("sang") or ""])

    def kind(self, name):
        """'육의전' 또는 '상재' (상재x1.3 / 상재(고정가) / 직접입력 은 상재로 묶음)"""
        v = self.items.get(name)
        return "육의전" if v and v["kind"] == "육의전" else "상재"

    def price(self, name):
        v = self.items.get(name)
        return v["price"] if v else 0

    def sang_price(self, name):
        v = self.items.get(name) or {}
        return int(v.get("sang") or (v.get("price", 0) if str(v.get("kind", "")).startswith("상재") else 0))

    def set_price(self, name, price, kind=None, user=True):
        cur = self.items.get(name, {"price": 0, "kind": "직접입력"})
        cur["price"] = int(price)
        if kind:
            cur["kind"] = kind
        if user:
            cur["user"] = True
        self.items[name] = cur
        self.save()

    def merge_seed(self, seed):
        """새 시세표(seed PriceDB)를 합침. 직접 고친 줄은 그대로 두고 나머지는 갱신·추가. (추가, 갱신) 개수 반환"""
        added = updated = 0
        for name, v in seed.items.items():
            cur = self.items.get(name)
            if cur is None:
                self.items[name] = {"price": v["price"], "kind": v["kind"], "sang": v.get("sang", 0), "user": False}
                added += 1
                continue
            if v.get("sang") and cur.get("sang") != v["sang"]:
                cur["sang"] = v["sang"]                      # 상재가 정보는 직접 고친 줄도 갱신
                updated += 1
            if cur.get("user"):
                continue
            elif not cur.get("user") and (cur["price"] != v["price"] or cur["kind"] != v["kind"]):
                cur["price"], cur["kind"] = v["price"], v["kind"]
                updated += 1
        if added or updated:
            self.save()
        return added, updated

    def search(self, q, limit=30):
        q = q.replace(" ", "")
        if not q:
            return sorted(self.items)[:limit]
        starts = [n for n in self.items if n.replace(" ", "").startswith(q)]
        contains = [n for n in self.items if q in n.replace(" ", "") and n not in starts]
        return (sorted(starts) + sorted(contains))[:limit]


# ---------------------------------------------------------------- 사냥 세션 (클라 1개 단위)

class Session:
    def __init__(self, name="클라 1"):
        self.name = name
        self.reset()

    def reset(self):
        self.running = False
        self.hunt_acc = 0.0        # 누적 사냥시간(일시정지 전까지)
        self.hunt_since = None     # 진행 중이면 시작 시각
        self.battle_active = False
        self.battle_acc = 0.0      # 완료/진행 전투 누적시간
        self.battle_since = None
        self.battles = 0
        self.last_battle = 0.0
        self.loot = {}             # name -> qty
        self.started_at = None     # 사냥 시작 시각 (날짜 포함, 처음 시작한 때)
        self.ended_at = None       # 사냥 종료 시각 (마지막으로 멈춘 때, 진행 중이면 None)
        self.last_battle_end = None  # 마지막 전투 종료 monotonic (자동 종료 판단용, 사냥 시작 때도 갱신)
        self.last_done = None        # 실제로 전투가 끝난 시각 monotonic (전리품 인식 유예시간용)
        self.credited = {}           # 달력에 이미 기입한 몫 {"total", "sang", "yuk", "secs", "battles"}

    # --- 시간 계산
    def _now(self):
        return time.monotonic()

    def elapsed(self):
        t = self.hunt_acc
        if self.running and self.hunt_since is not None:
            t += self._now() - self.hunt_since
        return t

    def battle_time(self):
        t = self.battle_acc
        if self.running and self.battle_active and self.battle_since is not None:
            t += self._now() - self.battle_since
        return t

    def nonbattle_time(self):
        return max(0.0, self.elapsed() - self.battle_time())

    def avg_battle(self):
        # 진행 중인 전투는 평균에서 제외
        done = self.battle_acc
        return done / self.battles if self.battles else 0.0

    # --- 조작
    def start(self):
        if self.running:
            return
        now = self._now()
        self.running = True
        self.hunt_since = now
        if self.battle_active:
            self.battle_since = now
        if self.started_at is None:
            self.started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.ended_at = None
        self.last_battle_end = now

    def pause(self, at=None):
        """at: 이 시점(monotonic)으로 되돌려서 멈춤 — 자동 종료 시 마지막 전투 끝난 시점"""
        if not self.running:
            return
        now = self._now()
        if at is not None and self.hunt_since is not None and not self.battle_active:
            at = max(self.hunt_since, min(at, now))
        else:
            at = now
        back = now - at
        self.ended_at = (datetime.now() - timedelta(seconds=back)).strftime("%Y-%m-%d %H:%M:%S")
        now = at
        self.hunt_acc += now - self.hunt_since
        self.hunt_since = None
        if self.battle_active and self.battle_since is not None:
            self.battle_acc += now - self.battle_since
            self.battle_since = None
        self.running = False

    def toggle_run(self):
        self.pause() if self.running else self.start()

    def toggle_battle(self):
        """전투 시작 ↔ 전투 완료. 사냥이 멈춰 있으면 자동 시작."""
        if not self.running:
            self.start()
        now = self._now()
        if not self.battle_active:
            self.battle_active = True
            self.battle_since = now
            self._battle_start_acc = self.battle_acc
        else:
            self.battle_acc += now - self.battle_since
            self.battle_since = None
            self.battle_active = False
            self.battles += 1
            self.last_battle = self.battle_acc - getattr(self, "_battle_start_acc", 0.0)
            self.last_battle_end = now
            self.last_done = now

    def battle_start(self):
        if not self.battle_active:
            self.toggle_battle()

    def battle_end(self):
        if self.battle_active:
            self.toggle_battle()

    def idle_seconds(self):
        """전투 없이 흐른 시간 (사냥 중일 때만)"""
        if not self.running or self.battle_active or self.last_battle_end is None:
            return 0.0
        return self._now() - self.last_battle_end

    def cancel_battle(self):
        """진행 중 전투를 기록 없이 취소 (시간은 비전투로 돌림)"""
        if not self.battle_active:
            return
        self.battle_acc = getattr(self, "_battle_start_acc", self.battle_acc)
        self.battle_active = False
        self.battle_since = None

    def adjust_battles(self, d):
        self.battles = max(0, self.battles + d)

    def add_loot(self, name, qty=1):
        name = same_item(name)
        q = self.loot.get(name, 0) + int(qty)
        if q <= 0:
            self.loot.pop(name, None)
        else:
            self.loot[name] = q

    # --- 수익
    def profit(self, db):
        return sum(db.price(n) * q for n, q in self.loot.items())

    def profit_split(self, db):
        """(상재 수익, 육의전 수익)"""
        sang = yuk = 0
        for n, q in self.loot.items():
            if db.kind(n) == "육의전":
                yuk += db.price(n) * q
            else:
                sang += db.price(n) * q
        return sang, yuk

    def per_hour(self, db):
        h = self.elapsed() / 3600
        return self.profit(db) / h if h > 0.01 else 0

    def per_100(self, db):
        return self.profit(db) / self.battles * 100 if self.battles else 0

    def loot_sorted(self, db):
        return sorted(self.loot.items(), key=lambda kv: -db.price(kv[0]) * kv[1])

    # --- 저장
    def to_dict(self):
        return {
            "name": self.name,
            "elapsed": self.elapsed(),
            "battle_acc": self.battle_acc,  # 진행 중 전투는 저장 시 버림
            "battles": self.battles,
            "last_battle": self.last_battle,
            "loot": self.loot,
            "started_at": self.started_at,
            "ended_at": self.ended_at or (datetime.now().strftime("%Y-%m-%d %H:%M:%S") if self.started_at else None),
            "credited": self.credited,
            "running": self.running,       # 업데이트로 다시 켜질 때 사냥 이어가기용
        }

    @classmethod
    def from_dict(cls, d):
        s = cls(d.get("name", "클라 1"))
        s.hunt_acc = float(d.get("elapsed", 0))
        s.battle_acc = float(d.get("battle_acc", 0))
        s.battles = int(d.get("battles", 0))
        s.last_battle = float(d.get("last_battle", 0))
        s.loot = {}
        for k, v in d.get("loot", {}).items():          # 같은 아이템 다른 이름(별의 원석(거래불가) 등)은 하나로 합침
            k = same_item(k)
            s.loot[k] = s.loot.get(k, 0) + int(v)
        s.started_at = d.get("started_at")
        s.ended_at = d.get("ended_at")
        s.credited = dict(d.get("credited") or {})
        return s


def append_log(path, s, db):
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["저장시각", "사냥시작", "사냥종료", "클라", "사냥시간", "전투시간", "비전투시간",
                        "완료전투", "평균전투(초)", "누적수익", "상재수익", "육의전수익", "시간당수익", "100전투당수익", "전리품"])
        w.writerow([
            datetime.now().strftime("%Y-%m-%d %H:%M"), s.started_at or "",
            s.ended_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"), s.name,
            fmt_hms(s.elapsed()), fmt_hms(s.battle_time()), fmt_hms(s.nonbattle_time()),
            s.battles, f"{s.avg_battle():.2f}", s.profit(db), *s.profit_split(db), int(s.per_hour(db)), int(s.per_100(db)),
            " / ".join(f"{n} x{q}" for n, q in s.loot_sorted(db)),
        ])


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------- 날짜별 수익 (달력)

class DailyLedger:
    """daily_profit.json = {"2026-12-02": {"total", "sang", "yuk", "secs", "battles", "manual"}}"""

    def __init__(self, path):
        self.path = path
        self.days = load_json(path, {}) or {}

    def save(self):
        save_json(self.path, self.days)

    def _delta(self, s, db):
        sang, yuk = s.profit_split(db)
        now = {"total": sang + yuk, "sang": sang, "yuk": yuk, "secs": int(s.elapsed()), "battles": s.battles}
        return now, {k: now[k] - int(s.credited.get(k, 0)) for k in now}

    def hold(self, s, db):
        """저장·초기화: 달력엔 아직 안 쓰고 몫만 맡아 둠 → 다음 거상 종료·프로그램 종료 때 기입"""
        now, delta = self._delta(s, db)
        if any(delta.values()):
            p = self.days.setdefault("_pending", {})
            for k, v in delta.items():
                p[k] = int(p.get(k, 0)) + v
            s.credited = now
            self.save()

    def credit(self, s, db, day=None, place=None):
        """세션에서 아직 기입 안 한 몫(+맡아 둔 몫)을 오늘 날짜에 더함. 더한 금액 반환
        place = 사냥터(대표 몬스터 이름) → 그날 기록에 함께 남김"""
        now, delta = self._delta(s, db)
        for k, v in (self.days.pop("_pending", None) or {}).items():
            delta[k] = delta.get(k, 0) + int(v)
        if not any(delta.values()):
            return 0
        day = day or datetime.now().strftime("%Y-%m-%d")
        d = self.days.setdefault(day, {"total": 0, "sang": 0, "yuk": 0, "secs": 0, "battles": 0})
        for k, v in delta.items():
            d[k] = max(0, int(d.get(k, 0)) + v)
        if place and delta.get("total", 0) > 0:
            pl = d.setdefault("places", [])
            if place not in pl:
                pl.append(place)
        s.credited = now
        self.save()
        return delta["total"]

    def set_places(self, day, places):
        d = self.days.setdefault(day, {"total": 0, "sang": 0, "yuk": 0, "secs": 0, "battles": 0})
        d["places"] = [p for p in places if p]
        self.save()

    def set_manual(self, day, total):
        if total is None:
            self.days.pop(day, None)
        else:
            d = self.days.setdefault(day, {"total": 0, "sang": 0, "yuk": 0, "secs": 0, "battles": 0})
            d["total"] = int(total)
            d["manual"] = True
        self.save()
