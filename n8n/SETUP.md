# 텔레그램 → n8n → 노션 → 웹페이지 자동 등록 설정 가이드

이 가이드는 텔레그램으로 커피 봉투/테스팅 노트 사진과 짧은 메모를 보내면, Gemini AI가 내용을 정리해 확인 버튼을 띄워주고, **승인 시 노션 DB 등록 + 웹페이지 즉시 반영**까지 자동으로 이어지는 파이프라인을 Mac mini에서 처음 구축할 때 따라 하는 설명서입니다.

---

## 전체 흐름 한눈에 보기

1. **텔레그램**으로 커피 사진(1장) + 메모 전송
2. **Mac mini의 n8n**이 노션 DB의 기존 태그 목록을 참고해 **Gemini AI**로 항목 추출
3. 텔레그램에 추출 결과와 **`[✅ 노션에 등록]` / `[❌ 취소]`** 버튼 전송
4. **`[✅ 노션에 등록]`** 클릭 → 노션 DB에 사진과 함께 새 페이지 생성 → **GitHub Actions 즉시 실행** → 약 1~2분 뒤 웹페이지 반영

---

## 1단계: 텔레그램 봇 생성 및 본인 `chat_id` 확인

### 1) BotFather로 봇 만들기
1. 텔레그램 앱에서 `@BotFather`를 검색해 대화를 시작합니다.
2. `/newbot` 명령어를 입력합니다.
3. 봇의 표시 이름(예: `내 커피 테스팅 노트`)을 입력합니다.
4. 봇의 사용자명(반드시 `bot`으로 끝나야 함, 예: `my_coffee_note_bot`)을 입력합니다.
5. 발급된 **HTTP API Token**(예: `123456789:ABCdef...`)을 안전한 곳에 메모해 둡니다.

### 2) 본인 `chat_id` 확인하기
다른 사람이 내 봇에 메시지를 보내 노션에 등록하는 것을 막기 위해, **본인 `chat_id`만 허용**하도록 설정합니다.
1. 방금 만든 봇(`@my_coffee_note_bot`)을 검색해 들어가 **시작(Start)** 버튼을 누르고 아무 글자(`안녕`)나 보냅니다.
2. `@userinfobot`을 검색해 `/start`를 누르면 표시되는 **`Id:` 숫자**(예: `1234567890`)가 본인의 `chat_id`입니다.

---

## 2단계: n8n에 등록할 4가지 인증 정보 (Credentials)

n8n 화면 왼쪽 메뉴의 **Credentials → Add Credential**에서 아래 4가지를 순서대로 등록합니다. (이름은 알아보기 쉽게 아래와 같이 지으면 워크플로우 연결이 편합니다.)

### ① Telegram Bot Token
- **Type**: `Telegram API`
- **Name**: `Telegram Bot (Coffee)`
- **Access Token**: 1단계에서 BotFather에게 받은 봇 토큰 입력

### ② Gemini API Key
- **Type**: `Header Auth`
- **Name**: `Gemini API Key (x-goog-api-key)`
- **Header Name**: `x-goog-api-key`
- **Value**: [Google AI Studio](https://aistudio.google.com/apikey)에서 발급받은 Gemini API 키 입력

### ③ 기존 Notion API Token (`coffee-sync`)
- **Type**: `Notion API`
- **Name**: `Notion API Token (coffee-sync)`
- **Internal Integration Secret**: 기존에 사용 중인 노션 통합 토큰(`ntn_...` 또는 `secret_...`) 입력
  > **참고**: 노션 `커피 테스팅 노트` 데이터베이스 우측 상단 `···` → **연결(Connections)**에 해당 통합(`coffee-sync`)이 연결되어 있어야 합니다.

### ④ GitHub Fine-grained PAT (즉시 동기화용)
1. GitHub 우측 상단 프로필 → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token** 클릭
2. **Repository access**: `Only select repositories` 선택 후 `zunh999-ai/coffee-tasting-notes` 지정
3. **Permissions → Repository permissions**:
   - **Actions**: `Read and write` (다른 권한은 필요 없음)
4. 생성된 토큰(`github_pat_...`)을 복사한 뒤, n8n Credentials에 등록합니다:
   - **Type**: `Header Auth`
   - **Name**: `GitHub PAT (coffee-tasting-notes)`
   - **Header Name**: `Authorization`
   - **Value**: `Bearer github_pat_여기에_토큰_붙여넣기`

---

## 3단계: Mac mini 로컬 n8n 운영 및 외부 Webhook 연결

텔레그램은 **외부에서 접속 가능한 HTTPS 주소(Webhook)**로만 메시지를 보낼 수 있습니다. Mac mini에서 n8n을 띄울 때는 무료인 **Cloudflare Tunnel**을 쓰면 공유기 포트포워딩 없이 안전하게 HTTPS 주소를 연결할 수 있습니다.

### 1) Cloudflare Tunnel (`cloudflared`) 설치 및 실행
Mac mini 터미널에서 Homebrew로 설치합니다.
```bash
brew install cloudflared
```

빠르게 테스트할 때는 임시 터널(Quick Tunnel)을 사용할 수 있습니다:
```bash
# n8n이 기본 포트(5678)에서 실행 중일 때
cloudflared tunnel --url http://localhost:5678
```
실행 후 출력되는 `https://xxxx.trycloudflare.com` 주소를 복사해, n8n 실행 환경변수 `WEBHOOK_URL`에 설정합니다.

> **장기 운영 팁**: 임시 터널 주소는 재시작할 때마다 바뀝니다. 계속 고정 주소로 쓰려면 Cloudflare 무료 계정에 도메인(또는 Zero Trust Named Tunnel)을 연결해 고정 URL을 `WEBHOOK_URL`에 지정하는 것을 권장합니다.

### 2) n8n 실행 시 필수 환경변수
n8n을 실행할 때 아래 두 가지 환경변수를 함께 지정합니다.
```bash
export ALLOWED_TELEGRAM_CHAT_ID="여기에_본인_chat_id_입력"
export WEBHOOK_URL="https://여기에_Cloudflare_HTTPS_주소/"
n8n start
```

### 3) Mac mini 절전 방지 설정
Mac mini가 잠들면 텔레그램 메시지를 받지 못합니다.
- **시스템 설정 → 에너지 절약(또는 잠금 화면)**: `디스플레이가 꺼져 있을 때 Mac이 자동으로 잠자기 상태가 되지 않도록 방지` 켜기
- 또는 터미널에서 절전 방지 유지: `caffeinate -s`

---

## 4단계: 워크플로우 불러오기 및 연결

1. n8n 웹 화면에서 **Workflows → Add workflow → 우측 상단 `···` → Import from File** 클릭
2. 이 저장소의 `n8n/telegram-to-notion-coffee-workflow.json` 파일을 선택합니다.
3. 불러온 뒤 빨간 느낌표가 뜨는 노드(Telegram, HTTP Request 등)를 열어 **2단계에서 만든 4가지 Credential**을 각각 선택해 연결합니다.
4. 우측 상단 **Active** 스위치를 켜서 워크플로우를 활성화합니다.

---

## 5단계: 운용 팁 및 첫 테스트 체크리스트

### 운용 팁
- **사진은 한 번에 1장씩 전송**: 텔레그램에서 사진 여러 장을 묶어 보내면 n8n으로 메시지가 여러 개로 나뉘어 들어옵니다. 가장 잘 나온 원두 봉투 사진 **1장**에 메모를 캡션으로 달아 보내는 것이 가장 정확합니다.
- **기존 태그 자동 통일**: 노션에 이미 등록된 로스터리·원산지·향미 노트 표기를 AI가 먼저 조회해 맞춰주므로, 대소문자나 띄어쓰기가 덜 흔들립니다.

### 첫 테스트 체크리스트
- [ ] `ALLOWED_TELEGRAM_CHAT_ID`와 `WEBHOOK_URL`이 설정된 상태로 n8n이 실행 중인가요?
- [ ] Cloudflare Tunnel이 `http://localhost:5678`로 연결되어 있나요?
- [ ] 워크플로우의 4가지 Credential이 모두 연결되었고 **Active** 상태인가요?
- [ ] 텔레그램 봇에게 원두 사진 1장 + 짧은 메모(예: `"오늘 드립백으로 마신 에티오피아, 자몽향 좋고 총점 4.2"`)를 보냈을 때 확인 버튼이 오나요?
- [ ] `[✅ 노션에 등록]`을 눌렀을 때 노션 DB에 행과 사진이 올라가고, 약 1~2분 뒤 [웹페이지](https://zunh999-ai.github.io/coffee-tasting-notes/)에도 반영되나요?
