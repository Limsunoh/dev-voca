# 배포 메모

Railway 기준. 다른 플랫폼도 대부분 같은 값이 필요하다.

## 시작 명령

```
python backend/manage.py migrate --noinput && python backend/manage.py collectstatic --noinput && exec gunicorn --chdir backend config.wsgi --bind 0.0.0.0:$PORT --workers 2 --threads 4 --keep-alive 0
```

`exec` 는 셸을 gunicorn 으로 바꿔 끼운다. 없으면 셸이 남아 Railway 의 종료 신호(SIGTERM)를
받는데, 셸은 그것을 gunicorn 에 넘기지 않는다. 그러면 gunicorn 이 처리 중인 요청을 마치고
스스로 내려가지 못하고, 아래 Draining Seconds 가 다 지나 강제로 꺼질 때까지 기다린다.

`--keep-alive 0` 은 응답마다 연결을 닫는다. 스레드 방식은 기본으로 응답 뒤 연결을 2초
열어 두는데, 앞의 Railway 프록시가 그 연결을 다시 쓰다가 닫히는 순간에 걸리면 502 가 날 수
있다. 작업자 하나가 한 요청씩 받던 때는 늘 응답마다 닫았고 그 상태로 문제가 없었으므로 그대로
둔다(gunicorn workers/gthread.py 의 handle_request 가 keepalive 가 0 이면 닫는다). 같은 값을
새 연결이 첫 요청을 보내기까지 더 기다려 주는 시간으로도 쓰므로, 연결하고 5초 안에 요청을
보내지 않으면 끊긴다(gthread.py 의 DEFAULT_WORKER_DATA_TIMEOUT). Railway 프록시가 연결하자마자
보내는지는 확인하지 않았다. 다만 기본값 2초였어도 7초(기다리는 5초 + keep-alive 2초)에 끊겼으므로 0 때문에 새로 생긴 위험은
작다. 배포 뒤 502 나 응답 지연이 보이면 이 값부터 본다.

`--threads 4` 는 작업자(프로세스) 둘이 각각 스레드 넷으로 받게 한다. 없으면 한 번에
두 요청만 처리해서, Gmail 발송(최악 24초)처럼 오래 기다리는 요청 둘이 겹치면 그동안
다른 사람 요청이 다 멈춘다. 스레드로 바꿔도 되는지는 2026-11-12 에 봤다
(backend/config/tests_threads.py 가 같은 꼴로 동시에 부른다).

- 요청 중에 바뀌는 모듈 전역 값은 넷이다. 개념 소리의 `_rest_until`·`_disk_failed`·`_missing_logged`
  (`apps/concepts/audio.py`)와 이미 경고한 중계 비밀값 지문 `_WARNED`(`apps/accounts/throttles.py`)다.
  여러 스레드가 같이 써도 늦게 쓴 값이 남거나 기록이 한 번 더 남을 뿐이다. 정규식 등 `functools` 캐시(`lru_cache`, `cache`)는 스레드에 안전하다.
- 개념 소리는 두 작업자가 같은 디스크 폴더(`/tmp/devvoca-topic-audio`)에 둔다. 다른 이름으로 다 쓴 뒤
  바꿔 넣어, 다른 작업자가 반쯤 쓴 파일을 읽지 않는다(`_keep`).
- Gmail 은 보낼 때마다 새로 연결한다.
- DB 연결은 Django 가 스레드마다 따로 잡는다. 평소 최대 2 x 4 = 8개이고, 배포 중에는
  옛 배포 8개와 새 배포 8개가 겹쳐 최대 16개다(새 배포의 migrate 는 gunicorn 이 뜨기 전에 끝난다). Railway Postgres 기본 상한(100) 안이다.
- 오류 알림 메일은 횟수 세기를 자기 잠금으로 지키고, 로깅의 처리기 잠금은 일부러 쓰지
  않는다(error_mail.py 의 handle). 쓰면 메일 한 통을 보내는 동안(최악 24초) 같은
  프로세스의 다른 500 응답이 함께 멈춘다.
- 요청 제한(DRF 스로틀)은 카운터를 읽고 다시 쓰는 사이가 원자적이지 않다. 동시에 들어온
  요청은 같은 값을 읽어 하나로 세어질 수 있고, 동시에 받는 수가 2에서 8로 늘어 그
  틈도 커졌다. 한꺼번에 몰아 보내면 "1분에 10번" 이 그보다 느슨해진다.

스레드로 바꾸면 gunicorn 이 30초 넘은 요청을 끊지 않는다. 작업자 하나가 한 요청만 받을 때는
그 요청이 30초를 넘기면 작업자가 "멈췄다" 고 보고 다시 띄웠지만, 스레드 방식에서는 다른
스레드가 계속 살아 있다고 알린다. 오래 멈춘 요청은 스레드 여덟 개 중 하나를 붙잡고 있게
된다. 그래서 요청의 길이를 정하는 것은 호출마다 건 제한 시간이다. Gmail 은 단계마다 3초
(apps/accounts/gmail_api.py 의 TIMEOUT, 최악 24초), 구글 로그인은 단계마다 10초
(apps/accounts/google.py 의 TIMEOUT)다. DB 쿼리는 하나에 10초다. 행 잠금을 기다리는
시간도 여기 든다(statement_timeout, backend/config/wsgi.py 가 웹 서버에만 건다). 시작
명령의 migrate 와 정리 크론은 manage.py 로 돌아 상한이 없다. 관리자 화면의 일괄 처리도
10초에 걸리므로, 큰 표를 한꺼번에 고칠 때는 `railway ssh` 로 manage.py shell 에서 한다.
10초를 Railway 변수로 옮기지 않는다. 변수는 같은 시작 명령의 migrate 와 `railway ssh` 로
돌리는 manage.py 에도 들어가고, 정리 크론이 `${{web.…}}` 로 참조하면 그쪽에도 들어간다.
그러면 마이그레이션도 10초에 잘린다. 웹 서버를
ASGI 로 바꾸면 이 상한을 거는 코드도 `backend/config/asgi.py` 로 옮긴다.

**지금 시작 명령은 저장소가 아니라 서비스 설정에 있다** - Settings > Deploy >
Custom Start Command. 거기에 값이 있으면 `Procfile` 은 무시된다. 저장소의
`Procfile` 은 같은 내용을 적어두기만 한 것이고, 고쳐도 배포는 안 바뀐다.

현재 값 확인:

```
railway status --json    # serviceInstances ... startCommand
```

**`migrate` 가 그 한 줄 안에 들어 있어야 한다.** 빠지면 마이그레이션이
도는 곳이 하나도 없어진다. 대시보드를 고칠 때 같이 지우기 쉬운 자리다.

### 파이썬 버전

저장소 맨 위 `.python-version` 이 정한다. Railway 의 빌더(Railpack)도 CI 도 이 파일을
읽는다. 없으면 Railpack 이 자기 기본값을 써서, 기본값이 오르면 운영 파이썬도 말없이
바뀐다(2026-11-20 까지 그렇게 3.13 이 돌았다). 빌드 로그의 `python │ 3.13.x` 줄에서
무엇을 읽었는지 보인다.

### 배포 확인(Healthcheck)과 옛 배포 내리기

서비스 설정(Settings > Deploy)에 아래 값을 둔다. 모두 저장소 밖이라, 바꿨는지는
`railway status --json` 으로 확인한다.

`railway.toml` 로 저장소에 넣지 않았다. 같은 저장소에서 매일 정리(cron) 서비스도 빌드되어, 설정 파일 경로를
서비스마다 따로 지정하지 않으면 시작 명령과 확인 경로가 그 서비스에도 걸린다. 옮기려면
그것부터 맞춘다.

| 설정 | 값 | 하는 일 |
|---|---|---|
| Custom Start Command | 위 시작 명령 그대로(`exec gunicorn ... --threads 4 --keep-alive 0`) | 실제로 도는 값이다. Procfile 을 고쳐도 이걸 안 바꾸면 운영은 그대로다 |
| Healthcheck Path | `/healthz` | 새 배포가 이 주소에서 200 을 줄 때까지 옛 배포가 계속 받는다 |
| Draining Seconds | `30` | 옛 배포를 내릴 때 처리 중인 요청을 마칠 시간. 기본값은 0초라 그 자리에서 끊긴다 |

없을 때는 새 컨테이너가 켜지자마자 옛 것을 내려, 새 것이 migrate·collectstatic·
gunicorn 을 띄우는 동안(11-11 배포에서 3.5초) 들어온 요청이 실패했다. `/healthz` 는
`backend/config/healthz.py` 가 미들웨어 맨 앞에서 답한다. Railway 의 확인 요청은 http 에
Host 가 `healthcheck.railway.app` 이라 일반 뷰로 두면 400·301 이 된다.

**이제 migrate 가 옛 코드가 도는 중에 돈다.** 새 배포의 migrate 부터 확인이 끝날
때까지 옛 배포가 바뀐 DB 로 요청을 받는다. migrate 는 성공했는데 새 코드가 뜨다 죽거나
확인 제한 시간(기본 300초)을 넘기면 배포가 실패하고, 옛 코드가 바뀐 DB 위에서 다음
배포까지 계속 돈다. 그래서 마이그레이션은 옛 코드가 그대로 돌아도 깨지지 않게 짠다.

- 비어 있으면 안 되는(NOT NULL) 열을 더할 때는 `db_default` 를 준다. 옛 코드는 새 행을
  저장할 때 그 열을 빼고 보낸다(#173 의 RoundStep.choice). `makemigrations` 는 `default=`
  만 넣으므로 모델에 직접 적어야 한다. `null=True` 로 더하는 열은 그대로 괜찮다.
- `db_default` 가 `random()` 처럼 부를 때마다 값이 바뀌는 함수면, 열을 더할 때 Postgres 가
  기존 행마다 값을 새로 채우느라 표를 통째로 다시 쓰고 그동안 표를 잠근다. 단어·문장·일상
  표현의 `random_key`(vocab 0015)가 그렇다. 운영 표가 수천 행일 때는 순식간이지만, 수십만
  행이 된 뒤 비슷한 열을 더하면 그 표를 쓰는 요청이 그동안 기다린다. 또 행을 SQL 로 직접
  넣을 때 `random_key` 를 복사하거나 값을 정해 넣지 않는다. 키가 겹치거나 한쪽에 몰리면
  무작위 고르기가 늘 같은 몇 행만 뽑는다. 그 열은 빼고 넣어 DB 가 새로 채우게 한다.
- 열·표를 지우거나 이름을 바꾸는 마이그레이션은 옛 코드와 같이 돌 수 없다. 모델에서
  필드를 빼면 `makemigrations` 가 같은 배포에 열을 지우는 단계(`RemoveField`)를 만들고,
  옛 코드는 아직 그 열을 읽고 쓴다. 나눠 하려면 `SeparateDatabaseAndState` 로 손으로 쓴
  마이그레이션이 필요한데 이 저장소는 마이그레이션 손편집을 금지한다. 그런 배포는 짧은
  오류를 감수할지 사용자에게 먼저 묻는다.
- 제약(UniqueConstraint, CheckConstraint)을 새로 거는 것, 그리고 열을 고치는 `AlterField` 중
  비워 둘 수 없게 하거나(`null=True` 를 뺌) 길이를 줄이거나 형을 바꾸는 것도 같다. 옛 코드는 그 제약을
  모르고 어기는 값을 넣는다.
- 회원(User)을 가리키는 새 표도 조심한다. Django 의 `on_delete=CASCADE` 는 DB 가 아니라
  Django 가 지우는 것이라, 그 표를 모르는 옛 코드는 회원을 지울 때 그 줄을 남기고 외래 키에
  걸려 계정 삭제가 500 이 된다. 새 코드가 그 표에 줄을 쓴 뒤 옛 코드가 회원을 지우는 경우다
  (배포가 겹친 몇 초, 또는 이전 배포로 되돌렸을 때). 되돌릴 때는 새 코드 배포가 완전히
  내려간 뒤(옛 배포가 요청을 받기 시작하고 Draining 30초가 지난 뒤) 그 표를 한 번 비운다.
  그 전에 비우면 내려가는 새 코드가 받아 둔 요청으로 줄을 다시 쓴다. 옛 코드는 그 표에
  쓰지 않으므로 한 번이면 된다. 비워도 되는 표인지는 모델 docstring 에
  적는다. 지금은 `learning_dailypreview`(시작 전에 미리 뽑아 둔 일일공부 첫 묶음, 비우면 다음에 다시 뽑는다)가
  그렇다: `DELETE FROM learning_dailypreview;`
  `accounts_logintoken`(기기별 로그인 토큰)은 반대다. 비우면 로그인한 사람이 모두
  로그아웃된다. 이 표를 만든 배포가 도는 몇 초 동안 옛 코드가 받은 탈퇴는 500 이 된다
  (새 배포로 넘어간 뒤 다시 하면 된다). 이 배포 전으로는 되돌리지 않고 고쳐서 앞으로 간다.
  되돌리면 옛 코드가 토큰 있는 회원을 못 지워 탈퇴가 500 이 되고, 옛 코드는 옛 표
  (`authtoken_token`)만 읽는데 그 표는 11-13 에 지웠고 옛 코드의 migrate 가 빈 표로 다시
  만들므로 모두 로그아웃된다. 그 뒤 다시 지금 코드로 오면, 되돌린 동안 옛 코드가 그 표에
  쓴 행이 회원을 가리킨 채 남아 탈퇴가 외래 키에 걸린다. 넘어온 뒤
  `DROP TABLE authtoken_token;` 과 `DELETE FROM django_migrations WHERE app = 'authtoken';`
  을 다시 한다. 남은 행은 지금 코드가 읽지 않는 옛 토큰이라 그대로 지워도 된다(되돌린
  동안 로그인한 사람은 한 번 로그아웃된다).
- 로그인 이어 가기(`LoginToken.renew`, 2026-11-23) 전으로도 되돌리지 않는다. 새 프론트는 화면을
  처음 여는 순간 로그인 쿠키를 `토큰.발급시각` 꼴로 다시 쓴다(`frontend/src/lib/token-cookie.ts`).
  옛 프론트는 그 값을 통째로 토큰으로 보내 401 을 받고 쿠키를 지우므로, 프론트만 되돌려도
  (Vercel Instant Rollback) 그 사이 앱을 연 사람이 모두 한 번 로그아웃된다. 백엔드만
  되돌리면 지난 30일 동안 새 토큰으로 넘어간 옛 토큰이 모두 다시 통하고(옛 코드는 바뀐
  시각을 보지 않는다), 이어 가기 주소가 없어 proxy 가 화면마다 404 를 한 번씩 받는다
  (로그인은 유지되고 화면만 조금 늦다).
  머지 직후 Vercel 이 Railway 보다 먼저 뜨는 몇 분도 이 404 가 난다.
- 로그인 토큰을 지문으로 저장한 배포(accounts 0014~0016, 2026-11-25) 전으로도 되돌리지 않는다.
  0016 이 DB 의 토큰 원문을 sha256 지문으로 바꿔서 그 뒤 DB 와 백업에는 원문이 없다(배포 전
  백업 14일치에는 있다). 옛 코드는 원문으로 찾으므로, 백엔드를 되돌리면 로그인한 사람이 모두 한 번 로그아웃된다(칸 이름은
  `key` 그대로라 500 은 나지 않는다). 되돌린 동안 로그인한 사람의 토큰은 원문으로 들어가서,
  다시 지금 코드로 오면 그 사람들도 한 번 더 로그아웃된다. `migrate accounts 0013` 으로
  되돌리면 0016 의 되돌리기가 토큰을 모두 지운다(지문을 원문으로 되살릴 수 없고, 칸을 40자로
  줄이려면 64자 값이 없어야 한다). 이 배포 때도 migrate 가 끝나고 몇 초 동안은 옛 코드가
  요청을 받는다. 그때 온 로그인한 요청은 토큰을 못 찾아 401 이 되고, 그 요청이 이어 가기나
  내정보 버튼이었으면 화면 서버가 쿠키를 지운다. 그때 옛 코드로 로그인하거나 이어 받은
  토큰은 원문으로 들어가 새 코드가 찾지 못한다. 어느 쪽이든 그 사람은 다시 로그인하고, 남은
  원문 행은 발급 30일에 매일 정리가 지운다.
- 일일공부에 개념 주제를 이은 배포(learning 0010, 2026-12-17) 전으로도 되도록 되돌리지 않는다.
  `learning_topicprogress`(누가 어느 개념을 어디까지 봤는지)가 위에 적은 "회원을 가리키는 새
  표" 라, 옛 코드는 개념을 한 번이라도 본 회원을 못 지운다. 비우면 탈퇴는 되지만 모두가 본
  기록을 잃는다. 또 문제를 다 풀고 개념만 남긴 사람에게 옛 코드는 새 문제를 내는데, 그 답은
  모두 거절된다. 그 사람은 다음 날이 되어야 일일공부를 다시 할 수 있다.

### release: 는 쓰지 않는다

`release:` 로 적어둔 것은 실행되지 않았고, 실행되지 않았다는 신호도
없었다. 2026-08-13 에 `release: ... createcachetable` 이 그랬다 - 캐시
테이블이 한 번도 만들어지지 않아 구글 로그인이 배포 직후부터 500 이었다.
조회 API 는 멀쩡해서 배포 후 확인표가 초록이었다.

**배포마다 돌아야 하는 것은 시작 명령 한 줄에 넣거나, 마이그레이션으로
옮긴다.** 마이그레이션 쪽이 낫다 - 대시보드 값은 저장소 밖이라 빠져도
아무도 모른다.

### Procfile 을 고칠 일이 생기면

**주석을 넣지 않는다.** 2026-08-04 에 `#` 줄이 셸 명령으로 넘어가
`command not found` 가 반복됐다. 그때는 Custom Start Command 를 설정하기
전이라 Procfile 이 실제로 읽히고 있었다. 즉 "무시된다" 는 지금 설정
상태에서만 참이고, 설정을 지우면 다시 읽힌다. 설명은 이 파일에 적는다.

`collectstatic` 은 gunicorn 앞, 같은 줄에 둔다. 다른 컨테이너에서 모으면
거기서 만든 staticfiles/ 가 web 으로 전달되지 않는다.

### 레플리카를 늘릴 때

`migrate` 가 시작 명령 안에 있으므로 인스턴스마다 돈다. 2개 이상으로
올리면 동시에 돌아 한쪽이 `already exists` 로 죽을 수 있다(재시작하면
풀리지만 부팅이 한 번 실패한다). 늘릴 거면 그때 `migrate` 를 시작 명령에서
빼고 별도 단계로 옮긴다.

## 환경변수

시작 명령 하나가 마이그레이션부터 gunicorn 까지 다 하므로, 서비스에 한 번
넣으면 된다.

| 변수 | 값 | 없으면 |
|---|---|---|
| `DJANGO_SECRET_KEY` | 랜덤 50자 | 기동 실패 (의도된 가드) |
| `DJANGO_ALLOWED_HOSTS` | `xxx.up.railway.app` (스킴 없이) | 기동 실패 |
| `DJANGO_DEBUG` | `0` | 에러 페이지에 소스 노출. 가입·로그인 IP 제한도 사실상 꺼진다(DEBUG 면 1분 1000번) |
| `DATABASE_URL` | PostgreSQL 추가 시 자동 | 로컬 기본값을 침 |
| `RELAY_SECRET` | 무작위 긴 값. **Vercel 에도 같은 이름·같은 값** | 가입·로그인(구글 포함)과 로그인하지 않은 사람의 문제풀기·순위표·소리내어 읽기 IP 제한이 웹 사용자를 접속 IP 가 아니라 Next 서버의 주소로 묶어 센다 |
| `SECURE_HSTS_SECONDS` | `31536000`(1년) | 브라우저가 첫 접속을 http 로 할 수 있다. Admin 로그인을 가로채기 쉬워진다 |
| `FRONTEND_BASE_URL` | `https://dev-voca.vercel.app` (끝 슬래시 없이). **web 과 cleanup 둘 다** | 메일에 넣는 링크(이메일 변경 확인 등)가 기본값 `http://localhost:3000` 을 가리킨다. 오류 없이 "보냈습니다" 만 떠서 알아채기 어렵다 |
| `ANDROID_MIN_VERSION_CODE` | Android 앱이 쓸 수 있는 가장 낮은 versionCode(정수). 넣지 않아도 된다 | 기본값 3. 1~2100000000 의 정수가 아니거나 LATEST 보다 크면 기동 실패 |
| `ANDROID_LATEST_VERSION_CODE` | Play 에 공개된 versionCode(정수). 넣지 않아도 된다. 앱은 이 값을 쓰지 않는다 | 기본값 3. 1~2100000000 의 정수가 아니면 기동 실패 |

앱(2.0.0 부터의 Kotlin 앱)은 켤 때 `/api/app/version/` 을 부르고, 자기 versionCode 가 MIN
보다 작으면 업데이트 안내 화면만 보인다(backend/config/app_version.py). 기본값 3 은 Kotlin
앱의 첫 versionCode 다. 응답에 LATEST 도 실리지만 앱은 읽지 않는다(앱 저장소
`data/app/AppVersionApi.kt`). 업데이트하지 않은 폰의 옛 앱(웹을 감싼 TWA, versionCode 2)은
이 주소를 부르지 않는다.

- 새 버전을 낼 때 `ANDROID_LATEST_VERSION_CODE` 를 올리지 않는다. 앱이 읽지 않아 3 그대로
  둔다. MIN 을 3 보다 올릴 때만 LATEST 도 같이 올린다(아래).
- `ANDROID_MIN_VERSION_CODE` 는 옛 앱을 멈춰 세울 때만 올린다. LATEST 보다 크게 넣으면
  서버가 뜨지 않는다. Play 에 없는 버전을 요구하면 모든 사용자가 받을 업데이트가 없는 채로
  앱을 못 쓰게 되므로 막아 둔 것이다. 이때 Railway 는 옛 배포로 계속 받는다.
- MIN 과 LATEST 를 같이 틀리게 넣는 것은 못 막는다. 올리기 전에 그 버전이 Play 에 공개돼 있는지 본다.

화면(Vercel Production)에는 `API_URL`(백엔드 주소, `https://xxx.up.railway.app`)이 있어야 한다.
없으면 화면 서버가 백엔드를 부를 때마다 바로 오류를 낸다(frontend/src/lib/api/client.ts).

`SECURE_HSTS_SECONDS` 는 web 서비스에만 넣는다. 브라우저로 이 주소에 들어오는 것은 Admin
뿐이라(사용자 화면은 Next 가 서버에서 부른다) 그 로그인을 지키는 값이다. 하위 도메인까지
걸지 않는다(`SECURE_HSTS_INCLUDE_SUBDOMAINS` 기본 False). `up.railway.app` 의 다른 주소는
남의 서비스다. 2026-11-23 에 0 에서 1년으로 바로 올렸다. 짧은 값부터 켜는 이유는 https 가
흔들릴 때 되돌리려는 것인데, 이 주소의 https 는 Railway 가 늘 붙여 흔들릴 일이 없다.

`RELAY_SECRET` 은 Next 서버가 가입·로그인 요청(구글 로그인 포함, 2026-11-22 부터)과 로그인하지
않은 사람의 90초 한 판·낱개 연습 채점·순위표·소리내어 읽기 요청(2026-11-25 부터)에 싣는 값이다
(frontend/src/lib/client-ip.ts, backend/apps/accounts/throttles.py 의 client_ident). 백엔드는 이 값이 맞는 요청만 Next 에서 온 것으로 보고
Next 가 넘긴 접속 IP 로 센다. 2026-11-19(처리방침 v3 시행일)부터 센다.

나머지는 백엔드를 바로 부른 요청이다. Android 앱이 그렇게 부른다. 이런 요청은 Railway
앞단이 붙인 `X-Real-IP` 로 센다(throttles.py 의 edge_ip_bucket). 2026-12-08 에 운영에서
재 보니 Railway 는 사용자가 지어 보낸 `X-Real-IP` 와 `X-Forwarded-For` 를 덮어쓴다.
Railway 밖(로컬, 테스트)에서는 그 머리를 믿지 않고 바로 부른 요청 전부를 한 통에 담는다.

- "Railway 위" 인지는 `RAILWAY_PUBLIC_DOMAIN` 으로 가른다(settings 의
  `EDGE_CLIENT_IP_TRUSTED`). Railway 가 공개 도메인을 만든 서비스에 넣어 주는 변수라 위
  표에는 없다. 이 변수가 사라지면 오류 없이 앱 사용자 전원이 다시 한 통에 든다. 켜져
  있는지는 `railway ssh --service web -- python -c "import os;
  print(bool(os.getenv('RAILWAY_PUBLIC_DOMAIN')))"` 로 본다(2026-12-08 에 True).
- 덮어쓴다는 것은 Railway 문서에 없는 동작이라 Railway 가 바꿀 수 있다. 머리를 안 붙이게
  바뀌면 앱 사용자의 429 가 늘어 드러난다. 지어 보낸 값을 그대로 두게 바뀌면 정상
  사용자에게는 증상이 없고, IP 를 지어 보내 가입·로그인 제한을 피할 수 있게 된다. 그래서
  Railway 가 네트워크 쪽 변경을 알리거나 앱 버전을 낼 때 다시 잰다.
- 다시 재는 법: `git show 26c397b:backend/config/ip_probe.py` 로 임시 주소를 되살려
  배포한다(그 커밋에 테스트와 `urls.py` 연결도 있다). `?claim=<IP>&nonce=<아무 글자>` 를
  붙이고 `X-Real-IP` 를 지어 실어 부른 뒤, web 서비스 로그의 `ip-probe` 줄에서 지어낸
  IP 의 `pos` 가 -1 인지 본다. -1 이면 닿지 않은 것이다.
- 재서 지어낸 값이 닿으면 settings 의 `EDGE_CLIENT_IP_TRUSTED` 를 `False` 로 고정해
  배포한다. 그러면 바로 부른 요청이 예전처럼 한 통으로 돌아간다.

- 한쪽에만 넣거나 값이 다르면 웹 사용자는 접속 IP 가 아니라 Next 서버(Vercel)의 주소로
  세어진다. 여러 사람이 서버 주소 하나의 통을 나눠 써서, 가입이 통 하나에 한 시간 30건,
  구글 로그인이 한 시간 60건에 묶이고, 로그인하지 않은 사람의 판·순위표도 IP 하나 몫(계정
  한도의 20배, 답하기는 5배)을 나눠 쓴다. 서버 주소가 몇 개인지는 재지 않았다. 앱 사용자는
  영향이 없다.
  - 예전(2026-12-08 전)에는 이럴 때 모두가 한 통에 들어 가입이 한 시간 안에 사이트 전체로
    막혔고, 그래서 바로 드러났다. 이제는 통이 여럿이라 "가끔 429" 로만 보인다. 아래
    로그 줄이나 Vercel 의 환경변수 목록으로 확인한다.
  - 값이 다르면: 백엔드가 운영 로그에 `X-Next-Relay 비밀값이 맞지 않음(보낸 값 지문 ...)`
    을 남긴다(값은 안 찍고 지문 8자만, 지문마다 한 번). 같은 지문이 계속 나오면 Next 쪽
    값이 어긋난 것이니 두 곳 값을 맞춘다. 지문이 매번 다르면 머리를 지어 보내는 봇이다.
    지문은 프로세스마다 50개까지만 찍으므로, 봇이 먼저 50개를 채우면 그 뒤로는 재배포
    전까지 진짜 어긋남도 안 찍힌다(그래도 429 는 보인다).
  - Vercel 쪽에 값이 없으면: Next 가 머리를 아예 싣지 않아 로그가 안 남고 429 만 보인다.
    `cd frontend && vercel env ls production` 에 `RELAY_SECRET` 이 있는지 이름으로 본다.
- 바꿀 때는 두 곳을 같이 바꾸고, Vercel 은 환경변수를 바꾼 뒤 다시 배포해야 반영된다.
  값은 화면에 찍지 않는다. 2026-11-12 에는 무작위 값을 파일로 만들어 `vercel env add
  RELAY_SECRET production --sensitive < 파일`, `railway variable set RELAY_SECRET --stdin
  --service web --skip-deploys < 파일` 로 넣고 파일을 지웠다.
- 프론트를 이 기능 전 배포로 되돌리면(Vercel Instant Rollback) Next 가 비밀값을 싣지
  않아 같은 일이 생긴다.
- 로컬(DEBUG)은 RELAY_SECRET 도 Railway 앞단도 없어 전부 한 통에 들므로 settings 가
  테스트처럼 넉넉한 비율을 쓴다.

### 오류 알림 (Sentry)

Sentry 조직 `lim-sun-oh` 의 프로젝트 둘로 보낸다. 값이 없으면 Sentry 만 꺼지고 나머지는 그대로
돈다(Gmail 오류 메일은 Sentry 와 따로 계속 온다). 새 오류가 나면 Sentry 가 조직 멤버에게 메일을
보낸다(프로젝트를 만들 때 생긴 "high priority issues" 규칙).

| 어디 | 변수 | 값 |
|---|---|---|
| Railway `web` | `SENTRY_DSN` | `devvoca-backend` 프로젝트의 DSN |
| Railway `cleanup` | `SENTRY_DSN` | `${{web.SENTRY_DSN}}` (새벽 정리가 터져도 알림이 온다) |
| Railway `db-backup` | `SENTRY_DSN` | `${{web.SENTRY_DSN}}` (백업이 끝났다는 신호를 보낸다. 아래 "DB 백업" 절) |
| Railway `push` | `SENTRY_DSN` | `${{web.SENTRY_DSN}}` (공부 알림을 못 보내면 알림이 온다. 아래 "공부 알림" 절) |
| Vercel Production | `NEXT_PUBLIC_SENTRY_DSN` | `devvoca-frontend` 프로젝트의 DSN. 빌드 때 화면 코드에 박히므로 바꾸면 다시 배포 |
| Vercel Production | `SENTRY_AUTH_TOKEN` | Sentry 조직 토큰(소스맵 올리기 전용, sensitive). 없으면 소스맵만 안 올라가고 빌드는 된다 |

DSN 은 비밀값이 아니다(화면 코드에 그대로 실린다). `sentry dsn list lim-sun-oh/devvoca-backend`
로 다시 볼 수 있다. Preview 와 Development 에는 넣지 않는다. 미리보기 배포의 오류까지 섞인다.
무엇을 빼고 보내는지는 `backend/config/sentry.py` 와 `frontend/src/lib/sentry.ts` 머리 주석에 있다.

처리방침이 약속하는 Sentry 쪽 설정이 둘 있다. 코드가 아니라 Sentry 화면에서 정하는 값이라
프로젝트를 새로 만들거나 요금제를 바꾸면 같이 본다.
- 두 프로젝트 모두 Settings > Security & Privacy 의 IP 주소 저장 막기(Prevent Storing of IP
  Addresses)를 켠다(처리방침 2절 사목, 6절).
- 보관 기간은 무료 요금제(Developer) 기준 30일이다. 요금제를 바꾸면 처리방침 3절과 계정 삭제
  안내(`app/delete-account`)의 기간도 고친다.

앱이 부르는 백엔드가 살아 있는지는 Sentry 가 본다. `devvoca-backend` 프로젝트의 가동 감시(Uptime)
"앱 백엔드 가동" 이 1분마다 `web` 서비스의 `/healthz` 를 부른다. 앱은 Vercel 을 거치지 않고 이
주소를 직접 부르므로, 세 번 잇달아(3분) 응답이 없으면 앱 전체가 멈춘 것이다. 그때 Sentry 가
가동 중단 이슈를 만들고 위의 high priority 규칙이 메일을 보낸다(db-backup 이 안 끝났을 때와 같은 길).
- `/healthz` 는 DB 를 보지 않는다(`backend/config/healthz.py`). DB 만 끊기면 요청이 500 으로
  끝나 Sentry 오류 메일이 따로 온다. 이 감시가 잡는 것은 서버가 아예 응답하지 않는 경우다.
- Sentry 무료 요금제(Developer)에는 가동 감시가 하나뿐이고, 더 사려면 유료 요금제로 올려야 한다.
- 12-20 까지는 이 칸으로 Vercel 화면 서버를 5분마다 깨웠다(`devvoca-frontend` 의 "화면 서버
  깨우기", 꺼 둠). 앱이 Kotlin 으로 바뀌어 Vercel 을 거치지 않게 되면서 쓸모가 없어졌다. 게다가
  그 화면은 백엔드에 닿지 못해도 안내 문구를 그려 200 을 돌려주므로, 백엔드가 멈춰도 초록이었다.

SECRET_KEY 생성:

```
python backend/manage.py shell -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

마이그레이션에도 `ALLOWED_HOSTS` 가 필요한 이유: 마이그레이션은 HTTP 요청을
받지 않지만, Django 가 settings 를 통째로 로드하면서 가드에 걸린다. 즉 이 값이
없으면 gunicorn 이 아니라 그 앞의 `migrate` 에서 멈춘다.

## 배포 후 확인

| 경로 | 기대 |
|---|---|
| `/` | 404 (백엔드에 루트 페이지가 없다. 정상) |
| `/admin/` | 302 (로그인 화면으로 넘김. 넘긴 곳이 200) |
| `/api/vocab/` | 401 (로그인 없이 부르면 막는 것이 기본값이다. 정상) |
| `/api/vocab/words/` | 200 |
| `POST /api/accounts/google/` (본문 `{}`) | **400** (429 도 캐시는 친 것이다. 확인하는 사람의 IP 통이 찼다) |
| `POST /api/accounts/login/` (없는 계정) | **400** |

`/admin/login/` 이 200 인데 `/api/vocab/words/` 가 500 이면 vocab 마이그레이션이
안 돈 것이다 - 배포 로그의 `migrate` 부분을 본다.

**마지막 두 줄을 빼먹지 않는다.** 위 네 줄은 요청 제한을 거치지 않아
**캐시 테이블이 없어도 위의 기대값 그대로** 나온다. 2026-08-13 에 정확히 그래서
초록으로 착각했다. 여기서 500 이 나오면 캐시 테이블을 의심한다.

```
H=https://<호스트>
curl -so /dev/null -w "google %{http_code}\n" -X POST $H/api/accounts/google/ \
  -H "Content-Type: application/json" -d '{}'
curl -so /dev/null -w "login  %{http_code}\n" -X POST $H/api/accounts/login/ \
  -H "Content-Type: application/json" -d '{"email":"nobody@example.com","password":"x"}'
```

**본문을 저렇게 맞춰야 하는 이유**가 있다. 이 두 줄이 확인하는 것은 딱
하나 - throttle 이 캐시 테이블에 접근하는 데 성공했다(500 이 아니다).
그런데 throttle 은 캐시 키를 못 만들면 캐시를 안 건드리고 그냥 통과한다.

- `login/` 은 이메일로 키를 만든다. **`email` 이 없으면 이메일 키가 `None` 이라
  그 제한은 캐시를 안 친다** - 400 이 나와도 이메일 제한은 검증하지 않은 것이다.
  없는 계정으로 보내면 400 이면서 캐시는 확실히 친다. 2026-11-19 부터는 접속 IP
  제한(LoginIpThrottle)이 이메일과 상관없이 캐시를 친다.
- `google/` 은 바로 부른 요청도 접속 IP 로 세어 캐시를 치므로 `{}` 로
  충분하다(2026-11-22 부터 direct 한 통, 2026-12-08 부터 Railway 앞단이 붙인 IP). 그리고
  `{}` 면 코드 검사에서 먼저 400 이라 **구글로 실제 요청이 나가지 않는다.**
  `{"code":"x"}` 처럼 보내면 매번 구글에 실패 요청을 보내게 되고, 그때는
  키가 없거나 네트워크가 막혀도 똑같이 400 이라 의미를 읽을 수 없다.

**이 두 줄은 구글 로그인이 실제로 되는지는 증명하지 않는다.** 키가 비어
있어도 400 이다. 로그인이 되는지는 브라우저로 한 번 해봐야 안다.

## 계정 기능 첫 배포 (한 번만)

로그인 키를 username 에서 email 로 바꾸면서 사용자 모델을 갈아끼웠다
(`AUTH_USER_MODEL = "accounts.User"`). 이미 만들어진 DB 에는 **그냥
배포하면 마이그레이션이 시작하자마자 실패한다.**

```
django.db.migrations.exceptions.InconsistentMigrationHistory:
Migration admin.0001_initial is applied before its dependency
accounts.0001_initial on database 'default'.
```

Django 의 admin 앱이 사용자 모델에 의존하는데, 그 의존 대상이 바뀌면서
"admin 이 accounts 보다 먼저 적용됐다" 는 상태가 되기 때문이다. 코드로는
못 고치고 DB 쪽에서 풀어야 한다.

테스트는 매번 빈 DB 를 새로 만들어서 이 문제를 잡지 못한다.

### 순서가 중요하다

시작 명령의 `migrate` 가 gunicorn 앞에서 돈다. 즉 **DB 를 손보기 전에
배포하면 거기서 멈춰 컨테이너가 아예 뜨지 않는다.**

그리고 컨테이너가 못 뜨면 Railway 는 이전 이미지를 계속 서빙하므로,
그 상태에서 `railway ssh` 로 들어가면 **accounts 앱이 없는 옛 코드**에
붙는다. 거기서 `migrate` 를 쳐도 이 오류는 재현조차 안 되니 헷갈리지 말 것.

**DB 를 먼저 정리하고, 그다음 배포한다.**

### 방법 1: DB 를 비우고 다시 만든다

계정이 아직 없고 단어·문장은 시드로 복원되므로 이쪽이 짧다. 회원이 생긴 지금은 이
방법을 쓰지 않는다. 운영 DB 를 되돌릴 일이 있으면 아래 "DB 백업" 절을 본다.

**먼저 확인할 것**: 시드는 검수를 마친 항목만 넣는다. Admin 에서
`/admin/vocab/word/?is_reviewed__exact=0` 이 비어 있는지 보고, 검수 대기
중인 것이 있으면 그건 이 방법으로 사라지고 되돌릴 수 없다.

`flush` 로는 안 된다 — 테이블 구조와 `django_migrations` 기록이 남아
같은 오류가 이어진다. 스키마를 통째로 지운다.

```
railway connect Postgres
```

이 명령은 로컬에 `psql` 이 깔려 있어야 동작한다. 없으면 Railway
대시보드 > Postgres 서비스 > Data 탭의 쿼리 창에서 같은 SQL 을 친다.
```sql
DROP SCHEMA public CASCADE;
CREATE SCHEMA public;
```

그 뒤 배포하면 `migrate` 가 처음부터 돈다. 이어서:

```
railway ssh --service web "python backend/manage.py seed_words"
railway ssh --service web "python backend/manage.py seed_words_more"
railway ssh --service web "python backend/manage.py seed_words_launch"
railway ssh --service web "python backend/manage.py seed_exam_words"
railway ssh --service web "python backend/manage.py seed_word_aliases"
railway ssh --service web "python backend/manage.py seed_sentences"
railway ssh --service web "python backend/manage.py seed_sentences_more"
railway ssh --service web "python backend/manage.py mark_exam_scope"
railway ssh --service web "python backend/manage.py load_readings backend/apps/vocab/fixtures/readings_word.json --reviewed"
railway ssh --service web "python backend/manage.py load_readings backend/apps/vocab/fixtures/readings_sentence.json --kind sentence --reviewed"
railway ssh --service web "python backend/manage.py seed_phrases --reset"
railway ssh --service web
# 붙은 뒤 셸에서: /app/.venv/bin/python backend/manage.py createsuperuser
# 대화형 셸에서는 python 이 PATH 에 없다. 명령을 바로 넘기는 위 형태는 python 으로 된다.
```

**`seed_phrases` 를 빠뜨리면 일상영어 탭이 반만 돈다.** 개발 용어 갈래는
`seed_words` 로 채워져 정상인데 일상 표현 갈래만 "지금 낼 것이 없습니다" 가
뜬다. 화면이 안 깨지므로 배포 확인에서 그냥 지나치기 쉽고, 처음 들어온
사람은 탭 이름이 "일상영어" 인데 일상 표현이 없으니 고장으로 읽는다.

개념 글(`backend/apps/concepts/content/*.json`)은 배포에 같이 실리지만 DB 에는 저절로
들어가지 않는다. 배포가 끝난 뒤 공개할 번호를 적어 돌린다. 내용이 바뀐 글을 `--publish` 없이
넣으면 검수 대기로 내려가 화면에서 빠진다. 단어를 찾아 잇기 때문에 단어 시드보다 뒤에 돌린다.

```
railway ssh --service web "python backend/manage.py load_topics A09 --publish"
```

카드 소리(자막을 읽은 mp3)는 Railway 버킷 `devvoca-audio`(싱가포르)에 있고, 폰은 서버를 거쳐
받는다(`apps/concepts/audio.py`). web 서비스에는 버킷 값을 참조로 걸어 둔다. 값을 복사해 넣지
않으므로 버킷 열쇠를 바꿔도 다시 넣을 일이 없다.

| 변수 | 값 |
|---|---|
| `TOPIC_AUDIO_ENDPOINT` | `${{devvoca-audio.ENDPOINT}}` |
| `TOPIC_AUDIO_BUCKET` | `${{devvoca-audio.BUCKET}}` |
| `TOPIC_AUDIO_KEY_ID` | `${{devvoca-audio.ACCESS_KEY_ID}}` |
| `TOPIC_AUDIO_SECRET` | `${{devvoca-audio.SECRET_ACCESS_KEY}}` |

위 네 값 중 하나라도 비면 주제 상세의 `audio` 가 모두 null 이 되고 앱은 소리 없이 장면을
넘긴다. 글의 자막이나 speak(소리로만 읽는 말)를 고치면 소리를 다시 만들어야 한다. 안 만들면 그 카드만
소리가 빠진다. speak 도 글이라, 공개된 주제에 더하거나 고치면 `load_topics <번호> --publish` 로
다시 넣어야 화면에 남는다.
소리는 로컬에서 만든다. Azure 키 파일과 ffmpeg 가 있어야 하고, 버킷 열쇠는 화면에 찍지 않게
파이프로 넘긴다. 먼저 `--no-upload` 로 만들어 작업 폴더 `mp3/` 의 소리를 몇 장 들어 본다(낯선
말을 잘못 읽는 일이 있다). 괜찮으면 올리고, 고쳐진 `audio.json` 을 커밋해 배포한다.

```
cd backend
railway bucket credentials --bucket devvoca-audio --json |
  python manage.py topic_audio A09 --azure-env <키 파일> --work <작업 폴더>
```

운영 중인 DB 에 새 단어 묶음(`seed_words_launch` 같은 것)을 더할 때도 단어 시드,
`seed_word_aliases`, `mark_exam_scope` 순서로 한 번씩 돌린다. 표기와 정처기
표시는 이미 있는 단어에만 붙어서, 순서가 바뀌면 새 단어에는 빠진 채 화면에 나온다.

`seed_phrases` 는 여러 번 돌려도 안전하다. `--reset` 을 주면 소스와 맞추는데,
그때 **씨드가 넣은 행만** 손대고 Admin 에서 사람이 넣은 표현은 남긴다.

**이미 한 번 넣은 뒤 표현을 고친 커밋이 나가면 `--reset` 을 붙여 다시 돌린다.**

```
railway ssh --service web "python backend/manage.py seed_phrases --reset"
```

안 붙이면 없는 것만 더해서, 글자를 바꾼 표현(`I am lost` → `I'm lost`)은 옛
형태와 새 형태가 둘 다 남아 한 뜻에 두 표현이 출제되고, 뜻만 고친 표현은 옛
뜻 그대로다. `--reset` 은 Admin 에서 검수를 끈 표현을 다시 켜지 않는다. 단
**글자를 바꾼 표현은 새 행이라 검수된 채로 다시 들어온다**(옛 행은 지워진다).

**정처기 범위는 `seed_exam_words` 와 `mark_exam_scope` 가 채운다.**
`seed_exam_words` 는 정처기 범위인데 단어장에 없던 용어 15개를 더하고,
`mark_exam_scope` 는 이미 있는 단어와 문장에 과목 표시를 단다. 표시는 행이 있어야
붙으니 문장 시드까지 끝난 뒤에 돌린다. 둘 다 여러 번 돌려도 안전하다.

**`seed_word_aliases` 는 단어 시드 뒤에 돌린다.** 이미 있는 단어에 검색용 한글
표기("커밋, 커미트")를 채우는 명령이라, 단어가 없으면 "없음" 으로 건너뛴다.
정처기 용어도 표기가 있어 `seed_exam_words` 뒤에 둔다. 빠뜨려도 단어장 화면은
그대로이고 "커밋" 같은 한글 검색만 조용히 안 맞는다. 평소에는 빈 칸만 채워
관리자가 고친 표기를 덮어쓰지 않고, `--reset` 을 주면 명령 파일
(`seed_word_aliases.py`)의 값으로 덮어쓴다. 명령 파일에서 뺀 단어의 표기는
`--reset` 으로도 안 지워지니 관리자 화면에서 비운다.
Admin 에서 꺼 둔 표현의 글자를 소스에서 고쳤다면, 돌린 뒤 Admin 에서 다시 끈다.

**한글 발음은 `load_readings` 가 채운다.** 시드 명령에는 발음이 없어서, 빠뜨리면
단어·문장 화면에서 한글 발음만 에러 없이 안 보인다(2026-11 에 실제로 그랬다).
단어 이름과 문장 시드 키로 짝을 맞추므로 단어·문장 시드 뒤라면 순서는 상관없다.
위 블록의 두 줄을 돌리기 전에, 같은 줄을 `--reviewed` 대신 `--dry-run` 으로 먼저
돌려 채워질 건수가 파일의 항목 수와 같고 "찾지 못했습니다" 가 없는지 본다.
`--reviewed` 는 빈 DB 를 다시 만들 때만 붙인다. 이미 검수된 발음은 덮지 않지만,
Admin 에서 검수를 풀어 둔 줄은 파일 값으로 덮고 바로 화면에 내보내기 때문이다.
파일과 고치는 법은 `backend/apps/vocab/fixtures/README.md` 에 있다.

### 방법 2: 데이터를 살린다

단어·문장을 다시 넣기 싫을 때. admin 관련만 걷어내고 다시 만들게 한다.

```
railway connect Postgres
```

이 명령은 로컬에 `psql` 이 깔려 있어야 동작한다. 없으면 Railway
대시보드 > Postgres 서비스 > Data 탭의 쿼리 창에서 같은 SQL 을 친다.
```sql
-- 테이블을 지운다. 외래키만 떼면 이후 migrate 가 만들 스키마와 어긋나고,
-- 테이블을 남긴 채 마이그레이션 기록만 지우면 "이미 존재한다" 로 터진다.
DROP TABLE django_admin_log;
DELETE FROM django_migrations WHERE app='admin';
```

그 뒤 배포하면 accounts 가 먼저 적용되고, admin 이 뒤따르며
`django_admin_log` 를 `accounts_user` 참조로 새로 만든다.

옛 `auth_user` 계정은 넘어오지 않으므로 슈퍼유저를 다시 만든다.

```
railway ssh --service web
# 붙은 뒤 셸에서: /app/.venv/bin/python backend/manage.py createsuperuser
```

### 배포 후 확인

`auth_user` 테이블은 고아로 남지만 무해하다. 아래만 확인한다.

| 확인 | 기대 |
|---|---|
| `/admin/` 로그인 | 이메일로 로그인된다 |
| `/admin/accounts/user/add/` | 계정 추가 화면이 뜬다 |
| Admin 에서 단어 수정 후 저장 | 500 이 안 난다(로그 외래키 확인) |
| `/api/vocab/words/` | 200, 검수된 단어 수만큼(2026-11-24 기준 3,503개) |

## 캐시 테이블

로그인·가입·구글 로그인의 시도 횟수를 DB 에 센다. 테이블은 마이그레이션
(`accounts/0002_throttle_cache_table`) 이 만드므로 따로 할 일은 없다.
이미 있으면 그냥 넘어간다.

배포 명령에 `createcachetable` 을 넣지 않고 마이그레이션에 둔 이유:
배포 설정은 저장소 밖에 있어서 빠져도 아무 신호가 없다. 실제로 그렇게
났었다 - `release:` 줄에만 적혀 있었고, 그 줄은 실행되지 않았다.

프로세스 메모리를 쓰지 않는 이유: 워커마다 따로 세서 실제 한도가 워커
수만큼 늘어나고, 재시작하면 0 으로 돌아간다.

테이블이 없으면 조회·문제풀기는 멀쩡하고 **요청 제한이 붙은 곳만** 500 이
난다. 가입·로그인·구글 로그인·Admin 로그인, 비밀번호·이메일·프로필·사진
바꾸기, 순위표가 그렇다. 로그아웃과 `me/` 조회는 제한이 없어서 테이블이
없어도 멀쩡하다. 감지하려면 위 `## 배포 후 확인` 의 마지막 두 줄을 쳐야 한다.

### Admin 로그인이 429 로 막혔을 때

Admin 로그인은 이메일마다 한 시간에 10번까지다(`admin_login`). 그 이메일로 로그인에
성공한 브라우저는 기기 쿠키(`admin_device`, 180일)를 받고, 다음부터 그 브라우저의
시도는 이메일이 아니라 기기마다 한 시간에 10번으로 센다. 그래서 남이 관리자 이메일로
계속 틀린 비밀번호를 보내도, 전에 로그인해 본 브라우저는 막히지 않는다. 막히는 것은
처음 쓰는 브라우저(또는 쿠키를 지운 브라우저)다. 그 이메일의 횟수만
지우면 바로 다시 들어갈 수 있다. 반대로 쿠키가 있는 브라우저에서 직접 열 번 틀려
막혔으면 아래 명령으로는 안 풀린다. 그 브라우저의 `admin_device` 쿠키를 지우면 이메일
통으로 돌아가고, 아니면 한 시간을 기다린다. Git Bash 에서 돌린다(PowerShell 은 `\"` 를
따옴표로 읽지 않는다). `True` 가 찍히면 지운 것이고, `False` 면 이메일이 틀렸거나
이미 풀린 것이다.

```
railway ssh --service web "python backend/manage.py shell -c \"from django.core.cache import cache; from apps.accounts.throttles import AdminLoginThrottle as T, email_ident; print(cache.delete(T.cache_format % {'scope': T.scope, 'ident': email_ident('관리자 이메일')}))\""
```

이메일 키를 지웠는데도 막혀 있으면 전체 통이 찬 것이다. 기기 쿠키 없이 들어온 Admin
로그인 시도는 이메일과 상관없이 모두 한 통에서 한 시간에 30번까지다(`admin_login_total`,
2026-11-24 부터). 이메일을 바꿔 가며 끝없이 보내는 것을 막으려고 둔 통이라, 누가 아무
이메일로나 30번 보내면 처음 쓰는 브라우저의 Admin 로그인이 모두 한 시간 막힌다. 전에
로그인해 본 브라우저는 이 통을 타지 않는다. 아래 명령으로 지운다.

```
railway ssh --service web "python backend/manage.py shell -c \"from django.core.cache import cache; from apps.accounts.throttles import AdminLoginTotalThrottle as A; print(cache.delete(A.cache_format % {'scope': A.scope, 'ident': 'all'}))\""
```

계속 막히면 누군가 두드리고 있는 것이다. 운영 로그에서 `/admin/login/` 의
429 를 보고, 필요하면 관리자 이메일을 공개하지 않은 주소로 바꾼다.

테스트가 대신 봐주지 않는다. Django 테스트 러너가 테스트 DB 에 캐시
테이블을 알아서 만들어주기 때문에, 배포 절차에서 빠져 있어도 로컬은 늘
통과한다. `ThrottleCacheTableTest` 가 "테이블이 없으면 무엇이 죽는지"
까지는 고정하지만, **프로덕션에 실제로 적용됐는지는 확인표로만 안다.**

## 구글 로그인

환경변수가 **양쪽에** 필요하다. 한쪽만 넣으면 버튼은 보이는데 눌러도 안 된다.

| 어디 | 변수 | 왜 |
|---|---|---|
| Railway (백엔드) | `GOOGLE_CLIENT_ID` | 구글에 코드를 확인할 때 |
| Railway (백엔드) | `GOOGLE_CLIENT_SECRET` | 같이 보내야 한다. **프론트에는 넣지 않는다** |
| Vercel (프론트) | `GOOGLE_CLIENT_ID` | 구글 동의 화면 주소를 만들 때 |
| Vercel (프론트) | `APP_ORIGIN` | 아래 참고 |

`GOOGLE_CLIENT_ID` 는 **Android 앱 파일 안에도 들어 있다.** 이 값을 바꾸면 이미
깔린 앱의 구글 로그인이 모두 실패하고, 새 값을 넣은 앱을 다시 올려 사람들이
업데이트할 때까지 안 돌아온다.

`APP_ORIGIN` 은 `https://dev-voca.vercel.app` 처럼 스킴을 포함한 주소다.
없으면 요청에서 주소를 유추하는데, 프록시 뒤에서는 https 로 들어온 요청이
앱에는 http 로 보일 수 있다. 그러면 구글이 등록된 주소와 다르다며 거절하고,
사용자에게는 "구글 로그인을 마치지 못했습니다" 만 보여 원인을 찾기 어렵다.

### 구글 콘솔

Google Cloud Console > 사용자 인증 정보 > OAuth 클라이언트 ID(웹 애플리케이션)의
**승인된 리디렉션 URI** 에 아래를 등록한다. 글자 하나라도 다르면 거절당한다.

```
http://localhost:3000/api/auth/google/callback
https://dev-voca.vercel.app/api/auth/google/callback
```

첫 줄은 로컬 개발용이다. 도메인을 바꾸면 여기도 같이 바꾼다.

같은 화면의 **승인된 자바스크립트 원본** 에도 아래를 등록한다. 로그인·가입
화면의 구글 공식 버튼(GoogleButton, 폰 Chrome 에서 화면 아래 계정 창)은 이
목록에 있는 주소에서만 그려진다. 없으면 구글이 버튼을 0x0 으로 그리고, 화면은
구글 화면으로 가는 예전 링크를 그대로 보인다. 깨지지는 않지만 로그인 뒤 뒤로
가기가 구글 화면으로 가는 예전 문제가 남는다.

```
http://localhost
http://localhost:3000
https://dev-voca.vercel.app
```

로컬은 `127.0.0.1` 이 아니라 `localhost` 로 열어야 구글이 주소를 대조한다.

### 확인

| 확인 | 기대 |
|---|---|
| 로그인 화면의 구글 버튼 | 구글이 그린 "Google 계정으로 계속하기" 다. 우리 글씨의 "구글로 계속하기"(예전 링크)가 보이면 자바스크립트 원본 등록을 본다 |
| 폰 Chrome·앱에서 누름 | 화면 아래에서 계정 창이 올라오고 페이지를 떠나지 않는다 |
| 계정 선택 후 | 홈으로 오고 머리말에 이름이 뜬다. 홈에서 뒤로 한 번이면 앱이 닫힌다 |
| Admin 의 사용자 목록 | 그 계정이 보이고 비밀번호가 "사용 불가" 다 |

"구글 로그인을 마치지 못했습니다" 가 뜨면 이유는 Vercel 함수 로그에 있다.
`redirect_uri_mismatch` 면 위 URI 등록을, 500 이면 백엔드 로그를 본다.

## 정기 정리

`daily_cleanup` 명령이 네 가지를 한다.

- 마지막 이용에서 335일이 지난 회원에게 "30일 뒤 삭제" 메일을 한 번 보낸다.
  안내 뒤 30일이 지났고 그 사이 이용이 없으면 계정과 학습 기록을 지운다.
  관리자·검수자(`is_staff`)는 대상이 아니다.
- 수명이 다한 문제풀기 진행 표시(`RoundStep`)를 지운다.
- 수명이 다한 시도 횟수 행(`throttle_cache`)을 지운다.
- 발급하고 30일이 지난 로그인 토큰(`LoginToken`)을 지운다. 로그인 쿠키와 같은 길이라
  지워지는 토큰을 든 쿠키는 이미 끝났다. 처리방침 3절이 이 기간을 적고 있다. 쓰는 동안은
  화면 서버(`frontend/src/proxy.ts`)가 하루마다 새 토큰으로 바꿔 준다(`LoginToken.renew`).
  바뀐 옛 토큰은 새 토큰이 처음 쓰이고 1시간 뒤부터 인증에서 거절하지만, 이 정리는 발급
  30일이 돼서야 지운다. 그 사이 옛 토큰이 다시 오면 새어 나간 것으로 보고 그 로그인을 끊는 데
  쓴다.

**지우는 작업이라 기본은 미리 보기다.** `--apply` 를 줘야 메일을 보내고 지운다.

```
python backend/manage.py daily_cleanup            # 몇 건인지 세기만 한다
python backend/manage.py daily_cleanup --apply    # 실제로 보내고 지운다
```

하루 한 번 돌도록 Railway 의 Cron Schedule 에 등록한다. 웹 서비스와 같은 코드와
환경변수(`DATABASE_URL`, 아래 "메일 발송" 의 값 포함)를 쓰는 별도
서비스로 두고, 시작 명령은 `python backend/manage.py daily_cleanup --apply`,
일정은 `0 18 * * *`(UTC, 한국 새벽 3시)다. 처음 등록하기 전에 운영 DB 로 건수를 본다.

```
railway ssh --service web "python backend/manage.py daily_cleanup"
```

메일 값은 이메일 변경 확인 메일에도 쓰이니 웹 서비스에도
넣는다. 안내할 회원이 있는데 발송 계정이 비어 있거나 한 통도 못 보내면 명령이 실패로
끝난다. 안내할 회원이 없는 날은 계정이 비어 있어도 성공으로 끝나므로, 공개 직후에는
이메일 변경으로 메일이 실제로 나가는지 한 번 확인한다. 정지한 계정(`is_active=False`)은
자동으로 지우지 않는다.

**등록하지 않으면 1년 파기는 돌지 않는다.** 처리방침에 적힌 내용과 달라지므로
정식 공개 전에 등록한다.

정리가 실패하면(예외) Sentry 로 오류가 간다(daily_cleanup 의 `execute`). 아예 안 돌면 오류가 없으니,
다음 날 새벽 백업이 되살린 사본에서 정리가 지웠어야 할 행을 세어 알린다("DB 백업" 4번).
로그인 토큰은 정리가 멈춰도 30일이 지나면(바뀐 옛 토큰은 새 토큰이 처음 쓰이고 1시간 뒤) 인증에서 거절한다(SlimTokenAuthentication).

### 메일 발송 (Gmail API)

Railway 는 Hobby 요금제에서 바깥으로 나가는 SMTP 를 막는다. 앱 비밀번호
(`EMAIL_HOST_PASSWORD`)를 넣어도 연결이 안 된다. 그래서 운영은 Gmail API 로 HTTPS 를 써서 보낸다.
web 서비스와 정리 Cron 서비스 둘 다에 넷을 넣는다. Cron 쪽에 하나라도 빠지면 토큰 확인(아래)이 조용히 꺼진다.

| 변수 | 값 |
|---|---|
| `EMAIL_HOST_USER` | 보내는 Gmail 주소. 처리방침의 문의 주소와 같다 |
| `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET` | Google Cloud 프로젝트 `devvoca-mail` 의 "데스크톱 앱" 클라이언트 |
| `GMAIL_REFRESH_TOKEN` | 아래 명령으로 받는다 |

`devvoca-mail` 은 구글 로그인용 프로젝트와 따로 둔다. Gmail 보내기 권한은 구글 검수를 안
받은 권한이라, 로그인용 프로젝트에 섞지 않는다. 동의 화면은 "프로덕션" 으로 게시해 둔다.
"테스트" 로 두면 갱신 토큰이 7일 뒤에 풀린다.

갱신 토큰은 로컬 PC 에서 받는다. `.env` 에 클라이언트 ID·비밀을 넣고 돌리면 브라우저가 열린다.
보내는 Gmail 로 허락하면 `.env` 의 `GMAIL_REFRESH_TOKEN` 줄이 채워진다. 화면에는 값을 찍지 않는다.

```
python backend/manage.py gmail_token --sender 보내는주소@gmail.com
```

허락할 때 쓴 구글 계정이 보내는 주소가 된다. `--sender` 와 다른 계정으로 허락하면 `.env` 를
건드리지 않고 실패로 멈춘다. `--sender` 에는 Railway 의 `EMAIL_HOST_USER` 와 같은 주소를 넣는다.
명령은 Railway 값을 모르므로, 둘이 다르면 보내는 주소가 바뀐다. 로컬 `.env` 에는
`EMAIL_HOST_USER` 를 넣지 않는다. 넣으면 토큰이 있는 로컬 개발 서버가 실제 주소로 메일을 보낸다.

**토큰이 풀리는 경우는 둘이다.** 구글 계정 비밀번호를 바꿨을 때와, 6개월 동안 한 번도 안 썼을 때다.
풀리면 메일이 `invalid_grant` 로 실패한다. 이메일 변경은 웹 로그에, 정리 Cron 은 그 실행의 로그에
원인이 남는다. 위 명령을 다시 돌려 새 토큰을 Railway 에 넣는다. 6개월 쪽은 정리 Cron 이 막는다.
`daily_cleanup --apply` 가 안내할 회원이 없는 날 토큰을 한 번 써 보고, 풀렸으면 그날 실패로
끝난다. 그래서 정리 Cron 을 등록해야 이 확인도 돈다.

서버에서 메일을 보내지 않고 토큰만 확인하려면 아래를 Git Bash 에서 돌린다.

```
railway ssh --service web "python backend/manage.py shell -c 'from apps.accounts.gmail_api import check_token; check_token(); print(\"Gmail OK\")'"
```

실패하면 `GmailSendError` 와 함께 원인(`invalid_grant` 등)이 찍힌다.

## 공부 알림

`send_reminders` 명령이 매시 정각에 돈다. 모두에게 보내는 것이 아니라, 폰마다 고른 시각과
22시에만 보낸다. Android 앱(2.4.0 이상)에서 알림을 켠 폰마다 고른 시각(6~23시, 앱 기본 8시)에
오늘 일일공부를 아직 안 끝냈으면 "오늘의 공부" 알림을 보낸다. 22시에는 연속 기록이 끊길 참이면
연속 알림을, 그게 아니고 일일공부를 끝냈는데 복습이 한 판(20개) 이상 쌓였으면 복습 알림을
보낸다. 한 폰에 하루 두 번까지다. 고르는 규칙은 `backend/apps/push/reminders.py` 머리말에 있다.

로그인이 끝난 폰(로그아웃, 30일 미사용, 비밀번호·이메일 변경)의 줄은 같은 명령이 매시 지운다.
처리방침 3절의 "매시 정각에 하는 정리" 가 이 동작이다. 명령이 멈추면 이것도 멈춘다.

```
python backend/manage.py send_reminders            # 지금 시각에 보낼 폰 수만 센다
python backend/manage.py send_reminders --apply    # 실제로 보낸다
```

### Railway 서비스 `push`

`cleanup` 서비스를 복제해 만든다(같은 저장소, 같은 변수).

| 설정 | 값 |
|---|---|
| Custom Start Command | `python backend/manage.py send_reminders --apply` |
| Cron Schedule | `0 * * * *` (UTC 매시 정각. 한국 시간과 시 단위로 맞물린다) |
| 변수 | `cleanup` 과 같은 값에 `FCM_SERVICE_ACCOUNT_JSON` 을 더한다. 메일 변수(`GMAIL_*`, `EMAIL_HOST_USER`)는 쓰지 않는다 |

`FCM_SERVICE_ACCOUNT_JSON` 은 Firebase 콘솔(프로젝트 `devoca-fbd97`) > 프로젝트 설정 > 서비스 계정 >
"새 비공개 키 생성" 으로 받은 JSON 파일 내용 그대로다. 비밀값이라 이 서비스에만 넣는다. 파일은
저장소 밖에 둔다.

```
railway variables --service push --set "FCM_SERVICE_ACCOUNT_JSON=$(cat <받은 JSON 파일>)"
```

비어 있거나 구글이 거절하면 명령이 실패로 끝나고 Sentry 로 오류가 간다(`send_reminders` 의
`execute`). 열쇠를 콘솔에서 지우면 거절당하므로 새로 받아 넣는다. 열쇠는 받아 주는데 FCM 이
보내기를 거절하면(서비스 계정 권한, 꺼진 FCM API) 기기마다 "FCM 인증 거절" 오류가 Sentry 로
가고, 다른 Firebase 프로젝트의 열쇠라 모든 기기가 실패하면 둘 이상 실패하고 하나도 못 보낸
시각에 명령이 실패로 끝난다. 이 실패는 회원도 일으킬 수 있다. 한 사람이 두 폰에서 가짜
토큰으로 아무도 안 고른 시각을 켜면 두 기기가 모두 실패한다. 열쇠는 그대로인데 한 시각만
실패하면 이 경우다. 크론이 아예 안 돌면 오류가 없으니, 알림을 켠 폰으로 가끔 받는지 본다.

Railway 의 크론은 앞 실행이 아직 돌고 있으면 그 시각을 건너뛴다. 한 번은 몇 초면 끝난다.

## DB 백업

Railway 의 볼륨 백업(대시보드 Backups 탭)은 Pro 요금제에서만 켜진다. Hobby 에서 켜려고
하면 "Manual backups and backup schedules are only available for Pro workspaces" 로
거절된다. 그래서 2026-11-21 부터 백업 전용 서비스 `db-backup` 이 매일 `pg_dump` 를 뜬다.
처리방침 3·4·14절이 "매일, 14일 보관, Railway 싱가포르" 를, 6절이 "데이터베이스 백업
보관" 을 Railway 에 맡긴다고, 계정 삭제 안내가 "최대 14일" 을 적고 있으니 하나라도 바꾸면 그 문서부터 고친다(처리방침 개정이라 7일 전 공고).
Railway 를 Pro 로 올려 Railway 의 백업을 쓰게 되면 처리방침 3절의 "운영자가 꺼내 쓸 수
없으며" 를 고친다.

| 설정 | 값 |
|---|---|
| 이미지 | `postgres:18` (운영 DB 와 같은 큰 버전. `pg_dump` 는 서버보다 낮은 큰 버전으로는 못 뜬다. Railway 가 운영 DB 를 19 로 올리면 이것도 올린다) |
| 지역 | `asia-southeast1-eqsg3a` (싱가포르, 운영 DB 와 같다) |
| 볼륨 | `db-backup-volume` 을 `/backups` 에 |
| 변수 | `DATABASE_URL=${{Postgres.DATABASE_URL}}`, `BACKUP_KEEP_DAYS=14`, `SENTRY_DSN=${{web.SENTRY_DSN}}` |
| Cron Schedule | `30 17 * * *` (UTC, 한국 새벽 2시 30분. 3시의 정기 정리보다 먼저 떠서, 정리가 잘못 지우더라도 그 직전 상태가 남는다) |

시작 명령은 아래 한 줄이다. 순서는 이렇다.

1. 보관 기간이 지난 파일을 지운다. 크론 시각이 조금씩 흔들려도 14일을 넘기지 않게
   14일에서 3시간을 뺀 기준(`-mmin`)으로 본다. 맨 앞에 둔 이유: 뒤 단계가 실패하는
   날에도 "14일이 지나면 지운다" 는 약속이 지켜진다. 대신 실패가 14일 넘게 이어지면
   백업이 하나도 남지 않는다. 그래서 실패한 날은 메일이 오게 했다(5번).
2. `.part` 이름으로 뜬다.
3. 같은 컨테이너에 임시 Postgres 를 띄워 그 파일을 되살려 보고 표 몇 개의 행을 센다.
   통과해야 `.dump` 로 이름을 바꾼다. 그래서 `/backups` 의 `devvoca-*.dump` 는 모두 되살려
   본 파일이다. 되살리기가 실패하거나 단어가 0개면(빈 DB 를 뜬 것) 명령이 실패로 끝나
   Railway 의 배포 목록에 빨갛게 남고, `.part` 는 다음 실행이 지운다. 크론 서비스라
   재시도는 하지 않는다. 성공하면 로그에 `restore check words|sentences|users|answers:
   3503|5329|5|25` 같은 줄이 남는다. 이 줄의 표 이름(vocab_word 등)을 바꾸는
   마이그레이션을 하면 여기도 고친다.
   임시 Postgres 가 쓰는 `/tmp/pgcheck` 는 쓰기 전에 비운다(`find $d -mindepth 1 -delete`).
   Railway 는 같은 배포를 다음 날 다시 돌릴 때 컨테이너의 `/tmp` 를 지우지 않는다. 비우지
   않으면 새로 배포한 뒤 첫 실행만 되고 다음 실행은 `initdb: error: directory
   "/tmp/pgcheck" exists but is not empty` 로 멈춘다. 실패한 날은 Railway 가 다음 실행을
   새 배포로 띄워 다시 되므로, 백업이 하루씩 걸러 빠졌다(2026-11-26·28 새벽).
4. 되살린 사본에서 정기 정리(아래 "정기 정리", 매일 UTC 18:00)가 지웠어야 할 행을 센다.
   발급 31일이 지난 로그인 토큰과, 만료된 지 하루가 지난 시도 횟수 행이다. 전날 정리가
   돌았으면 둘 다 0 이다. 0 이 아니면 백업 파일은 그대로 저장한 뒤 명령을 실패로 끝내
   5번의 신호를 보내지 않는다. 로그의 `cleanup check stale rows: N` 이 그 수다. 정리
   크론에 따로 감시를 붙이지 않고 여기서 보는 이유: Sentry 무료 요금제(Developer)는 감시가
   하나뿐이고 더 살 수도 없다(요금제를 올려야 한다). 처리방침 3절의 "토큰은 발급 30일 뒤
   지운다", "시도 기록은 최대 1시간 뒤 매일 정리할 때 지운다" 가 지켜지는지를 직접 본다.
   정리가 멈춰도 그 사이 지울 행이 하나도 안 생겼으면 메일이 안 온다. 약속이 깨진 날에만
   온다. 정리 일정을 백업보다 앞으로 옮기거나 두 시각의 간격을 바꾸면 기준(31일, 하루)을
   다시 따진다. 기준은 이 검사가 정리(UTC 18:00)보다 먼저, 곧 백업이 30분 안에 여기까지
   온다는 전제다. 쿼리가 오류로 끝나면(표 이름 `accounts_logintoken`·`throttle_cache` 가
   바뀐 경우) 값이 `err` 가 되어 같은 길로 간다. 3번처럼 이 두 표 이름을 바꾸는
   마이그레이션을 하면 여기도 고친다.
5. 여기까지 통과하면 Sentry 의 감시 `db-backup`(devvoca-backend 프로젝트)에 "끝났다"
   신호(체크인)를 보낸다. 한국 새벽 3시 30분(UTC 18:30)까지 신호가 없으면 Sentry 가
   "Cron failure: db-backup" 이슈를 만들고, 위 "오류 알림" 절의 high priority 규칙이
   조직 멤버에게 메일을 보낸다. 명령이 중간에 실패해도, 멈춰서 안 끝나도, Railway 가
   아예 안 돌려도 신호가 없으니 같은 메일이 온다. 다음 날 백업이 성공하면 이슈는
   저절로 닫힌다. 이미지에 curl 이 없어 openssl 로 보낸다. 로그 끝의 `sentry check-in:
   HTTP/1.1 202 Accepted` 가 보냈다는 표시다. 이 줄의 뒤가 비어 있으면 백업은 됐고
   신호만 못 간 것이다. 그날도 메일은 온다.

명령 전체를 `timeout -k 60 50m` 으로 감쌌다. 한 번 멈춘 실행이 끝나지 않으면 Railway
는 다음 날 실행을 말없이 건너뛴다. 50분에 끊어 그날을 실패로 끝내고 다음 날은 다시
돌게 한다. 50분은 Sentry 가 기다리는 60분보다 짧게 잡았다. 성공한 날의 신호는 늘 그
안에 들어온다.

Sentry 감시 설정은 일정 `30 17 * * *`(UTC), 기다리는 시간(check-in margin) 60분, 실패
1번에 이슈, 성공 1번에 닫힘이다. 2026-11-22 에 체크인 요청으로 만들었다. Railway 의 Cron
Schedule 을 바꾸면 Sentry 의 Crons > db-backup 일정도 같이 바꾼다. 안 바꾸면 백업이
성공한 날에도 메일이 온다. 무료 요금제(Developer)는 감시가 하나까지라 정리 크론에는
따로 붙이지 않고 4번이 대신 본다.

**설정을 바꾼 뒤에는 Redeploy 가 아니라 새로 배포한다.** Railway 의 Redeploy 는 직전 배포를
만들 때의 설정(시작 명령 포함)으로 다시 돈다. 서비스 설정에서 시작 명령을 고쳐도 Redeploy
하면 옛 명령이 돈다. 2026-11-23 에 db-backup 이 그렇게 옛 명령으로 돌아 4번의 정리 감시가
빠진 채 매일 돌았다(로그에 `cleanup check stale rows:` 줄이 없었다). 대시보드의 Deploy 로
새로 배포하고, 다음 날 로그에서 그 줄을 확인한다.

```
timeout -k 60 50m sh -c 'set -eu; find /backups -name "*.part" -delete; find /backups -name "devvoca-*.dump" -mmin +$((BACKUP_KEEP_DAYS * 1440 - 180)) -print -delete; f=/backups/devvoca-$(date -u +%Y%m%dT%H%M%SZ).dump; pg_dump --dbname="$DATABASE_URL" --format=custom --file="$f.part"; d=/tmp/pgcheck; mkdir -p $d; find $d -mindepth 1 -delete; chown postgres $d; gosu postgres initdb -D $d -A trust >/dev/null; gosu postgres pg_ctl -D $d -o "-c listen_addresses=" -w start >/dev/null; gosu postgres createdb check; gosu postgres pg_restore -d check --no-owner --no-privileges --exit-on-error "$f.part"; n=$(gosu postgres psql -d check -Atc "select (select count(*) from vocab_word), (select count(*) from vocab_sentence), (select count(*) from accounts_user), (select count(*) from learning_quizanswer)"); echo "restore check words|sentences|users|answers: $n"; test "${n%%|*}" -gt 0; s=$(gosu postgres psql -d check -Atc "select (select count(*) from accounts_logintoken where created < now() - make_interval(days => 31)) + (select count(*) from throttle_cache where expires < now() - make_interval(days => 1))") || s=err; echo "cleanup check stale rows: $s"; gosu postgres pg_ctl -D $d -w stop >/dev/null; mv "$f.part" "$f"; ls -l /backups; df -h /backups; test "$s" -eq 0; k=${SENTRY_DSN#https://}; h=${k#*@}; h=${h%%/*}; r=$(printf "GET /api/${k##*/}/cron/db-backup/${k%%@*}/?status=ok HTTP/1.1\r\nHost: $h\r\nConnection: close\r\n\r\n" | timeout 30 openssl s_client -quiet -connect "$h:443" -servername "$h" 2>/dev/null | head -n 1); echo "sentry check-in: $r"'
```

### 되살리는 법

**먼저 고른다.** 대부분은 몇 줄만 살리면 되는 일이다(잘못 지운 단어, 잘못 고친 회원).
그때는 운영 DB 를 덮지 않는다(아래 A). 통째로 덮는 것(아래 B)은 운영 DB 를 쓸 수 없을
때만 한다. 덮으면 백업 뒤에 생긴 가입·학습 기록은 사라지고, 그 뒤에 탈퇴했거나 바꾼
것은 옛 상태로 되살아나 처리방침 3·4절과 어긋난다.

**준비(A·B 공통).** `db-backup` 의 Cron Schedule 을 비우고 시작 명령을 `sleep infinity`
로 바꿔 새로 배포한 뒤(Redeploy 가 아니라 Deploy. 아래 "설정을 바꾼 뒤에는" 참고) `railway ssh --service db-backup` 으로 들어간다. 크론 서비스는 도는 몇
초 말고는 꺼져 있어 그냥은 들어갈 수 없다. `ls -l /backups` 에서 쓸 백업을 고른다.
그동안은 백업이 돌지 않아 한국 새벽 3시 30분을 넘기면 Sentry 의 실패 메일이 온다.
예상한 메일이다.

**A. 몇 줄만 살리기.** 위 시작 명령의 3단계처럼 임시 Postgres(`check`)에 백업을 넣고,
필요한 행을 운영 DB 로 옮긴다. 열 이름을 모두 적어 옮긴다. `select *` 는 백업 뒤에 열이
바뀌었으면 맞지 않고, 열을 빼먹으면 DB 기본값이 없는 열(created_at 등)에서 NOT NULL
오류가 난다. 열 목록은 `\d vocab_word` 로 본다. `random_key` 는 빼고 넣어 DB 가 새로 채우게 한다(위 "배포 확인" 절의 마이그레이션
규칙과 같은 이유). 지운 행은 INSERT 로, 잘못 고친 행은 임시 표에 넣은 뒤 UPDATE 로 되돌린다. 예:
`gosu postgres psql -d check -c "\copy (select <random_key 를 뺀 열 목록> from vocab_word where id in (...)) to stdout" | psql "$DATABASE_URL" -c "\copy vocab_word (<같은 열 목록>) from stdin"`
회원 정보를 옮길 때는 지금 운영 DB 에 없는 회원(그 사이 탈퇴한 사람)을 되살리지 않는다.
끝나면 아래 "마무리" 로 간다.

**B. 통째로 덮기.**

1. 웹과 정리 크론을 멈춘다. 덮는 동안 요청이 들어오면 되살아난 탈퇴자가 순위표에
   보이고, 지운 로그인 토큰이 다시 통하고, 새 가입이 이미 쓰인 회원 번호를 받는다.
   - web: Healthcheck Path 를 비우고 시작 명령을 `python backend/manage.py migrate --noinput && sleep infinity` 로 바꿔 배포한다.
     Healthcheck 가 걸려 있으면 새 배포가 `/healthz` 에 답하지 못해 실패하고 옛 gunicorn 이
     계속 요청을 받는다. 배포 목록에서 새 배포가 Active 가 되고 Draining 30초가 지나 공개
     주소의 `/healthz` 가 응답하지 않는 것을 본 뒤 다음으로 간다. web 에는 `railway ssh`
     로 계속 들어갈 수 있다.
   - cleanup: 시작 명령을 `true` 로 바꿔 배포한다. 일정을 비우면 일반 서비스로 떠서
     정리가 바로 한 번 돌 수 있어서, 일정은 그대로 두고 아무것도 안 하게 한다.
2. 지금 상태를 뜬다. 잘못 덮었을 때 돌아올 자리이고 아래 5번의 기준이다. 이름이
   `devvoca-` 로 시작해 다른 백업처럼 정리되지만 아무 시각에나 만들어 하루 늦게 지워질
   수 있으니, 일이 끝나면 손으로 지운다.
   `pg_dump --dbname="$DATABASE_URL" --format=custom --file=/backups/devvoca-before-restore-$(date -u +%Y%m%dT%H%M%SZ).dump`
3. 스키마를 비우고 넣는다. `--clean` 은 백업에 있던 것만 지워 그 뒤에 생긴 표가 남고,
   그러면 migrate 가 "이미 있다" 로 실패한다. 넣다가 실패하면 2번 파일로 같은 명령을
   다시 돌린다. pg_trgm 같은 확장은 덤프 안에 있어 다시 생긴다.
   `psql "$DATABASE_URL" -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"`
   `pg_restore --dbname="$DATABASE_URL" --no-owner --no-privileges --single-transaction /backups/devvoca-<시각>.dump`
4. 코드와 스키마를 맞춘다. 그 백업 뒤의 마이그레이션이 사고의 원인이면 코드를 그 전
   커밋으로 되돌려 web 을 다시 배포하고, 아니면 지금 코드로 web 을 다시 배포한다. 1번의
   시작 명령이 다시 돌며 migrate 가 백업 뒤의 마이그레이션을 적용한다. 5번의 Django
   명령은 그다음에 한다. 스키마가 백업 때로 돌아간 채 지금 모델로 돌리면 실패한다.
5. 2번 파일을 임시 Postgres 에 넣어 기준으로 삼고, 운영 DB 를 맞춘다.
   - 로그인을 모두 끊는다: web 의 manage.py shell(대화형 `railway ssh` 에서는 python 이
     PATH 에 없으니 `/app/.venv/bin/python backend/manage.py shell`)에서 `LoginToken.objects.all().delete()`,
     `Session.objects.all().delete()`(관리자 화면 세션). 모두 다시 로그인한다.
   - 회원 번호 시퀀스를 2번 DB 의 `select last_value from accounts_user_id_seq` 값으로
     옮긴다(`select setval('accounts_user_id_seq', <그 값>)`). 덮으면 시퀀스도 백업 때로
     돌아가 번호가 다시 쓰인다.
   - 백업에는 있는데 2번에는 없는 회원(그 사이 탈퇴했거나 정리로 지운 사람)을 web 의
     manage.py shell 에서 `User.objects.filter(id__in=[...]).delete()` 로 지운다. SQL 로
     직접 지우지 않는다. Django 를 거쳐야 학습 기록까지 함께 지워진다.
   - 두 쪽에 다 있는 회원은 `accounts_user` 행과 그룹·권한 표(`accounts_user_groups`,
     `accounts_user_user_permissions`)를 2번의 것으로 맞춘다. 비밀번호, 이메일, 이름,
     사진, 정지·관리 권한처럼 그 사이 바꾼 값이 모두 옛 값으로 돌아가 있다. 2번의 행을
     임시 표로 `\copy` 한 뒤 `UPDATE ... FROM` 으로 덮는다. 두 회원이 이메일이나 이름을
     맞바꿨다면 고유 제약에 걸리니 그 둘은 하나씩 맞춘다.
   - 2번을 못 떴으면(운영 DB 가 이미 망가져서) 위 셋은 할 수 없다. 본인 탈퇴는 기록을
     남기지 않아 그 사이 탈퇴한 사람을 찾을 방법이 없다. 그 사람들이 되살아나 처리방침과
     어긋난다는 것을 알고 덮는다.
6. web 의 Healthcheck Path(`/healthz`)와 시작 명령(위 "시작 명령" 절), cleanup 의 시작
   명령을 원래대로 하고 배포한다. 그다음 "마무리" 로 간다.

**마무리(A·B 공통).** `db-backup` 이 아직 `sleep infinity` 인 동안 위 시작 명령 맨 앞의
지우기 `find` 를 손으로 한 번 돌린다(그동안 UTC 17:30 을 넘겼으면 그날 지울 파일이 남아
있다). 그다음 시작 명령과 Cron Schedule 을 위 값으로 돌려놓는다. 이걸 빼면 매일 백업과
14일 정리가 멈춘다.

같은 Railway 지역에 있으므로 운영자의 실수(잘못된 마이그레이션, 지운 데이터)는 막지만
Railway 지역 장애까지는 막지 못한다. 하루 파일은 2026-11 기준 2.6MB 라 14일치가 볼륨
5GB 의 1% 도 안 된다.

## 아직 안 한 것

- 레이트리밋 - 로그인·가입은 이메일 단위와 접속 IP 단위(2026-11-19 부터, Next 가
  비밀값과 함께 넘긴 IP)로 걸어뒀다. 로그인하지 않은 사람의 판·채점·순위표·소리내어
  읽기도 같은 IP 로 센다(2026-11-25 부터). 단어·문장 목록 같은 나머지 조회 경로는 모든
  요청이 Next 서버 하나로 보여 그냥은 IP 로 셀 수 없다. 필요해지면 그 경로에도
  lib/client-ip.ts 의 머리를 실어 같은 방식으로 센다.
- `ANTHROPIC_API_KEY` - AI 생성을 서버에서 돌릴 때만 필요. 로컬에서 돌려도 된다.
