# DeVoca

주니어 개발자를 위한 개발 영어 학습 앱입니다. 코드와 문서, 에러 메시지에서 마주치는 영어 단어와 문장을 익히고 문제로 확인합니다. 정보처리기사를 준비하는 사람도 대상입니다.

[Google Play 에서 받기](https://play.google.com/store/apps/details?id=com.devvoca.app)

<p>
  <img src="docs/images/home.png" width="200" alt="홈 화면. 오늘의 단어와 더 볼 단어 목록">
  <img src="docs/images/words.png" width="200" alt="단어장. 검색과 필터, 발음 기호와 한글 발음">
  <img src="docs/images/quiz.png" width="200" alt="단어 문제. 설명을 보고 단어를 고른다">
  <img src="docs/images/test-hub.png" width="200" alt="문제풀기. 90초 한 판, 순위표, 연습">
</p>

## 기능

- **익히기**: 개발 단어 10,985개와 문장 9,287개. 발음 기호, 한글 발음, 설명, 검색
- **문제풀기**: 낱개 연습, 90초 한 판, 순위표
- **일일공부**: 하루 공부량을 정해 매일 조금씩
- **복습과 오답 노트**: 틀린 것만 모아 다시 풀기
- **일상영어**: 문장을 소리 내어 읽고 발음 확인
- **개념**: 네트워크, 데이터베이스, 자료구조 같은 개발 개념 216주제. 그림이 한 장면씩 바뀌는 카드와 소리로 설명

## 기술

Django REST framework, PostgreSQL, Next.js, Android TWA. 백엔드와 DB 는 Railway, 화면은 Vercel 에서 돕니다. 기술 버전과 운영 구성, 설계에서 정한 것, 성능 측정 기록은 [docs/architecture.md](docs/architecture.md) 에 있습니다.

Play 의 앱은 2.0.0(2026-12-16)부터 Kotlin(Jetpack Compose)으로 다시 만든 앱이고, 코드는 별도 저장소에 있습니다. 새 앱은 Django API 를 바로 부릅니다. 아래 시스템 구조는 그 전의 웹을 감싼 앱(TWA) 기준입니다.

## 시스템 구조

<img src="docs/images/architecture.png" alt="시스템 구조. Android 앱(TWA)이 HTTPS 로 Vercel 의 Next.js 화면 서버를 부르고, 화면 서버가 로그인 토큰을 httpOnly 쿠키에 든 채 Railway(싱가포르)의 Django REST API 를 부르며, API 는 PostgreSQL 을 읽고 쓴다. 화면 서버와 API 의 오류는 Sentry 로 간다. Railway 에서는 매일 새벽 두 작업이 DB 를 다룬다. db-backup 은 02:30 에 pg_dump 로 백업해 새 DB 에 되살려 검사하고 14일 보관하며, cleanup 은 03:00 에 만료된 로그인 기록과 오래 안 쓴 계정을 정리한다.">

앱은 백엔드를 직접 부르지 않습니다. 화면 서버(Next.js)가 로그인 토큰을 자바스크립트로 읽을 수 없는 쿠키(httpOnly)에 들고 있다가 대신 부릅니다. 화면에 스크립트가 끼어들어도 토큰을 꺼내 갈 수 없습니다.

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
