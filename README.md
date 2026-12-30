# DeVoca

주니어 개발자를 위한 개발 영어 학습 앱입니다. 코드와 문서, 에러 메시지에서 마주치는 영어 단어와 문장을 익히고 문제로 확인합니다. 정보처리기사를 준비하는 사람도 대상입니다.

[Google Play 에서 받기](https://play.google.com/store/apps/details?id=com.devvoca.app)

<p>
  <img src="docs/images/home.png" width="200" alt="홈 화면. 오늘의 단어와 더 볼 단어 목록">
  <img src="docs/images/words.png" width="200" alt="단어장. 검색과 필터, 발음 기호와 한글 발음">
  <img src="docs/images/quiz.png" width="200" alt="단어 문제. 뜻을 보고 단어를 고른다">
  <img src="docs/images/test-hub.png" width="200" alt="문제풀기. 90초 한 판, 순위표, 연습">
</p>

## 기능

- **익히기**: 개발 단어 10,985개와 문장 9,287개. 발음 기호, 한글 발음, 설명, 검색
- **문제풀기**: 낱개 연습, 90초 한 판, 순위표
- **일일공부**: 하루 공부량을 정해 매일 조금씩
- **복습과 오답 노트**: 틀린 것만 모아 다시 풀기
- **일상영어**: 문장을 소리 내어 읽고 발음 확인
- **개념**: 네트워크, 데이터베이스, 자료구조 같은 개발 개념 216주제. 그림이 한 장면씩 바뀌는 카드와 소리로 설명
- **공부 알림**: 고른 시각에 오늘 공부를 챙겨 주고, 밤 10시에는 연속 기록이 끊길 참이거나 복습이 쌓였으면 한 번 더 알림. 앱 2.4.0 부터

## 기술

Kotlin(Jetpack Compose), Django REST framework, PostgreSQL, Next.js. 백엔드와 DB 는 Railway, 웹 화면은 Vercel 에서 돕니다. 기술 버전과 운영 구성, 설계에서 정한 것, 성능 측정 기록은 [docs/architecture.md](docs/architecture.md) 에 있습니다.

Play 의 앱은 2.0.0(2026-12-16)부터 Kotlin 으로 다시 만든 앱이고, 코드는 별도 저장소에 있습니다. 그 전 1.0.x 는 이 저장소의 웹을 주소창 없이 띄운 앱(TWA)이었습니다.

## 시스템 구조

<img src="docs/images/architecture.png" alt="시스템 구조. Android 앱(Kotlin)이 HTTPS 로 Railway(싱가포르)의 Django REST API 를 바로 부르고, 로그인 토큰은 폰의 Keystore 로 잠가 두었다가 Authorization 머리글에 실어 보낸다. 웹 브라우저(처리방침·약관·메일 링크, 업데이트 안 한 옛 TWA 앱)는 Vercel 의 Next.js 화면 서버를 거치고, 화면 서버가 토큰을 httpOnly 쿠키에 든 채 같은 API 를 부른다. API 는 PostgreSQL 을 읽고 쓰며, 개념 카드 소리(mp3)는 Railway 버킷에서 받아 앱에 보낸다. 앱, 화면 서버, API 의 오류는 Sentry 로 간다. Railway 에서는 매일 새벽 두 작업이 DB 를 다룬다. db-backup 은 02:30 에 pg_dump 로 백업해 새 DB 에 되살려 검사하고 14일 보관하며, cleanup 은 03:00 에 만료된 로그인 기록과 오래 안 쓴 계정을 정리한다.">

앱은 Django API 를 바로 부릅니다. 로그인 토큰은 폰의 Android Keystore 열쇠로 잠가 저장하고, 요청마다 `Authorization` 머리글에 실어 보냅니다. 열쇠는 Keystore 밖으로 나오지 않아 앱의 파일을 통째로 꺼내도 토큰을 읽을 수 없습니다.

Vercel 의 웹은 새 앱이 나간 뒤에도 내리지 않았습니다. Play 가 공개 주소를 요구하는 처리방침·약관·계정 삭제 안내와 메일에서 여는 이메일 변경 확인 링크가 여기 있고, 아직 업데이트하지 않은 옛 앱(TWA)도 이 웹을 띄웁니다. 웹에서는 화면 서버(Next.js)가 로그인 토큰을 자바스크립트로 읽을 수 없는 쿠키(httpOnly)에 들고 있다가 API 를 대신 부릅니다. 화면에 스크립트가 끼어들어도 토큰을 꺼내 갈 수 없습니다.

## 로컬에서 실행하기

필요한 것: Python 3.13, Node.js 22, Docker.

```bash
# DB
docker compose up -d

# 백엔드
python -m venv .venv
source .venv/Scripts/activate # Windows Git Bash. macOS·Linux 는 source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # 로컬은 DJANGO_SECRET_KEY 와 POSTGRES_* 만 채우면 뜬다
cd backend
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver

# 화면 (다른 터미널)
cd frontend
npm install
cp .env.example .env.local    # API_URL=http://127.0.0.1:8000
npm run dev
```

단어 데이터는 `backend/apps/vocab/management/commands/` 의 `seed_*` 명령으로 넣습니다.

## 테스트

```bash
cd backend && python manage.py test
cd frontend && npm test
```
