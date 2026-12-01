# 거상 사냥 측정기

거상 반자사용 사냥 측정 오버레이 (Windows). 사냥 경과 시간 · 완료 전투 · 평균 전투 시간 · 누적 수익(상재/육의전) · 획득 전리품.

- 다운로드 사이트: `https://<GitHub아이디>.github.io/<저장소이름>/` (docs/index.html)
- 최신 버전: Releases → `GersangHunt.zip` (폴더째, 새로 받는 사람용) / `GersangHunt.exe` (자동 업데이트용)
- 프로그램이 만드는 파일은 exe 옆 `GersangHunt_data` 폴더 하나에 모임

## 업데이트 종류
사용자는 아무것도 안 해도 됨. 프로그램이 켤 때 + 1시간마다 저장소를 확인해서 알아서 반영함.

### 1) 시세표만 갱신 (exe 빌드 없음, 가장 자주)
1. `prices_seed.csv` 새로 만들기
2. `seed_version.txt` 날짜 올리기 (예: 2026-12-09) — 기존 값보다 커야 반영됨
3. main 브랜치에 커밋·푸시 → 끝. 사용자 프로그램이 raw 파일을 받아 합침 (직접 고친 단가는 유지)

### 2) 프로그램 갱신 (아래 '새 버전 배포하는 법')
새 exe를 백그라운드로 받아 두고, 사냥 중이 아니면 바로 재시작·적용 / 사냥 중이면 종료할 때 교체.

### 3) 기본 영역 갱신 (exe 빌드 없음)
처음 켠 사용자에게 쓰이는 전투 감지·전리품 인식 영역. 거상 창 크기별(예: 1024x768)로 저장됨.
1. 측정기에서 두 영역을 지정(전투 화면·필드 화면 저장 포함)
2. 메뉴(≡) → '현재 영역을 기본값 파일로 저장 (배포용)' → exe 폴더에 defaults.json 생성
3. 그 파일을 저장소의 `defaults.json` 으로 커밋·푸시 → 사용자 프로그램이 자동으로 받음
   (직접 영역을 지정한 사용자는 영향 없음. 'version' 값이 더 커야 반영)

## 새 버전 배포하는 법
1. 코드 수정 후 `release_notes.md`에 이번 변경 내용 작성
2. `version.py` 의 `VERSION` 을 올려서 (예: "2.7.0") main 에 커밋·푸시
   → Actions가 자동으로 v2.7.0 태그·릴리스를 만들고 exe 빌드
   (태그를 직접 올리거나 GitHub → Actions → release → Run workflow 로도 가능)
3. GitHub Actions가 Windows에서 exe를 빌드해 Releases에 올림 (약 3~5분)
4. 이미 쓰고 있는 사람은 프로그램을 켤 때 「⬆ 업데이트」 버튼이 뜨고, 누르면 자동 교체·재실행

## 처음 한 번 설정
- Settings → Pages → Source: **Deploy from a branch**, Branch: **main / docs** → 사이트 공개
- 저장소는 Public 이어야 다운로드·업데이트 확인이 됨

## 파일
| 파일 | 내용 |
|---|---|
| gersang_hunt.py | 메인 창 (tkinter) |
| core.py | 시간·전투·수익 계산, 시세표 |
| detect.py | 전투/필드 화면 판별 (GDI 캡처) |
| ocr.py | 전리품 메시지 OCR (Windows 내장 OCR) |
| updater.py | GitHub Releases 자동 업데이트 |
| version.py | 버전 (릴리스 빌드 때 자동으로 덮어씀) |
| prices_seed.csv | 시세표 원본 (exe에 포함 + 저장소에서 자동으로 받아감) |
| defaults.json | 처음 실행 시 쓰는 기본 영역 (창 크기별) |
| seed_version.txt | 시세표 기준일. 올리면 사용자 시세표가 자동 갱신됨 |

## 글꼴
화면 글꼴로 넥슨 **메이플스토리 서체**(Bold/Light)를 수정 없이 포함해 사용합니다. 저작권은 넥슨코리아에 있으며, 저작권 안내는 `fonts/NEXON_FONT_LICENSE.txt` 에 있습니다.
