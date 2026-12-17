"""학습 기록.

한 판(QuizSession)과 그 안의 답(QuizAnswer), 그리고 하루를 대표하는
한 줄(DailyScore)로 이루어진다.

DailyScore 를 따로 두는 이유가 이 앱의 핵심이다. 꾸준함 점수는
"그날 가장 잘한 한 판 + 그날 일일공부" 로 하루에 상한이 있다. 판을 전부
더하면 90초짜리를 네 시간 돌린 사람이 한 달 꾸준히 한 사람을 하루 만에
앞지른다. 그래서 이 규칙을 코드가 아니라 표 구조에 담았다. 하루에 행이
하나뿐이라 어느 코드도 판을 더할 수 없다.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.db import models

from . import calendar_kst


class SessionKind(models.TextChoices):
    """판의 종류.

    자유 문제풀이만 최고점 순위표에 들어간다. 일일공부는 제한 시간도
    감점도 없어서 같은 자로 잴 수 없다.
    """

    FREE = "free", "자유 문제풀이"
    DAILY = "daily", "일일공부"


class QuizSession(models.Model):
    """한 판.

    끝난 판만 기록한다. 중간에 나간 판을 남기면 첫 문제만 맞히고 나가기를
    반복해 최고점을 올릴 수 있다.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="quiz_sessions",
        verbose_name="사용자",
    )

    kind = models.CharField(
        "종류", max_length=10, choices=SessionKind.choices, default=SessionKind.FREE
    )

    # 서버가 발급한 판 식별자. 같은 판을 두 번 제출해도 한 번만 기록되게
    # 막는 열쇠다. 판 상태는 서명 토큰에 담겨 오가므로, 이 값이 없으면
    # 끝낸 토큰을 그대로 다시 보내 기록을 여러 번 남길 수 있다.
    token_id = models.CharField("판 식별자", max_length=64, unique=True)

    started_at = models.DateTimeField("시작")
    finished_at = models.DateTimeField("종료")

    score = models.IntegerField("점수")
    answered = models.PositiveIntegerField("푼 문제")
    correct = models.PositiveIntegerField("맞은 문제")
    skipped = models.PositiveIntegerField("넘긴 문제", default=0)

    class Meta:
        verbose_name = "문제풀기 기록"
        verbose_name_plural = "문제풀기 기록"
        ordering = ["-finished_at"]
        indexes = [
            # 최고점 순위표가 이 조합으로 읽는다.
            models.Index(fields=["kind", "-score"]),
            # 내 기록·출석 조회.
            models.Index(fields=["user", "-finished_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} {self.finished_at:%Y-%m-%d} {self.score}점"

    @property
    def day(self):
        """이 판이 속한 날(한국 기준). 끝낸 시각으로 센다."""
        return calendar_kst.day_of(self.finished_at)


class QuizAnswer(models.Model):
    """판 안의 답 하나.

    틀린 문제 다시풀기가 이 표에서 나온다. 무엇을 이미 아는지도 알아야
    복습에서 빼므로 맞은 답도 남긴다.

    자유 문제풀이의 답만 여기 남는다. 일일공부는 DailyStudy 에 개수만 쌓는다.
    답마다 두 번 쓰지 않으려는 것이다(daily_study.py 첫머리 참고).

    복습 상태(ReviewState)는 일일공부도 갱신하므로, 여기 행이 없어도 복습에는
    들어간다. 틀린 문제 다시풀기는 이 표를, "이 단어를 아나" 는 ReviewState 를 본다.
    """

    session = models.ForeignKey(
        QuizSession,
        on_delete=models.CASCADE,
        related_name="answers",
        verbose_name="판",
    )

    # 문제 유형(meaning/term/description/blank/situation).
    # 값 목록은 vocab.quiz.QuizKind 에 있다. choices 로 묶지 않는 이유:
    # 유형이 늘 때마다 마이그레이션이 생기고, 여기서는 무엇이 왔는지
    # 남기기만 하면 된다.
    kind = models.CharField("문제 유형", max_length=20)

    # 정답이 단어인지 문장인지. 빈칸 문제는 문장을 보여주지만 답은 단어다.
    target_type = models.CharField("대상 종류", max_length=10)
    target_id = models.PositiveBigIntegerField("대상 id")

    is_correct = models.BooleanField("맞았나")
    is_skipped = models.BooleanField("넘겼나", default=False)

    # 문제를 받은 시각과 답한 시각의 차이. 클라이언트가 잰 값이 아니라
    # 서버가 계산한 값이다 - 받은 값을 쓰면 0 을 보내 항상 만점이 된다.
    elapsed_ms = models.PositiveIntegerField("걸린 시간(ms)")

    # 이 답으로 얻은 점수. +1 / 0 / -1.
    # 다시 계산할 수 있지만 저장한다 - 규칙이 바뀌어도 그때 준 점수가
    # 무엇이었는지 남아야 사용자에게 설명할 수 있다.
    score = models.SmallIntegerField("점수")

    class Meta:
        verbose_name = "답"
        verbose_name_plural = "답"
        indexes = [
            # 틀린 문제 다시풀기가 이 조합으로 읽는다.
            models.Index(fields=["session", "is_correct"]),
            models.Index(fields=["target_type", "target_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.target_type}:{self.target_id} {self.score:+d}"


class DailyScore(models.Model):
    """하루를 대표하는 한 줄.

    꾸준함 순위표는 이 표에서 점수가 남은 날을 사용자별로 센다(날 수가
    같으면 점수 합). 하루에 행이 하나뿐이라 몇 판을 하든 그날은 하루로
    세고, 그날 점수는 정해진 상한 안에 있다.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="daily_scores",
        verbose_name="사용자",
    )

    day = models.DateField("날짜(KST)")

    # 그날 자유 문제풀이 중 가장 높은 판의 점수. 판이 마이너스여도 그대로
    # 둔다 - 여기는 기록이고, 더할 때 0 으로 자르는 것은 total 쪽이다.
    #
    # 아직 한 판도 안 했으면 null 이다. 0 을 기본값으로 두면 "마이너스만
    # 낸 날" 과 "안 한 날" 이 구분되지 않아, 첫 판이 -3 일 때 그것을
    # 넣어야 할지 판단할 수 없다.
    best_free_score = models.IntegerField(
        "그날 최고 판 점수", null=True, blank=True, default=None
    )

    # 그날 일일공부로 얻은 점수(완주 보너스 포함). 일일공부는 하루 한 번이라
    # 최고를 고를 것이 없고 그대로 쌓인다.
    daily_study_score = models.IntegerField("그날 일일공부 점수", default=0)

    class Meta:
        verbose_name = "하루 점수"
        verbose_name_plural = "하루 점수"
        ordering = ["-day"]
        constraints = [
            # 하루에 한 줄. 이 제약이 곧 "하루 상한" 규칙이다.
            models.UniqueConstraint(
                fields=["user", "day"], name="learning_dailyscore_user_day_unique"
            ),
        ]
        indexes = [
            models.Index(fields=["user", "-day"]),
            # 주간 순위표가 날짜 범위로 읽는다.
            models.Index(fields=["day"]),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} {self.day} {self.total}점"

    @property
    def total(self) -> int:
        """그날 꾸준함 점수. 0 밑으로 내려가지 않는다.

        그날 판이 전부 마이너스일 수 있다. 그대로 더하면 열심히 한 날
        누적이 줄어든다. 판 화면은 긴장감을 위해 마이너스를 그대로 보여 주고,
        쌓을 때만 자른다.

        같은 식이 leaderboards.py 의 _streak_by_user 에 SQL 로도 있다.
        순위표는 DB 에서 상위 몇 명만 뽑는데, DB 는 이 property 를 모른다.
        이 식을 고치면 저쪽도 같이 고친다.
        """
        return max(0, (self.best_free_score or 0) + self.daily_study_score)


class RoundStep(models.Model):
    """판의 한 순번을 이미 처리했다는 표시.

    되돌리기(replay)를 막는다. 판 상태가 서명 토큰으로 오가서 옛 토큰을
    다시 보낼 수 있는데, 그대로 두면 답을 캐낸 뒤 되돌려 +1 을 확정하거나
    점수가 가장 높았던 시점을 골라 끝낼 수 있다. 자세한 것은 session.py.

    캐시가 아니라 표를 쓴다. 캐시(DatabaseCache)는 항목이 넘치면 스스로
    지운다(cull). 그러면 답하기를 반복해 캐시를 채워 자기 판의 표시를 밀어낸
    뒤 옛 토큰을 쓸 수 있다. 표는 우리가 지울 때만 지워지고, 유일 제약이
    원자성을 준다.

    쓰기 경로가 열리는 것(로그인 없이 행을 만든다)은 감수한다. 캐시도
    어차피 DB 쓰기였고, 요청 제한이 양을 묶는다. 오래된 행은 sweep 이 지운다.
    """

    round_id = models.CharField("판 식별자", max_length=64)
    step = models.PositiveIntegerField("순번")
    created_at = models.DateTimeField("만든 때", auto_now_add=True)

    # 이 순번에 받은 답("choice:12" 나 "skip")과 그때 돌려준 응답.
    #
    # 응답만 끊긴 사람(지하철)이 같은 토큰·같은 답을 다시 보내면 이 응답을
    # 그대로 돌려준다(session.answer). 새로 채점하지 않으므로 경과 시간도
    # 처음 것이다. 다른 답이면 지금처럼 거절한다 - 보기 넷을 동시에 보내
    # 맞은 것만 남기는 길은 유일 제약이 하나만 통과시키는 것으로 그대로 막힌다.
    #
    # 응답을 행과 한 INSERT 로 넣는다. 나중에 채우면 같은 답이 동시에 두 번
    # 왔을 때 진 쪽이 빈 응답을 보고 거절된다.
    #
    # 복습(review.py)은 쓰지 않아 빈 값이다. 응답에 판 토큰이 들어 있어 행이
    # 수 KB 가 된다(토큰은 압축해 서명한다, session._sign). 판 토큰 수명(10분)이
    # 지난 행은 판을 열 때 가끔(session._SWEEP_CHANCE)과 매일 정리
    # (daily_cleanup)가 지운다. 판이 뜸하면 하루까지 남는다.
    #
    # 돌려주는 응답은 처음 처리할 때 만든 것이다. 그 사이(최대 10분) 관리자가
    # 단어 검수를 취소해도 다시 보낸 사람에게는 그때의 정답·다음 문제가 나간다.
    # 이미 화면에 뜬 문제가 검수 취소로 사라지지 않는 것과 같은 범위다.
    #
    # choice 에 db_default 를 둔다. 이 칸을 모르는 코드(배포 중 잠깐 남는 옛
    # 서버, 백엔드를 되돌린 경우, 같은 로컬 DB 를 쓰는 다른 브랜치)가 행을 넣으면
    # 이 칸이 빠진 INSERT 가 된다. DB 에 기본값이 없으면 NOT NULL 에 걸리고,
    # 옛 _take_step 은 그 IntegrityError 를 되돌리기로 읽어 모든 답을 거절한다
    # (accounts.User.daily_length 와 같은 이유).
    choice = models.CharField(
        "받은 답", max_length=32, blank=True, default="", db_default=""
    )
    reply = models.JSONField("돌려준 응답", null=True, blank=True, default=None)

    class Meta:
        verbose_name = "판 진행 표시"
        verbose_name_plural = "판 진행 표시"
        constraints = [
            # 원자성이 여기서 나온다. 같은 순번을 동시에 가져가려 하면
            # 하나만 INSERT 에 성공한다 - 읽고 나서 쓰면 둘 다 통과한다.
            models.UniqueConstraint(
                fields=["round_id", "step"],
                name="learning_roundstep_round_step_unique",
            ),
        ]
        indexes = [
            # sweep 이 오래된 것부터 지운다.
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.round_id}#{self.step}"


class StudyLength(models.TextChoices):
    """일일공부 길이. 사용자가 시작할 때 고른다.

    실제 규칙은 시간이 아니라 문제 수다. 제한 시간이 없으므로 "5분" 은
    대략 그만큼 걸린다는 안내이지 마감이 아니다. 천천히 풀어도 불이익이
    없어야 매일 온다.
    """

    SHORT = "5m", "5분"
    MEDIUM = "10m", "10분"
    LONG = "30m", "30분"


# 길이별 문제 수와 완주 보너스.
#
# 보너스를 길이에 비례시키는 이유: 전부 같은 값이면 짧은 것을 고르는 쪽이
# 항상 이득이라 긴 선택지가 사실상 죽는다. 자기 사정에 맞춰 고르게 하려면
# 어느 것을 골라도 손해가 없어야 한다.
@dataclass(frozen=True)
class StudyPlan:
    """길이 하나의 구성.

    학습분 문제 수는 `chunk_size * chunk_count` 다. 따로 두지 않는 이유:
    두 값이 어긋나면(학습은 8개인데 학습분 문제가 9개) 마지막 문제를
    낼 곳이 없는데, 그게 판 중간에 드러난다.

    나머지(`total - chunk_size * chunk_count`)는 전체에서 낸다. 맨 뒤에
    몰아 둔다 - 중간에 섞으면 "방금 본 것" 이라는 약속이 깨져서, 틀렸을 때
    자기 탓인지 안 배운 것인지 구분할 수 없다.
    """

    total: int
    bonus: int
    chunk_size: int
    chunk_count: int
    # 문제를 다 푼 뒤 이어지는 개념 주제 수. 점수는 없고, 다 봐야 완주 보너스가 붙는다.
    topic_count: int = 0

    @property
    def from_study(self) -> int:
        """학습분 문제 수."""
        return self.chunk_size * self.chunk_count


# 길이별 구성. 학습분 비율은 75~80% 다.
#
#   5분   문제 10 = 학습분  8(2개씩 4묶음) + 전체 2   80%
#   10분  문제 25 = 학습분 20(5개씩 4묶음) + 전체 5   80%
#   30분  문제 40 = 학습분 30(5개씩 6묶음) + 전체 10  75%
#
# 묶음이 딱 떨어지게 잡았다. 안 떨어지면 마지막 묶음만 크기가 달라지고,
# 그걸 화면에 설명할 방법이 없다.
STUDY_PLANS: dict[str, StudyPlan] = {
    StudyLength.SHORT: StudyPlan(total=10, bonus=5, chunk_size=2, chunk_count=4, topic_count=1),
    StudyLength.MEDIUM: StudyPlan(total=25, bonus=10, chunk_size=5, chunk_count=4, topic_count=1),
    StudyLength.LONG: StudyPlan(total=40, bonus=25, chunk_size=5, chunk_count=6, topic_count=2),
}


class DailyStudy(models.Model):
    """오늘의 일일공부 한 줄. 진행 상태를 서버가 들고 있다.

    자유 문제풀이와 달리 토큰만으로는 안 된다. 자유 문제풀이는 그날 최고
    한 판만 세므로 나쁜 판을 버려도 결과가 같지만, 여기는 점수를 더하므로
    깎이는 판을 중간에 버리는 것이 이득이 된다. 끝내기를 클라이언트에
    맡기면 "마음에 안 들면 새로 시작" 할 수 있다.

    그래서 답할 때마다 여기에 쌓는다. 나가도 푼 만큼 남고, 다시 들어오면
    그 줄에서 이어 푼다(daily_study.resume). 하루 한 번이라 새로 시작할
    수는 없다.

    DailyScore 와 나눠 둔 이유: 저기는 순위표가 읽는 집계표다. 진행 상태를
    섞으면 "하루를 대표하는 한 줄" 이라는 뜻이 흐려지고, 순위표 쿼리가
    안 쓰는 칸을 함께 끌고 다닌다.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="daily_studies",
        verbose_name="사용자",
    )

    day = models.DateField("날짜(KST)")

    length = models.CharField(
        "길이", max_length=8, choices=StudyLength.choices
    )

    # 낼 문제 수와 완주 보너스. 시작할 때 길이로 정해 둘 다 고정한다.
    # STUDY_PLANS 를 나중에 바꿔도 진행 중인 판의 규칙이 안 바뀐다.
    #
    # 보너스만 런타임에 STUDY_PLANS 에서 읽으면, 9/10 을 푼 사람이 배포 한
    # 번에 다른 보너스를 받고, 길이 값을 지우면 보너스가 에러 없이 0 이 된다.
    total_questions = models.PositiveIntegerField("문제 수")
    bonus = models.PositiveIntegerField("완주 보너스", default=0)

    # 한 묶음에서 학습할 단어 수와 묶음 개수. 위 둘과 같은 이유로 판에
    # 저장한다. STUDY_PLANS 를 바꿔도 진행 중인 판은 옛 규칙으로 끝난다.
    #
    # 0 이면 학습 없이 문제만 푸는 옛 판(학습 단계가 생기기 전에 시작한 판)이고,
    # 지금 코드는 학습 단계를 건너뛴다. null 이 아니라 0 을 쓰는 이유는 이
    # 값으로 묶음 번호를 나눗셈으로 구하기 때문이다. null 이면 계산하는
    # 자리마다 분기가 생긴다.
    chunk_size = models.PositiveSmallIntegerField("묶음당 학습 단어", default=0)
    chunk_count = models.PositiveSmallIntegerField("묶음 수", default=0)

    # 지금까지 뽑은 묶음 수. 다음에 뽑을 묶음 번호이기도 하다.
    #
    # learned_ids 의 길이로 세지 않는다. 그렇게 하면 "길이는 항상
    # chunk_size 의 배수" 라는 불변식에 기대게 되는데, 그것을 강제하는
    # 자리가 없다. 묶음을 다 못 채우거나(후보 부족) 같은 묶음을 두 번
    # 이어붙이면 그 뒤 슬라이싱이 계속 밀려, 화면에 보인 카드와 다른
    # 단어로 문제가 나간다. 이 값은 조건부 UPDATE 로만 올린다.
    issued_chunks = models.PositiveSmallIntegerField("뽑은 묶음 수", default=0)

    # 학습으로 보여준 단어 id. 묶음 순서대로 이어 붙이므로, 몇 번째 묶음의
    # 것인지가 순서로 정해진다.
    #
    # 학습분 문제는 이 목록에서 낸다. 정답이 "지금 묶음에서 방금 본 것"
    # 안에서만 나와야 하기 때문이다. 저장하지 않으면 화면을 새로 열 때 다른
    # 단어가 뽑혀 방금 본 것과 문제가 어긋난다.
    #
    # 단어 id 만 담는다. 학습분 문제는 make_question(word_ids=...) 로 내는데
    # 그쪽이 Word 만 받는다(session.py). 문장이나 에러 메시지를 학습 대상으로
    # 넣으려면 여기를 [(종류, id), ...] 로 바꾸고 _study_scope 의 슬라이스를
    # 함께 고친다. 지금 모양에 문장 id 를 섞으면 Word 로 조회해 에러 없이
    # 빈 목록이 된다.
    #
    # 지금 (종류, id) 로 일반화하지 않는 이유는 슬라이스 계산에 분기가
    # 하나 늘기 때문이다. 그 계산이 이 기능에서 가장 틀리기 쉬운 자리다.
    learned_ids = models.JSONField("학습한 단어 id", default=list, blank=True)

    # 다음에 받을 순번. 답 하나가 이 값을 원자적으로 가져간다.
    #
    # 이게 없으면 같은 토큰으로 보기를 하나씩 다 넣어볼 수 있다. 첫 답의
    # 응답이 정답을 알려주므로, 옛 토큰에 그 답을 실어 다시 보내면 확실히
    # +1 이다. 진행 개수만 세서는 못 막는다. 진행 개수가 늘 때 맞힌 개수도
    # 같이 늘기 때문이다.
    #
    # session.py 는 같은 일을 RoundStep 표로 한다. 저기는 로그인 안 한
    # 사람도 풀어서 판마다 행을 만들 수 없었지만, 여기는 이미 하루 한 줄이
    # 있으니 칸 하나면 된다.
    step = models.PositiveIntegerField("다음 순번", default=0)

    # 이 순번에 낼 문제. 답하면 다음 문제로 덮인다.
    #
    # 한 순번에 문제 하나를 고정하려고 저장한다. 이게 없으면 화면을 새로
    # 열 때마다 문제를 다시 뽑는데, 순번은 답할 때만 오르므로 아는 문제가
    # 나올 때까지 다시 연 뒤 답할 수 있다. _take_step 은 "한 순번은 한 번만
    # 소비된다" 만 지키고 "한 순번에 문제는 하나다" 는 지키지 않는다. 지금은
    # 문제 발급이 순번 소비와 붙어 있어서 이 차이가 드러나지 않는다.
    #
    # 서명하지 않은 원본을 담는다. 화면에 나갈 때 daily_study 가 서명하고,
    # 여기 있는 값은 서버만 읽는다.
    question = models.JSONField("이 순번의 문제", null=True, blank=True)

    answered = models.PositiveIntegerField("푼 문제 수", default=0)
    correct = models.PositiveIntegerField("맞힌 문제 수", default=0)

    # 문제를 다 푼 뒤 아직 안 본 개념 주제 번호. 마지막 답에서 채우고(daily_study.answer),
    # 하나 마칠 때마다 뺀다. 판을 닫을 때 비어 있지 않으면 완주 보너스를 안 준다.
    #
    # 개념을 모르는 화면(웹, 옛 앱)으로 푼 판은 늘 비어 있어 지금까지와 똑같이 닫힌다.
    # db_default 는 배포 중 잠깐 남는 옛 서버가 이 칸 없이 넣는 행을 위한 것이다.
    topic_ids = models.JSONField("남은 개념 주제", default=list, db_default=[], blank=True)
    # 그날 나온 주제. topic_ids 와 같이 채우되 비우지 않는다. 다음 날부터 나온 지 오래된
    # 주제를 고르는 데 쓴다(topics.pick). TopicProgress 에 적으면 익히기 목록에 "1장째" 가 뜬다.
    topics_shown = models.JSONField("나온 개념 주제", default=list, db_default=[], blank=True)

    # 지금까지 얻은 점수. 맞히면 +1, 틀리면 0 이라 answered 와 별개로 둘
    # 이유는 없어 보이지만, 완주 보너스가 여기 더해진다.
    score = models.IntegerField("점수", default=0)

    finished_at = models.DateTimeField(
        "끝낸 때", null=True, blank=True, default=None
    )

    created_at = models.DateTimeField("시작한 때", auto_now_add=True)

    class Meta:
        verbose_name = "일일공부"
        verbose_name_plural = "일일공부"
        ordering = ["-day"]
        constraints = [
            # 하루 한 번. 이 제약이 곧 그 규칙이다 - 코드로 검사하면
            # 동시에 두 번 시작하는 경로가 열린다.
            models.UniqueConstraint(
                fields=["user", "day"], name="learning_dailystudy_user_day_unique"
            ),
        ]
        indexes = [
            models.Index(fields=["user", "-day"]),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} {self.day} {self.answered}/{self.total_questions}"

    @property
    def is_done(self) -> bool:
        return self.finished_at is not None



class TopicProgress(models.Model):
    """사람마다 개념 주제를 어디까지 봤는지. 주제의 글은 apps.concepts 에 있다.

    비우면 모두가 개념을 처음부터 다시 본다. 이 표를 모르는 옛 배포로 되돌릴 때의 주의는
    DEPLOY.md 에 있다.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="topic_progress",
        verbose_name="사용자",
    )
    topic = models.ForeignKey(
        "concepts.Topic",
        on_delete=models.CASCADE,
        related_name="progress",
        verbose_name="주제",
    )
    card = models.PositiveSmallIntegerField("본 카드(0부터)", default=0)
    # 끝까지 본 때. 다시 보기 시작해도 지우지 않고, 다시 끝까지 보면 그때로 바꾼다.
    done_at = models.DateTimeField("마친 때", null=True, blank=True)
    updated_at = models.DateTimeField("마지막으로 본 때", auto_now=True)

    class Meta:
        verbose_name = "개념 진행"
        verbose_name_plural = "개념 진행"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "topic"], name="learning_topicprogress_user_topic_unique"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} {self.topic_id} {self.card}"


class DailyPreview(models.Model):
    """일일공부를 시작하기 전에 미리 뽑아 둔 첫 묶음.

    홈의 오늘의 단어와 일일공부 첫 묶음은 같은 단어여야 한다(11-12 사용자
    결정). 달랐을 때 "오늘의 단어를 왜 보나, 공부량이 두 배" 라는 말을 들었다.
    11-23 부터 홈은 일일공부를 끝낸 뒤에만 단어를 보여서(그때는 오늘 배운 단어)
    시작 전에는 이 묶음이 화면에 안 나온다. 시작할 때 첫 묶음으로 쓰인다.
    그래서 홈을 열 때 첫 묶음을 미리 뽑아 여기 두고, 시작하면 이것으로 첫
    묶음을 낸다(daily_study.preview_words).

    DailyStudy 에 두지 않는 이유: 저기는 행이 있으면 "오늘 시작했다" 다
    (today_of, 하루 한 번 제약). 홈을 연 것만으로 그 행을 만들면 시작이
    "이미 시작했습니다" 로 막히고 화면이 진행 중으로 그린다.

    하루 한 줄이다. 동시에 홈을 두 번 열어도 (user, day) 유일 제약이 묶음을
    하나로 지킨다. 새날 줄을 만들 때 그 사람의 지난 줄은 지운다 - 시작한
    뒤로는 DailyStudy.learned_ids 를 보므로 지난 줄은 다시 읽을 일이 없다.

    통째로 비워도 된다. 다음에 홈을 열면 다시 뽑는다. 배포를 되돌리면 새 코드
    배포가 완전히 내려간 뒤 한 번 비운다 - 이 표를 모르는 옛 코드는 회원을
    지울 때 이 줄을 안 지워 외래 키에 걸린다(DEPLOY.md "배포 확인").
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="daily_previews",
        verbose_name="사용자",
    )
    day = models.DateField("날짜(KST)")

    # 뽑은 순서 그대로다. 홈은 첫 단어를 큰 카드로, 나머지를 아래 목록으로
    # 그리고, 시작하면 앞에서부터 묶음 크기만큼 쓴다.
    word_ids = models.JSONField("뽑은 단어 id", default=list, blank=True)

    created_at = models.DateTimeField("뽑은 때", auto_now_add=True)

    class Meta:
        verbose_name = "오늘의 단어(일일공부 첫 묶음)"
        verbose_name_plural = "오늘의 단어(일일공부 첫 묶음)"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "day"], name="learning_dailypreview_user_day_unique"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} {self.day} ({len(self.word_ids)}개)"


class ReviewState(models.Model):
    """한 사람이 한 항목(단어/문장)을 얼마나 익혔는지.

    표를 따로 두는 이유: 복습 대상은 QuizAnswer 만으로도 뽑을 수 있지만,
    "복습에서 연속 두 번 맞혔나" 는 그 표로 세면 사람마다 항목마다 과거
    답을 거슬러 봐야 한다. 항목 수만큼 스캔이 늘어 목록 한 번 그리는 데
    표 전체를 훑게 된다. 그래서 연속 횟수만 여기 들고 있는다.

    자유 문제풀이, 일일공부, 낱개 연습이 모두 이 표를 갱신한다. 셋 다
    record.bump_review_states 를 거치므로 규칙이 갈릴 자리가 없다. 낱개
    연습만 처음 맞힌 항목에 줄을 만들지 않는다(note_practice_answer).
    일일공부는 QuizAnswer 행을 안 남기지만(그쪽 docstring 참고) 복습
    상태는 남긴다. 답 하나하나를 보관하는 것과 "이 단어를 아나" 를
    갱신하는 것은 다른 일이다.

    어느 쪽도 streak 을 올리지 않는다. 연속은 복습 화면에서 확인한
    것만 센다(review.py). 문제풀이에서 맞힌 것으로 졸업하면 "복습했다"
    가 아니라 "우연히 나왔다" 가 된다.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="review_states",
        verbose_name="사용자",
    )

    # 무엇을 익히는 중인가. QuizAnswer 와 같은 (종류, id) 짝이다.
    # FK 로 묶지 않는 이유: 대상이 단어일 수도 문장일 수도 있어 한 칸에
    # 안 들어간다. 대상이 지워지면 이 줄은 고아가 되는데, 출제가 어차피
    # visible() 로 좁히므로 화면에는 안 나온다.
    target_type = models.CharField("대상 종류", max_length=10)
    target_id = models.PositiveBigIntegerField("대상 id")

    # 복습에서 연속으로 맞힌 횟수. 틀리면 0 으로 돌아간다.
    # 자유 문제풀이에서 맞힌 것은 여기를 올리지 않는다. 복습 목록을
    # 벗어나는 조건이라 복습으로 확인한 것만 센다.
    streak = models.PositiveSmallIntegerField("연속 정답", default=0)

    # 마지막으로 맞힌 시각. 여기서 7일이 지나면 "오래된 것" 이 된다.
    # 틀리면 갱신하지 않는다 - 틀린 것은 이미 다른 조건으로 뽑힌다.
    last_correct_at = models.DateTimeField("마지막 정답", null=True, blank=True)

    # 마지막으로 이 항목에 답한 결과. 목록에서 "틀린 것" 을 고르는 조건.
    is_wrong = models.BooleanField("마지막에 틀렸나", default=False)

    created_at = models.DateTimeField("만든 때", auto_now_add=True)
    updated_at = models.DateTimeField("고친 때", auto_now=True)

    class Meta:
        verbose_name = "복습 상태"
        verbose_name_plural = "복습 상태"
        constraints = [
            # 사람마다 항목마다 한 줄. 이 제약이 곧 그 규칙이다.
            models.UniqueConstraint(
                fields=["user", "target_type", "target_id"],
                name="learning_reviewstate_user_target_unique",
            ),
        ]
        indexes = [
            # 목록을 뽑는 조건 그대로. 틀린 것 먼저, 그다음 오래된 것.
            models.Index(fields=["user", "is_wrong", "last_correct_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} {self.target_type}:{self.target_id} streak={self.streak}"
