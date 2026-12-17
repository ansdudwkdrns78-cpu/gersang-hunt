"""계정(로그인) + 기록 보관 서버 (Supabase)

- 가입/로그인: 이메일 + 비밀번호 (비밀번호는 Supabase가 처리, 이 프로그램은 저장하지 않음 — 로그인 유지용 토큰만 저장)
- 기록: 계정마다 한 줄(hunt_data 테이블)에 달력·사냥 기록·직접 고친 시세·배운 그림·일부 설정을 JSON으로 보관
- 가져오기는 '합치기': 달력은 날짜별(같은 날은 금액이 큰 쪽), 사냥 기록은 없는 줄만 추가, 시세는 나중에 고친 쪽,
  배운 그림은 없는 것만 → 두 컴퓨터 기록이 서로 지워지지 않음
- 다른 PC에서 사용 중이면(최근 3분 안에 다른 PC가 올림) 알려 줌

서버 준비(한 번): supabase.com 새 프로젝트 → SQL Editor 에서 SETUP_SQL 실행 →
  Authentication → Providers → Email 의 'Confirm email' 끄기(또는 메일 확인 후 로그인)
"""
import base64
import json
import os
import socket
import time
import urllib.error
import urllib.request

# 프로젝트 주소 · 공개 키(publishable 'sb_publishable_…' 또는 예전 anon 'eyJ…') — 프로그램에 들어가는 공개용 값 (비밀 키 아님)
SUPABASE_URL = "https://ddasialnjwrbwngnoqda.supabase.co"
SUPABASE_ANON = "sb_publishable_ll23O4OAsokcVU6ny4_Jbw_GF3BbS96"

SETUP_SQL = """
create table if not exists public.hunt_data (
  user_id uuid primary key references auth.users(id) on delete cascade,
  data jsonb not null default '{}'::jsonb,
  device text,
  updated_at timestamptz not null default now()
);
alter table public.hunt_data enable row level security;
create policy "own row select" on public.hunt_data for select using (auth.uid() = user_id);
create policy "own row insert" on public.hunt_data for insert with check (auth.uid() = user_id);
create policy "own row update" on public.hunt_data for update using (auth.uid() = user_id) with check (auth.uid() = user_id);
grant select, insert, update on public.hunt_data to authenticated;
"""

DEVICE = socket.gethostname() or "PC"
# 이 날부터는 PC마다 따로 올리고 달력에서 '합계'로 보여 줌 (그 전 날짜는 예전처럼 한 기록으로 합쳐 둔 값)
SPLIT_FROM = "2026-12-18"


class CloudError(Exception):
    pass


def configured(cfg=None):
    url, key = endpoint(cfg)
    return bool(url and key)


def endpoint(cfg=None):
    """빌드에 넣은 값이 우선, 없으면 설정(settings.json 의 cloud.url / cloud.anon)"""
    cfg = cfg or {}
    return (SUPABASE_URL or cfg.get("url") or "").rstrip("/"), (SUPABASE_ANON or cfg.get("anon") or "")


def _req(method, url, key, body=None, token=None, extra=None, timeout=20):
    h = {"apikey": key, "Content-Type": "application/json", "Accept": "application/json"}
    if token:                                    # 로그인 토큰이 있을 때만 (새 'publishable' 키는 Bearer 로 보내면 안 됨)
        h["Authorization"] = "Bearer " + token
    elif key.startswith("eyJ"):                  # 예전 anon 키(JWT)는 Bearer 로 같이 보내도 됨
        h["Authorization"] = "Bearer " + key
    if extra:
        h.update(extra)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else None
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read().decode("utf-8"))
            msg = j.get("msg") or j.get("error_description") or j.get("message") or j.get("error") or str(j)
        except Exception:
            msg = str(e)
        raise CloudError(_ko(msg, e.code))
    except Exception as e:
        raise CloudError(f"서버에 연결할 수 없어요 ({e})")


def _ko(msg, code):
    m = (msg or "").lower()
    if "invalid login" in m or "invalid_grant" in m:
        return "이메일 또는 비밀번호가 맞지 않아요"
    if "already registered" in m or "already been registered" in m:
        return "이미 가입된 이메일이에요 — 로그인해 주세요"
    if "email not confirmed" in m:
        return "가입 확인 메일의 링크를 먼저 눌러 주세요"
    if "password should be" in m or "weak" in m:
        return "비밀번호는 6자 이상으로 해 주세요"
    if "invalid email" in m or "unable to validate email" in m:
        return "이메일 형식이 맞지 않아요"
    if "rate limit" in m:
        return "요청이 너무 많아요 — 잠시 뒤 다시 해 주세요"
    return f"{msg} (HTTP {code})"


def others_of(cloud_data):
    """서버 기록에서 다른 PC들의 날짜별 수익 → {PC이름: {날짜: {...}}}"""
    out = {}
    for dev, sec in ((cloud_data or {}).get("devices") or {}).items():
        if dev != DEVICE and isinstance(sec, dict):
            out[dev] = {d: v for d, v in (sec.get("daily") or {}).items() if d >= SPLIT_FROM}
    return out


class Cloud:
    def __init__(self, cfg):
        self.cfg = cfg                      # settings["cloud"] (dict, 이 객체가 직접 고침 → 저장은 프로그램이)

    @property
    def email(self):
        return self.cfg.get("email", "")

    @property
    def logged_in(self):
        return bool(self.cfg.get("refresh_token"))

    def _ep(self):
        url, key = endpoint(self.cfg)
        if not url or not key:
            raise CloudError("계정 서버가 아직 준비되지 않았어요")
        return url, key

    def _save_tokens(self, j):
        self.cfg["access_token"] = j.get("access_token", "")
        self.cfg["refresh_token"] = j.get("refresh_token", "")
        self.cfg["expires_at"] = time.time() + int(j.get("expires_in", 3600)) - 60
        u = j.get("user") or {}
        self.cfg["user_id"] = u.get("id", self.cfg.get("user_id", ""))
        if u.get("email"):
            self.cfg["email"] = u["email"]

    def signup(self, email, pw):
        url, key = self._ep()
        j = _req("POST", f"{url}/auth/v1/signup", key, {"email": email, "password": pw}) or {}
        if j.get("access_token"):
            self._save_tokens(j)
            return "가입하고 로그인했어요"
        self.cfg["email"] = email
        return "가입했어요 — 메일로 온 확인 링크를 누른 뒤 로그인해 주세요"

    def login(self, email, pw):
        url, key = self._ep()
        j = _req("POST", f"{url}/auth/v1/token?grant_type=password", key, {"email": email, "password": pw}) or {}
        self._save_tokens(j)
        return "로그인했어요"

    def logout(self):
        for k in ("access_token", "refresh_token", "expires_at", "user_id"):
            self.cfg.pop(k, None)

    def _token(self):
        if not self.logged_in:
            raise CloudError("로그인이 필요해요")
        if time.time() < float(self.cfg.get("expires_at", 0)) and self.cfg.get("access_token"):
            return self.cfg["access_token"]
        url, key = self._ep()
        try:
            j = _req("POST", f"{url}/auth/v1/token?grant_type=refresh_token", key,
                     {"refresh_token": self.cfg.get("refresh_token")}) or {}
        except CloudError:
            self.logout()
            raise CloudError("로그인이 만료됐어요 — 다시 로그인해 주세요")
        self._save_tokens(j)
        return self.cfg["access_token"]

    def fetch(self):
        """서버의 내 기록 → (data dict, device, updated_at 초) / 없으면 ({}, '', 0)"""
        url, key = self._ep()
        tok = self._token()
        rows = _req("GET", f"{url}/rest/v1/hunt_data?select=data,device,updated_at&user_id=eq.{self.cfg.get('user_id')}",
                    key, token=tok) or []
        if not rows:
            return {}, "", 0
        r = rows[0]
        return r.get("data") or {}, r.get("device") or "", _ts(r.get("updated_at"))

    def sync(self, packed):
        """서버 기록을 읽어 이 PC 몫만 바꿔서 올림 (다른 PC 몫은 그대로) → 올린 뒤의 전체 기록"""
        cur, _, _ = self.fetch()
        cur = dict(cur or {})
        mine = packed.pop("mine", {})
        legacy = dict(cur.get("daily") or {})
        for d, v in (packed.get("daily") or {}).items():          # 예전 기록: 같은 날은 큰 쪽
            if d not in legacy or int((v or {}).get("total", 0) or 0) > int((legacy[d] or {}).get("total", 0) or 0):
                legacy[d] = v
        cur.update(packed)
        cur["daily"] = legacy
        devs = dict(cur.get("devices") or {})
        devs[DEVICE] = {"daily": mine, "updated": time.time()}
        cur["devices"] = devs
        self.push(cur)
        return cur

    def push(self, data):
        url, key = self._ep()
        tok = self._token()
        body = {"user_id": self.cfg.get("user_id"), "data": data, "device": DEVICE,
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        _req("POST", f"{url}/rest/v1/hunt_data", key, body, token=tok,
             extra={"Prefer": "resolution=merge-duplicates,return=minimal"})


def _ts(s):
    try:
        import datetime as dt
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0


# ---------------------------------------------------------------- 기록 묶기 / 합치기
SETTING_KEYS = ("hotkeys", "yuk_time", "hunt_place", "loot_img", "loot_ocr", "detect")


def pack(data_dir, settings, db):
    """이 PC의 기록 → 서버에 올릴 묶음"""
    def rd(p, default):
        try:
            with open(p, encoding="utf-8-sig") as f:
                return f.read()
        except OSError:
            return default
    out = {"v": 1, "saved": time.time(), "device": DEVICE}
    try:
        daily = json.loads(rd(os.path.join(data_dir, "daily_profit.json"), "{}") or "{}")
    except Exception:
        daily = {}
    out["daily"] = {d: v for d, v in daily.items() if d < SPLIT_FROM and d != "_pending"}   # 예전 기록(공용)
    out["mine"] = {d: v for d, v in daily.items() if SPLIT_FROM <= d and d != "_pending"}  # 이 PC 몫
    out["log"] = rd(os.path.join(data_dir, "hunt_log.csv"), "")
    out["prices"] = {n: {"price": v.get("price", 0), "kind": v.get("kind", ""), "sang": v.get("sang", 0)}
                     for n, v in db.items.items() if v.get("user")}            # 직접 고친 시세만
    out["settings"] = {k: settings.get(k) for k in SETTING_KEYS if k in settings}
    icons = {}
    lf = os.path.join(data_dir, "icons2_learned")
    if os.path.isdir(lf):
        for f in os.listdir(lf):
            if f.endswith(".png"):
                try:
                    with open(os.path.join(lf, f), "rb") as fh:
                        icons[f[:-4]] = base64.b64encode(fh.read()).decode()
                except OSError:
                    pass
    out["icons"] = icons
    return out


def merge_into(data_dir, settings, db, cloud_data):
    """서버 기록을 이 PC 기록에 합침 (지우지 않음) → 바뀐 개수 요약 dict"""
    got = {"days": 0, "logs": 0, "prices": 0, "icons": 0}
    if not cloud_data:
        return got
    # 달력: 날짜별, 같은 날은 금액이 큰 쪽 / 보류 금액은 큰 쪽
    p = os.path.join(data_dir, "daily_profit.json")
    try:
        with open(p, encoding="utf-8") as f:
            mine = json.load(f)
    except Exception:
        mine = {}
    for day, v in (cloud_data.get("daily") or {}).items():
        if day == "_pending" or day >= SPLIT_FROM:      # 이 날부터는 PC별로 따로 (달력에서 합계로 보여 줌)
            continue
        cur = mine.get(day)
        if cur is None or (isinstance(v, dict) and isinstance(cur, dict)
                           and int(v.get("total", 0) or 0) > int(cur.get("total", 0) or 0)):
            mine[day] = v
            got["days"] += 1
    with open(p, "w", encoding="utf-8") as f:
        json.dump(mine, f, ensure_ascii=False, indent=1)
    # 사냥 기록: 없는 줄만 추가
    lp = os.path.join(data_dir, "hunt_log.csv")
    cl = (cloud_data.get("log") or "").splitlines()
    if cl:
        if os.path.exists(lp):
            with open(lp, encoding="utf-8-sig") as f:
                have = f.read().splitlines()
            hs = set(have)
            add = [ln for ln in cl[1:] if ln and ln not in hs]
            if add:
                with open(lp, "a", encoding="utf-8") as f:
                    f.write("\n".join(add) + "\n")
                got["logs"] = len(add)
        else:
            with open(lp, "w", encoding="utf-8-sig") as f:
                f.write("\n".join(cl) + "\n")
            got["logs"] = max(0, len(cl) - 1)
    # 직접 고친 시세: 서버 쪽이 더 나중에 고친 것이면 (육의전 시각 비교), 이 PC에 없던 것은 추가
    ct = ((cloud_data.get("settings") or {}).get("yuk_time") or {})
    mt = settings.setdefault("yuk_time", {})
    for n, v in (cloud_data.get("prices") or {}).items():
        mine_v = db.items.get(n)
        newer = ct.get(n) and (not mt.get(n) or ct[n] > mt[n])
        if mine_v is None or not mine_v.get("user") or newer:
            db.items[n] = {"price": int(v.get("price", 0) or 0), "kind": v.get("kind", ""),
                           "sang": int(v.get("sang", 0) or 0), "user": True}
            if ct.get(n):
                mt[n] = ct[n]
            got["prices"] += 1
    if got["prices"]:
        db.save()
    # 설정: 단축키 등은 이 PC에 없을 때만
    for k, v in (cloud_data.get("settings") or {}).items():
        if k != "yuk_time" and k not in settings and v is not None:
            settings[k] = v
    # 배운 그림: 없는 것만
    lf = os.path.join(data_dir, "icons2_learned")
    for n, b64 in (cloud_data.get("icons") or {}).items():
        fp = os.path.join(lf, n + ".png")
        if not os.path.exists(fp):
            try:
                os.makedirs(lf, exist_ok=True)
                with open(fp, "wb") as f:
                    f.write(base64.b64decode(b64))
                got["icons"] += 1
            except Exception:
                pass
    return got
