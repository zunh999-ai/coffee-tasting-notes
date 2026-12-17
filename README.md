# ☕ 커피 테스팅 노트 (Coffee Tasting Journal)

Notion 데이터베이스에 기록한 커피 시음 노트를 자동으로 가져와 웹 페이지로 보여 주는 프로젝트입니다.

## 전체 구조

```
Notion 데이터베이스
   │  (30분마다 GitHub Actions 자동 실행)
   ▼
sync_notion.py  ──▶  data.json  ──▶  웹 페이지 (index.html / style.css / app.js)
```

| 파일 | 역할 |
| --- | --- |
| `index.html` | 웹 페이지 뼈대 (화면 구조) |
| `style.css` | 색상, 카드, 표, 상세 창 디자인 |
| `app.js` | 검색, 필터, 정렬, 상세 창, 키보드 조작 기능 |
| `sync_notion.py` | Notion API에서 데이터를 읽어 `data.json`으로 저장 |
| `test_sync.py` | `sync_notion.py`가 정상 동작하는지 확인하는 자동 테스트 |
| `data.json` | 동기화된 커피 시음 기록 데이터 |
| `.github/workflows/sync-notion.yml` | 30분마다 테스트 후 자동 동기화·커밋하는 GitHub Actions 설정 |

## 내 컴퓨터에서 미리 보기

`index.html`을 직접 더블클릭해서 열면 브라우저 보안 정책 때문에 `data.json`을 읽지 못합니다. 아래처럼 간단한 로컬 서버를 띄워서 확인하세요.

```bash
python3 -m http.server 8765
```

실행 후 브라우저에서 `http://localhost:8765`로 접속하면 됩니다.

## 자동 동기화 설정 (GitHub Secrets)

GitHub 저장소의 **Settings → Secrets and variables → Actions**에 아래 값을 등록합니다.

- `NOTION_TOKEN` (필수): Notion API 통합 토큰
- `NOTION_DATABASE_ID` (선택): 비워 두면 기본 데이터베이스 ID를 사용합니다.

## 테스트 실행

```bash
python3 -m unittest test_sync.py
```
