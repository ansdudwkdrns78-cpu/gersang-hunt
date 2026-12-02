"""거타(geota.co.kr) 청룡 서버 육의전 현재 최저가 조회"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

URL = ("https://geota.co.kr/gersang/yukeuijeon/4?category=item&itemName={}"
       "&searchType=synchronized&orderType=price&orderDirection=asc&page=1")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
_ITEM = re.compile(r'\{"itemName":"((?:[^"\\]|\\.)*)"[^{}]*?"price":(\d+)')


def _key(s):
    return re.sub(r"\s+", "", s).replace("雷", "雷")


def parse(html, name):
    """페이지에서 이름이 같은 매물들의 최저가 (없으면 None)"""
    t = html.replace('\\"', '"')
    want = _key(name)
    best = None
    for n, p in _ITEM.findall(t):
        try:
            n = json.loads(f'"{n}"')
        except Exception:
            pass
        if _key(n) == want:
            p = int(p)
            best = p if best is None else min(best, p)
    return best


class Blocked(Exception):
    """거타가 요청을 막음 (너무 잦은 요청 등)"""


def _get(q, timeout):
    req = urllib.request.Request(URL.format(urllib.parse.quote(q)),
                                 headers={"User-Agent": UA, "Accept": "text/html", "Accept-Language": "ko-KR,ko",
                                          "Accept-Encoding": "gzip"})       # 압축해서 받기 → 데이터 1/4~1/5
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                import gzip
                data = gzip.decompress(data)
            return data.decode("utf-8", "replace")
    except urllib.error.HTTPError as ex:
        if ex.code in (403, 429, 503):
            raise Blocked(str(ex.code))
        raise


def yuk_price(name, timeout=8):
    """(최저가 또는 None, 오류 메시지 또는 '')"""
    base = re.sub(r"\(?거래불가\)?", "", name).strip()
    tries = []
    for q in (base, base.replace(" ", "")):
        for v in (q, q.replace("雷", "雷"), q.replace("雷", "雷")):
            if v not in tries:
                tries.append(v)
    err, ok_any = "", False
    for q in tries:
        try:
            html = _get(q, timeout)
        except Blocked:
            raise
        except Exception as ex:
            err = str(ex)
            continue
        if "listData" not in html.replace('\\"', '"'):
            err = "거타 페이지를 읽지 못함"
            continue
        ok_any = True
        p = parse(html, base)
        if p:
            return p, ""
    return None, ("" if ok_any else (err or "조회 실패"))


# ---------------------------------------------------------------- 거타 던전 도감 → 전체 드랍 아이템 + 상점 판매가
BASE = "https://geota.co.kr"
_DUNGEON = re.compile(r'\{"id":(\d+),"name":"((?:[^"\\]|\\.)*)","subName":(?:null|"(?:[^"\\]|\\.)*"),"nation":"([A-Z]+)"')
_DROP = re.compile(r'"itemId":(\d+),"itemName":"((?:[^"\\]|\\.)*)","itemImage":"(?:[^"\\]|\\.)*","sellPrice":(null|\d+)')


def _page(path, timeout=15):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": UA, "Accept": "text/html",
                                                       "Accept-Language": "ko-KR,ko", "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                import gzip
                data = gzip.decompress(data)
            return data.decode("utf-8", "replace").replace('\\"', '"')
    except urllib.error.HTTPError as ex:
        if ex.code in (403, 429, 503):
            raise Blocked(str(ex.code))
        raise


def geota_drop_items(progress=None, pause=1.5, stop=None):
    """거타 던전/몬스터 도감의 모든 던전을 돌며 드랍 아이템과 상점 판매가(기본가) 수집.
    반환 {아이템이름: 판매가 또는 None}. 중간에 막히면 지금까지 모은 것 반환"""
    import time
    lst = _page("/gersang/encyclopedia/dungeon")
    ds = [(m.group(1), m.group(3)) for m in _DUNGEON.finditer(lst)]
    items = {}
    for k, (did, nation) in enumerate(ds):
        if stop and stop():
            break
        try:
            s = _page(f"/gersang/encyclopedia/dungeon/detail?id={did}&nation={nation}")
        except Blocked:
            time.sleep(120)
            continue
        except Exception:
            continue
        for m in _DROP.finditer(s):
            name = m.group(2)
            try:
                name = json.loads(f'"{name}"')
            except Exception:
                pass
            price = None if m.group(3) == "null" else int(m.group(3))
            if name not in items or (items[name] is None and price is not None):
                items[name] = price
        if progress:
            progress(k + 1, len(ds), len(items))
        time.sleep(pause)
    return items
