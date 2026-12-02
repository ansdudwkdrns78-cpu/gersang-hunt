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
    err = ""
    for q in tries:
        try:
            p = parse(_get(q, timeout), base)
        except Blocked:
            raise
        except Exception as ex:
            err = str(ex)
            continue
        if p:
            return p, ""
    return None, err
