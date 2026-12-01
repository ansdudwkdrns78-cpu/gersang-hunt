# 거상 사냥 측정기

거상 반자사용 사냥 측정 오버레이 (Windows). 사냥 경과 시간 · 완료 전투 · 평균 전투 시간 · 누적 수익(상재/육의전) · 획득 전리품.

- 다운로드 사이트: `https://<GitHub아이디>.github.io/<저장소이름>/` (docs/index.html)
- 최신 exe: Releases → `GeosangHunt.exe`

## 새 버전 배포하는 법
1. 코드 수정 후 `release_notes.md`에 이번 변경 내용 작성
2. 커밋·푸시 후 태그 올리기
   ```
   git tag v2.1.0
   git push origin v2.1.0
   ```
   (또는 GitHub → Actions → release → Run workflow 에 버전 입력)
3. GitHub Actions가 Windows에서 exe를 빌드해 Releases에 올림 (약 3~5분)
4. 이미 쓰고 있는 사람은 프로그램을 켤 때 「⬆ 업데이트」 버튼이 뜨고, 누르면 자동 교체·재실행

## 처음 한 번 설정
- Settings → Pages → Source: **Deploy from a branch**, Branch: **main / docs** → 사이트 공개
- 저장소는 Public 이어야 다운로드·업데이트 확인이 됨

## 파일
| 파일 | 내용 |
|---|---|
| geosang_hunt.py | 메인 창 (tkinter) |
| core.py | 시간·전투·수익 계산, 시세표 |
| detect.py | 전투/필드 화면 판별 (GDI 캡처) |
| ocr.py | 전리품 메시지 OCR (Windows 내장 OCR) |
| updater.py | GitHub Releases 자동 업데이트 |
| version.py | 버전 (릴리스 빌드 때 자동으로 덮어씀) |
| prices_seed.csv | 처음 실행 시 만들어지는 시세표 원본 |
