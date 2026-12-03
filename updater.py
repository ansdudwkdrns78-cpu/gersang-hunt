# -*- coding: utf-8 -*-
"""GitHub Releases 최신 버전 확인 → exe 내려받기 → 프로그램 종료 후 교체·재실행"""
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request

API = "https://api.github.com/repos/{}/releases?per_page=100&page={}"
UA = {"User-Agent": "GersangHunt-Updater", "Accept": "application/vnd.github+json"}


def parse_ver(v):
    """버전 비교용 키. 새 번호 체계(0.01, 0.02 … 두 자리)는 예전 체계(3.16.5 처럼 세 자리)보다 항상 새것"""
    v = v or ""
    main, _, tag = v.partition("-")
    nums = [int(x) for x in re.findall(r"\d+", main)[:3]]
    epoch = 1 if len(nums) == 2 else 0
    t = re.findall(r"\d+", tag)
    test = (0, int(t[0]) if t else 0) if tag else (1, 0)   # '0.26-test3' 시험판 < '0.26' 정식판 (시험판 쓰던 사람도 정식판으로 업데이트)
    return (epoch,) + tuple(nums + [0] * (3 - len(nums))) + test


def check(repo, current, timeout=8):
    """새 버전이 있으면 dict, 없으면 None. 네트워크 오류는 예외"""
    if not repo:
        return None
    rels = []
    for page in (1, 2, 3):                       # 릴리스 목록 순서가 버전·날짜 순이 아니라서 전부 받아서 고름
        req = urllib.request.Request(API.format(repo, page), headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            got = json.load(r)
        if not isinstance(got, list) or not got:
            break
        rels += got
        if len(got) < 100:
            break
    rels = [d for d in rels if isinstance(d, dict) and not d.get("draft") and not d.get("prerelease")
            and any(a["name"].lower().endswith(".exe") for a in d.get("assets", []))]
    rels += _probe_next(repo, rels, current, timeout)   # 목록에 늦게 올라오는 새 릴리스도 찾기
    if not rels:
        return None
    data = max(rels, key=lambda d: parse_ver(d.get("tag_name", "")))   # 가장 높은 버전 (게시 순서와 무관)
    tag = data.get("tag_name", "")
    if parse_ver(tag) <= parse_ver(current):
        return None
    asset = next((a for a in data.get("assets", []) if a["name"].lower().endswith(".exe")), None)
    if not asset:
        return None
    return {
        "version": tag.lstrip("vV"),
        "url": asset["browser_download_url"],
        "sha256": (asset.get("digest") or "").split(":")[-1].lower() if asset.get("digest") else "",
        "size": asset.get("size", 0),
        "notes": (data.get("body") or "").strip(),
    }


def _probe_next(repo, rels, current, timeout):
    """GitHub 릴리스 목록이 늦게 갱신될 때가 있어서, 다음 번호(v0.23, v0.24 …)를 태그로 직접 확인"""
    nums = [parse_ver(d.get("tag_name", "")) for d in rels] + [parse_ver(current)]
    best = max(n for n in nums if n[0] == 1) if any(n[0] == 1 for n in nums) else None
    if not best:
        return []
    major, minor = best[1], best[2]
    if best[4] == 0:                                 # 시험판을 쓰는 중이면 같은 번호의 정식판도 확인
        minor -= 1
    found, misses = [], 0
    while misses < 2 and len(found) < 20:
        minor += 1
        if minor > 99:
            major, minor = major + 1, 0
        tag = f"v{major}.{minor:02d}"
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/tags/{tag}", headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = json.load(r)
            if not d.get("draft") and any(a["name"].lower().endswith(".exe") for a in d.get("assets", [])):
                found.append(d)
                misses = 0
                continue
        except Exception:
            pass
        misses += 1
    return found


def can_self_update():
    return os.name == "nt" and getattr(sys, "frozen", False)


def download(info, progress=None, workdir=None):
    """workdir(기본: exe 옆 GersangHunt_data)에 .update.exe 로 받기. 해시 불일치 시 삭제하고 예외"""
    exe = sys.executable
    workdir = workdir or os.path.join(os.path.dirname(exe), "GersangHunt_data")
    os.makedirs(workdir, exist_ok=True)
    new = os.path.join(workdir, os.path.splitext(os.path.basename(exe))[0] + ".update.exe")
    h = hashlib.sha256()
    req = urllib.request.Request(info["url"], headers={"User-Agent": UA["User-Agent"]})
    with urllib.request.urlopen(req, timeout=30) as r, open(new, "wb") as f:
        total = int(r.headers.get("Content-Length") or info.get("size") or 0)
        got = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    if info.get("sha256") and h.hexdigest() != info["sha256"]:
        os.remove(new)
        raise ValueError("내려받은 파일이 손상됐어요 (해시 불일치). 다시 시도해 주세요.")
    return new


RAW = "https://raw.githubusercontent.com/{}/main/{}"


def fetch_text(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"], "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8-sig")


def check_seed(repo, current):
    """저장소의 시세표가 더 새로우면 (기준일, csv 내용), 아니면 None"""
    if not repo:
        return None
    ver = fetch_text(RAW.format(repo, "seed_version.txt")).strip()
    if not ver or ver <= (current or ""):
        return None
    return ver, fetch_text(RAW.format(repo, "prices_seed.csv"), timeout=20)


def check_defaults(repo, current):
    """저장소의 기본 영역(defaults.json) version 이 더 새로우면 dict, 아니면 None"""
    if not repo:
        return None
    data = json.loads(fetch_text(RAW.format(repo, "defaults.json")))
    if not isinstance(data, dict) or (data.get("version") or "") <= (current or ""):
        return None
    return data


def apply_and_restart(new, restart=True):
    """이 프로세스가 끝나길 기다렸다가 exe 교체(restart=True 면 재실행)하는 배치 실행. 호출 후 앱은 바로 종료할 것"""
    exe = sys.executable
    pid = os.getpid()
    bat = os.path.join(os.path.dirname(new), "_gersang_update.bat")   # 데이터 폴더 안에서 실행 후 스스로 삭제
    script = (
        "@echo off\r\n"
        ":wait\r\n"
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul && (timeout /t 1 /nobreak >nul & goto wait)\r\n'
        "set n=0\r\n"
        ":move\r\n"
        f'move /y "{new}" "{exe}" >nul 2>&1 || (set /a n+=1 & timeout /t 1 /nobreak >nul & if %n% lss 10 goto move)\r\n'
        + (f'timeout /t 2 /nobreak >nul\r\nstart "" "{exe}"\r\n' if restart else "") +
        'del "%~f0"\r\n'
    )
    with open(bat, "w", encoding="mbcs") as f:  # 경로에 한글이 있어도 cmd가 읽을 수 있게 ANSI로
        f.write(script)
    # 중요: 지금 프로그램(PyInstaller 단일 exe)의 환경변수를 그대로 물려주면, 새로 켜지는 exe가
    # '이미 풀어둔 임시 폴더(_MEIxxxx)'를 다시 쓰려다 그 폴더가 지워져서
    # "Failed to load Python DLL ... python312.dll" 오류가 남. → PyInstaller 관련 환경변수를 빼고 실행
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("_PYI") or k.startswith("_MEIPASS") or k == "PYINSTALLER_RESET_ENVIRONMENT")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # PyInstaller 6.9+ : 새 프로세스는 처음부터 새로 시작
    subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000 | 0x00000200, close_fds=True, env=env)  # 창 없이, 새 프로세스 그룹
