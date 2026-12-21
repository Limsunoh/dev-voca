import random

from django.db import connection
from django.db.models import (
    Case,
    CharField,
    F,
    IntegerField,
    Q,
    QuerySet,
    Value,
    When,
)
from django.db.models.functions import MD5, Cast, Collate, Concat, Lower, Replace
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import (
    AllowAny,
    BasePermission,
    IsAuthenticatedOrReadOnly,
)
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.settings import api_settings

from apps.learning.record import note_practice_answer

from . import loose_search
from .models import DailyPhrase, LearningItem, PhraseScene, Sentence, SentenceKind, Word
from .pagination import ContentPagination
from .quiz import (
    TARGET_SENTENCE,
    TARGET_WORD,
    QuizKind,
    grade_answer,
    make_blank_question,
    make_for_word,
    make_question,
    make_situation_question,
    sign_question,
)
from .sampling import pick_pooled
from .serializers import (
    QuizSentenceSerializer,
    QuizWordSerializer,
    SentenceDetailSerializer,
    SentenceListSerializer,
    WordDetailSerializer,
    WordListSerializer,
    visible_reading,
)
from .talk import (
    KIND_DEV,
    KIND_PHRASE,
    KIND_WORD,
    clean_heard,
    is_speakable,
    sign,
    unsign,
)
from .talk import grade as grade_heard
from .throttles import PracticeGradeThrottle, TalkGradeThrottle, TalkQuestionThrottle


def can_review(user) -> bool:
    """검수 권한 판정.

    조회 범위(get_queryset)와 쓰기 권한(CanReview)이 이 함수 하나를 본다.
    판정이 두 곳으로 갈리면 한쪽만 바뀌었을 때 어긋난다. 예를 들어 쓰기만
    superuser 로 좁히면 일반 staff 가 미검수 단어를 계속 조회하게 된다.
    """
    return user.is_authenticated and user.is_staff and user.is_active


class CanReview(BasePermission):
    """검수자만 통과. IsAdminUser 와 달리 is_active 까지 본다."""

    message = "검수 권한이 필요합니다."

    def has_permission(self, request, view) -> bool:
        return can_review(request.user)


class ReadableOrdering(filters.OrderingFilter):
    """글자 필드 정렬을 사람이 읽는 알파벳 순서로 바꾼다.

    어느 필드가 글자 필드인지는 뷰가 text_ordering_fields 로 정한다
    (WordViewSet 은 term). 다른 콘텐츠 타입은 그 뷰에 한 줄 더하면 된다.

    DB 기본 정렬은 환경마다 다르다. 로컬 postgres:16-alpine 은 바이트 순서라
    대문자로 시작하는 약어(API, CPU)가 소문자 단어보다 전부 앞에 오고,
    운영·CI 의 glibc Postgres 는 대소문자를 섞되 띄어쓰기를 무시한다
    ("code review" 와 "codebase" 의 순서가 갈린다).

    그래서 소문자로 바꾼 값을 바이트 순서("C" 콜레이션)로 비교한다. 어느
    DB 에서든 같은 주소가 같은 순서를 낸다(영문 용어 기준이다. ASCII 밖
    글자는 DB 마다 lower 결과가 다를 수 있다). SQLite 는 기본이 바이트
    순서라 콜레이션을 따로 걸지 않는다(SQLite 에는 "C" 가 없다).

    비용: 계산한 값으로 정렬하므로 인덱스를 못 쓰고 조건에 맞는 행 전체를
    정렬한다. 지금 규모(수백 건)에서는 문제가 없고, 수만 건을 넘으면
    소문자 값에 맞춘 인덱스를 따로 둬야 한다.

    대소문자만 다른 두 값(Go, go)은 원래 값을 같은 바이트 순서로 한 번 더
    비교해 순서를 하나로 정한다. 페이지를 넘길 때 같은 항목이 겹치거나 빠지지
    않게 하려는 것이다.
    """

    def filter_queryset(self, request, queryset, view):
        ordering = self.get_ordering(request, queryset, view)
        if not ordering:
            return queryset

        text_fields = getattr(view, "text_ordering_fields", ())

        bytewise = connection.vendor == "postgresql"
        keys = []
        for field in ordering:
            name = field.lstrip("-")
            if name not in text_fields:
                keys.append(field)
                continue
            lowered = Collate(Lower(name), "C") if bytewise else Lower(name)
            raw = Collate(name, "C") if bytewise else F(name)
            for key in (lowered, raw):
                keys.append(key.desc() if field.startswith("-") else key.asc())
        return queryset.order_by(*keys)


class CappedSearchFilter(filters.SearchFilter):
    """검색어를 앞에서부터 MAX_TERMS 낱말까지만 쓴다.

    SearchFilter 는 낱말마다 검색 칸 넷을 LIKE 로 묻고 순위 계산(_rank_by_search)도
    낱말마다 붙인다. 낱말 수에 상한이 없으면 `?search=a b c ...` 처럼 수천 낱말을 보내
    쿼리 하나를 10초 상한까지 돌릴 수 있었다. 사람이 찾는 말은 몇 낱말이다.

    view.loose 가 참이면 붙여 넣은 에러로 찾는다(loose_search.closest). 그때 낱말 상한은 그쪽
    MAX_TERMS 를 따른다.
    """

    MAX_TERMS = 10

    def get_search_terms(self, request) -> list[str]:
        return super().get_search_terms(request)[: self.MAX_TERMS]

    def filter_queryset(self, request, queryset, view):
        # 보통 검색이 0건이라 다시 묻는 길(SentenceViewSet.list)이면 붙여 넣은 에러로 찾는다.
        if getattr(view, "loose", False):
            pasted = request.query_params.get(self.search_param, "")
            found = loose_search.closest(queryset, view.search_fields[0], pasted)
            return queryset.none() if found is None else found
        return super().filter_queryset(request, queryset, view)


class LearningItemViewSet(viewsets.ModelViewSet):
    """학습 콘텐츠(단어/문장) 공용 베이스.

    검수 게이트와 쓰기 권한은 콘텐츠 타입이 달라도 규칙이 같다. 도메인마다
    복사해두면 한쪽만 고쳤을 때 어긋나고, 그 어긋남이 곧 미검수
    노출이다. 규칙을 여기 한 곳에 둔다.

    상속하는 쪽이 정할 것:
        model             - 조회 대상
        list_serializer   - 목록용
        detail_serializer - 상세/생성/수정용
        search_fields     - 앞 두 칸은 제목과 뜻 순서로 둔다(_rank_by_search)
        alias_field       - 제목과 같은 순위를 줄 표기 칸. 없으면 None
    """

    permission_classes = [IsAuthenticatedOrReadOnly]
    alias_field: str | None = None
    filter_backends = [DjangoFilterBackend, CappedSearchFilter, ReadableOrdering]
    # 번호만 정렬하고 뒤쪽 절반은 거꾸로 읽으며 개수를 기억하는 쪽 나누기(pagination.py).
    pagination_class = ContentPagination
    # is_exam·exam_subject 로 정처기 범위를 좁힌다.
    #
    # 두 파라미터의 오류 처리가 다르다. exam_subject 는 choices 라 없는
    # 값이면 400 인데, is_exam 은 DjangoFilterBackend 가 true/True/1 과
    # false/0 만 알아듣고 나머지(yes·on·2·abc)는 필터를 무시해 200 에 전체
    # 목록을 준다. 화면은 "true" 하나만 통과시키므로 그 경로로는 안 걸리고,
    # API 를 직접 부르는 쪽에서만 드러난다.
    filterset_fields = ["category", "difficulty", "is_exam", "exam_subject"]

    model: type[LearningItem]
    list_serializer: type[serializers.ModelSerializer]
    detail_serializer: type[serializers.ModelSerializer]

    def get_queryset(self) -> QuerySet:
        """사용자에게는 검수된 항목만 보인다.

        관리자는 검수 전 항목까지 봐야 검수를 할 수 있으므로 전체를 준다.
        이 분기가 이 API 의 핵심 규칙이고, 근거는 CLAUDE.md 의 검수 규칙이다.
        """
        if can_review(self.request.user):
            return self.model.objects.all()
        return self.model.objects.visible()

    def filter_queryset(self, queryset: QuerySet) -> QuerySet:
        """검수자에게는 검수 대기를 앞에 모아 준다.

        get_queryset 에서 order_by 를 걸면 소용이 없다. OrderingFilter 가
        그 뒤에 돌면서 order_by 를 새로 갈아끼우기 때문이다(ordering
        기본값이 항상 있어서 무조건 덮어쓴다).

        그래서 필터가 다 끝난 뒤에 정렬 키를 앞에 덧붙인다. 사용자가 고른
        정렬은 뒤에 남아 그대로 작동한다.

        맨 끝에는 pk 를 붙여 같은 값이 없는 순서로 만든다. ?ordering=difficulty
        처럼 칸 하나만 고르면 같은 난이도끼리 순서가 정해지지 않는다. 그러면
        쪽 나누기(ContentPagination)가 뒤쪽 쪽을 거꾸로 읽을 때 쪽 경계에서
        항목이 겹치거나 빠진다.
        """
        queryset = super().filter_queryset(queryset)
        queryset = self._shuffle(queryset)
        queryset = self._rank_by_search(queryset)
        keys = list(queryset.query.order_by) or list(queryset.model._meta.ordering)
        if can_review(self.request.user):
            keys.insert(0, "is_reviewed")
        if not keys or keys[-1] not in ("pk", "-pk", "id", "-id"):
            keys.append("pk")
        return queryset.order_by(*keys)

    def _rank_by_search(self, queryset: QuerySet) -> QuerySet:
        """검색 결과를 제목이 맞는 것부터 놓는다.

        검색은 설명까지 뒤지는데 순위가 없으면 제목이 정확히 맞는 항목도
        알파벳 순서에 밀린다. 제목 일치, 제목 앞부분, 제목 포함, 뜻 포함,
        나머지 순으로 놓고 같은 순위 안에서는 기존 순서를 둔다.

        정렬을 직접 고른 요청은 건드리지 않는다. 낱말은 SearchFilter 와 같은
        규칙으로 쪼갠다. 안 그러면 따옴표나 쉼표가 낀 검색어에 순위가 안 걸린다.

        "커밋" 처럼 소리로 옮긴 말은 제목에도 뜻에도 없다. alias_field 를 둔
        목록은 그 칸의 항목 하나를 제목과 같게 친다.
        """
        if self.request.query_params.get("ordering"):
            return queryset

        terms = [t for t in CappedSearchFilter().get_search_terms(self.request) if t]
        if not terms:
            return queryset

        phrase = " ".join(terms)
        title, meaning = self.search_fields[:2]
        exact = Q(**{f"{title}__iexact": phrase})
        prefix = Q(**{f"{title}__istartswith": phrase})
        contains = Q(*[(f"{title}__icontains", t) for t in terms])
        # 쉼표는 표기 항목을 가르는 글자라 검색어에 있으면 항목과 맞을 수 없다.
        if self.alias_field and "," not in phrase:
            # "커밋, 커미트" 의 앞뒤에 쉼표를 붙이면 항목 경계를 LIKE 로 잴 수 있다.
            queryset = queryset.alias(
                _aliases=Concat(
                    Value(","),
                    Replace(self.alias_field, Value(", "), Value(",")),
                    Value(","),
                    output_field=CharField(),
                )
            )
            exact |= Q(_aliases__icontains=f",{phrase},")
            prefix |= Q(_aliases__icontains=f",{phrase}")
            # 낱말 첫머리만 친다. "로그" 가 "프로그래밍" 에 걸려 뜻 일치보다 앞서면 안 된다.
            contains |= Q(
                *[Q(_aliases__icontains=f",{t}") | Q(_aliases__icontains=f" {t}") for t in terms]
            )
        return queryset.annotate(
            _search_rank=Case(
                When(exact, then=Value(0)),
                When(prefix, then=Value(1)),
                When(contains, then=Value(2)),
                When(Q(*[(f"{meaning}__icontains", t) for t in terms]), then=Value(3)),
                default=Value(4),
                output_field=IntegerField(),
            )
        ).order_by("_search_rank", *queryset.query.order_by)

    def _shuffle(self, queryset: QuerySet) -> QuerySet:
        """?shuffle=<시드> 가 오면 그 시드로 섞은 순서로 준다.

        목록을 열 때마다 다른 항목이 보이게 하려는 것이다. 정렬이 고정이면
        앞쪽 항목만 계속 보이고 뒤쪽은 다음 페이지를 눌러야 만난다.

        ORDER BY RANDOM() 을 쓰지 않는 이유: 페이지마다 새로 섞여서 1페이지에
        본 항목이 2페이지에 또 나오고 어떤 항목은 한 번도 안 나온다. 시드를
        받아 같은 시드면 같은 순서가 나오게 해야 페이지 넘기기가 성립한다.
        새로 섞고 싶으면 호출하는 쪽이 새 시드를 보낸다.

        id 를 시드와 붙여 해시한다. 해시값은 시드마다 다른 순서를 주면서
        같은 시드 안에서는 안정적이다. MD5 는 Django 가 SQLite 에도
        등록해주므로 로컬(SQLite)과 운영(Postgres)이 같게 동작한다.
        암호 용도가 아니라 순서를 흩는 용도다.

        시드 길이를 제한하는 이유: 그대로 SQL 인자로 들어가므로 아주 긴
        문자열을 던져 쿼리를 부풀리는 것을 막는다.

        ordering 이 함께 오면 섞지 않는다. 사용자가 정렬을 골랐다는 뜻인데
        그 위에 섞기를 덮으면 고른 정렬이 사라진다.

        비용: 해시로 정렬하므로 인덱스를 쓰지 못하고 조건에 맞는 행 전체를
        정렬한다. 지금 규모(수백 건)에서는 문제가 없지만 수만 건을 넘어가면
        다시 봐야 한다. 그때는 시드로 구간을 잡아 뽑는 방식이 필요하다.
        """
        # NUL 을 빼는 이유: 이 값만 DRF 검증을 거치지 않고 SQL 까지 가는데,
        # PostgreSQL 글자 칸은 NUL 을 못 담아 ?shuffle=%00 이 500 이 됐다.
        # strip() 은 NUL 을 공백으로 보지 않는다.
        seed = self.request.query_params.get("shuffle", "").replace("\x00", "").strip()
        if not seed:
            return queryset
        if self.request.query_params.get("ordering"):
            return queryset

        return queryset.annotate(
            _shuffle_key=MD5(
                Concat(Value(seed[:64]), Cast("id", CharField()))
            )
        ).order_by("_shuffle_key")

    def get_serializer_class(self) -> type[serializers.ModelSerializer]:
        if self.action == "list":
            return self.list_serializer
        return self.detail_serializer

    @action(detail=False)
    def categories(self, request: Request) -> Response:
        """분류 목록. 화면의 필터 버튼을 만들 때 쓴다.

        프론트에 목록을 복사해두면 분류를 추가할 때 두 곳을 고쳐야 하고,
        한쪽만 고치면 어긋난다. 라벨의 출처는 모델 하나로 둔다.
        """
        return Response(
            [
                {"value": value, "label": label}
                for value, label in self.model.Category.choices
            ]
        )

    @action(detail=False)
    def exam_subjects(self, request: Request) -> Response:
        """정처기 과목 목록. 분류·난이도와 같은 이유로 서버가 준다.

        화면이 목록을 들고 있으면 과목이 바뀔 때(시험 개편) 두 곳을
        고쳐야 하고, 한쪽만 고치면 없는 과목으로 거르는 링크가 남는다.
        """
        return Response(
            [
                {"value": value, "label": label}
                for value, label in LearningItem.ExamSubject.choices
            ]
        )

    @action(detail=False)
    def difficulties(self, request: Request) -> Response:
        """난이도 목록. 분류와 같은 이유로 모델에서 만들어 내려준다.

        프론트에 [쉬움, 보통, 어려움] 을 적어두면 난이도가 하나 늘 때
        두 곳을 고쳐야 하고, 한쪽만 고치면 어긋난다.

        value 를 문자열로 바꾸는 이유: 화면에서 그대로 쿼리스트링에 넣는데,
        숫자로 두면 쓰는 쪽에서 매번 String() 을 붙이게 된다.
        """
        return Response(
            [
                {"value": str(value), "label": label}
                for value, label in self.model.Difficulty.choices
            ]
        )

    # POST 지만 익명도 허용하는 액션. 채점처럼 "제출" 의미 때문에 POST 를
    # 쓴다.
    #
    # 이 목록에 올린 액션은 로그인 없이 열린다. 그래서 게스트 요청으로는
    # DB 에 아무것도 쓰지 않는 액션만 올린다.
    SAFE_POST_ACTIONS: tuple[str, ...] = ()

    def get_permissions(self) -> list[BasePermission]:
        """쓰기는 검수 권한이 있는 사용자만.

        IsAuthenticatedOrReadOnly 만으로는 로그인한 일반 사용자가 항목을
        지울 수 있다. 검수 대상 콘텐츠이므로 쓰기 권한을 좁힌다.
        조회 범위(can_review)와 같은 기준을 쓴다.
        """
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [CanReview()]
        if self.action in self.SAFE_POST_ACTIONS:
            return [AllowAny()]
        return super().get_permissions()


class WordViewSet(LearningItemViewSet):
    """단어 조회/등록 API.

    조회는 누구나, 쓰기는 관리자만. 단어는 검수를 거쳐 나가는 콘텐츠라
    일반 사용자가 직접 추가하는 대상이 아니다(CLAUDE.md 의 검수 워크플로우).
    """

    model = Word
    list_serializer = WordListSerializer
    detail_serializer = WordDetailSerializer

    search_fields = ["term", "meaning", "aliases", "description"]
    alias_field = "aliases"
    ordering_fields = ["term", "created_at", "difficulty"]
    ordering = ["term"]
    # 대소문자 무시 알파벳 순서로 정렬할 글자 필드(ReadableOrdering 참고).
    text_ordering_fields = ["term"]

    # 로그인을 요구하면 로그인하지 않은 사람은 문제풀기를 못 쓴다. 게스트의
    # 채점은 아무것도 저장하지 않는다. 저장하는 것은 로그인한 사람의 복습
    # 기록뿐이다(record.note_practice_answer).
    SAFE_POST_ACTIONS = ("grade",)

    @action(detail=False)
    def quiz(self, request: Request) -> Response:
        """문제 하나를 낸다.

        출제를 서버에서 하는 이유는 두 가지다. 오답을 프론트에서 뽑으려면
        566개를 전부 받아야 하고, 정답을 응답에 담으면 개발자도구로
        미리 보인다. 채점은 grade 엔드포인트로 따로 받는다.

        검수자에게도 검수된 단어만 낸다. 목록에서 미검수를 보여주는 건
        검수하라고 주는 것이지 학습하라고 주는 게 아니다. 아직 아무도
        확인하지 않은 뜻을 정답이라고 채점하면 그대로 잘못 외운다.

        ?category=git   분류를 좁힌다
        ?kind=meaning   유형을 고정한다. 없으면 매번 무작위
        ?exclude=1,2,3  방금 낸 문제를 다시 내지 않는다
        ?item=12        이 단어를 정답으로 낸다. 상세의 "이 단어로 문제 풀기"
        """
        # 목록과 달리 filter_queryset 을 쓰지 않는다. SearchFilter 가
        # 붙어 있어서 ?search=commit 으로 풀을 좁혀 정답 후보를 추릴 수
        # 있다. 출제에 필요한 건 분류 하나뿐이다.
        pool = self.model.objects.visible()

        category = request.query_params.get("category")
        if category:
            if category not in self.model.Category.values:
                return Response(
                    {"detail": "그런 분류는 없습니다."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            pool = pool.filter(category=category)

        # 문장 쪽 quiz 와 같게 모르는 유형은 막는다. 조용히 무작위로 내면 호출
        # 쪽의 오타가 드러나지 않는다.
        kind = request.query_params.get("kind")
        if kind and kind not in QuizKind.WORD_KINDS:
            return Response(
                {"detail": "그런 문제 유형은 없습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        item, error = _item_of(request, pool, "단어로")
        if error is not None:
            return error

        if item is not None:
            question = make_for_word(item, pool, kind=kind)
        else:
            exclude = _parse_ids(request.query_params.get("exclude", ""))
            question = make_question(pool, kind=kind, exclude_ids=exclude)

        if question is None:
            # 보기 4개를 채울 만큼 단어가 없다. 분류를 너무 좁혔거나
            # 이미 다 푼 경우다. 사용자가 조건을 바꿀 수 있게 알려준다.
            return Response(
                {"detail": "문제를 낼 단어가 모자랍니다. 분류를 넓혀보세요."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(
            {
                "kind": question.kind,
                "kind_label": question.kind_label,
                "question": question.question,
                "prompt": question.prompt,
                "category": question.category,
                "category_label": question.category_label,
                "choices": [{"id": c.id, "text": c.text} for c in question.choices],
                # 채점 정보를 토큰으로 만들어 내려준다. 정답 id 를 그냥
                # 담으면 개발자도구로 보이고, 안 담으면 채점할 방법이 없다.
                # 무엇을 담고 왜 그런지는 quiz.sign_question 에 적어뒀다.
                "token": sign_question(
                    question.answer_id, [c.id for c in question.choices]
                ),
            }
        )

    @action(detail=False, methods=["post"], throttle_classes=[PracticeGradeThrottle])
    def grade(self, request: Request) -> Response:
        """고른 보기가 정답인지 알려주고 해설을 준다.

        틀렸을 때만 해설을 주면 맞힌 사람은 왜 맞았는지 모르고 넘어간다.
        어차피 한 문제가 끝난 시점이라 감출 이유가 없다.

        POST 인 이유: 토큰을 URL 에 실으면 브라우저 기록과 서버 로그에
        남는다. 채점은 조회가 아니라 제출이라 의미상으로도 POST 가 맞다.
        """
        # 본문 전체가 사용자 입력이다. JSON 은 배열이나 문자열도 될 수
        # 있어서 dict 라고 가정하고 .get 을 부르면 500 이 난다.
        if not isinstance(request.data, dict):
            return Response(
                {"detail": "요청 형식이 올바르지 않습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        token = request.data.get("token")
        picked = request.data.get("picked")

        if not isinstance(token, str):
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새 문제를 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # picked 도 무엇이든 들어온다. 정수가 아니면 어느 보기와도 맞지
        # 않으므로 오답으로 친다. id 는 항상 양수라 -1 은 겹치지 않는다.
        #
        # bool 을 빼는 이유: 파이썬에서 True 는 int 라 1 번 보기를 고른
        # 것으로 처리된다.
        if isinstance(picked, bool) or not isinstance(picked, int):
            picked = -1

        graded = grade_answer(token, picked)
        if graded is None:
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새 문제를 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        correct, answer_id, answer_type = graded

        # 종류를 반드시 확인한다. 토큰의 salt 가 단어·문장 공용이라 문장
        # 문제의 토큰도 여기서 정상적으로 풀린다. 그대로 두면 정답 id 가
        # Sentence pk 인 채로 Word 를 조회해, 같은 번호의 엉뚱한 단어가
        # 응답에 실린다. 보기 넷을 돌려가며 부르면 pk 로 표를 훑을 수 있고,
        # 미검수 단어는 404 라 검수 상태까지 드러난다.
        if answer_type != TARGET_WORD:
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새 문제를 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 정답 단어는 항상 내려준다. 틀렸을 때 무엇이 답이었는지 봐야
        # 학습이 된다.
        #
        # visible() 로 좁히는 이유: 문제를 낸 뒤 검수가 취소됐을 수 있다.
        # 그때는 정답을 보여주지 않고 404 를 준다 - 아무도 확인하지 않은
        # 내용을 정답이라고 알려주면 그대로 잘못 외운다.
        word = self.model.objects.visible().filter(pk=answer_id).first()
        if word is None:
            # 문제를 낸 뒤 그 단어가 지워졌거나 검수가 취소된 경우.
            return Response(
                {"detail": "이 문제는 지금 풀 수 없습니다. 다음 문제로 넘어가주세요."},
                status=status.HTTP_404_NOT_FOUND,
            )

        note_practice_answer(request.user, answer_type, answer_id, correct=correct)

        return Response(
            {
                "correct": correct,
                "answer_id": answer_id,
                "word": QuizWordSerializer(word).data,
            }
        )


# exclude 로 받을 id 개수 상한. 방금 푼 문제를 거르는 용도라 이 정도면
# 충분하고, 없으면 긴 문자열을 보내 pk__in 을 무겁게 만들 수 있다.
MAX_EXCLUDE_IDS = 100

# id 는 bigint 다. 이 범위를 넘으면 DB 가 쿼리를 거절한다.
_MAX_PK = 2**63 - 1
_MAX_PK_DIGITS = len(str(_MAX_PK))


# 고를 수 있는 난이도.
#
# Difficulty 를 정의하는 것은 LearningItem 이고 Word·DailyPhrase 가 물려받는다.
# 둘 중 하나를 집으면 세 번째 콘텐츠 타입이 왔을 때 "왜 Word 를 보지" 가 된다.
_LEVELS = frozenset(LearningItem.Difficulty.values)

# 고를 수 있는 상황. 일상 표현에만 있다(개발 용어에는 상황이 없다).
_SCENES = frozenset(PhraseScene.values)

# 일상영어 문제를 낼 때 무작위로 먼저 읽어 보는 수. 일상 표현은 전부, 개발
# 용어는 열에 아홉이 읽을 수 있는 것이라(2026-11-13) 열 개면 거의 늘 걸린다.
TALK_SAMPLE = 10


def _item_of(
    request: Request, pool: QuerySet, name: str
) -> tuple[LearningItem | None, Response | None]:
    """?item= 으로 정답을 정했으면 그 항목을 찾는다.

    돌려주는 것: (항목, 오류 응답). 안 정했으면 (None, None) 이다.
    name 은 못 찾았을 때 문구에 들어갈 말이다("단어로", "문장으로").

    pool 에서 찾는다. pool 은 이미 검수된 것만 담고 있어서, 검수 안 된
    항목의 번호를 넣어 그 뜻을 정답으로 받아 가는 길이 여기서 막힌다.
    없는 번호와 검수 안 된 번호는 같은 404 다. 둘을 가르면 번호를 돌려가며
    검수 상태를 알아낼 수 있다.
    """
    raw = request.query_params.get("item", "")
    if not raw:
        return None, None

    # exclude 와 같은 읽기로 한다. 숫자가 아니거나 너무 긴 값이 pk 조회로
    # 가면 500 이 난다. 하나만 받는다 - "1,2" 는 무엇을 낼지 모른다.
    # 읽은 숫자가 원래 값과 같은지도 본다. _parse_ids 는 쓰레기 조각을
    # 에러 없이 버려서 "1,abc" 도 1 로 읽는다.
    ids = _parse_ids(raw)
    if len(ids) != 1 or str(ids[0]) != raw.strip():
        return None, Response(
            {"detail": "문제 번호가 올바르지 않습니다."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    item = pool.filter(pk=ids[0]).first()
    if item is None:
        return None, Response(
            {"detail": f"이 {name}는 지금 문제를 낼 수 없습니다."},
            status=status.HTTP_404_NOT_FOUND,
        )
    return item, None


def _parse_level(raw: str | None) -> int | None:
    """난이도 쿼리를 읽는다. 아는 값이 아니면 None(전부)이다.

    choices 에 있는 값만 통과시킨다. 정수면 다 받으면 difficulty=9 같은
    값이 그대로 WHERE 에 실려 빈 결과를 "다 봤습니다" 로 그린다. 데이터가
    없는 것과 고를 수 없는 값을 고른 것이 같은 화면이 된다.
    """
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value in _LEVELS else None


def _parse_scene(raw: str | None) -> str | None:
    """상황 쿼리를 읽는다. 아는 값이 아니면 None(전부)이다.

    _parse_level 과 같은 이유로 choices 에 있는 값만 통과시킨다.
    """
    return raw if raw in _SCENES else None


def _parse_ids(raw: str) -> list[int]:
    """"1,2,3" 을 [1, 2, 3] 으로. 숫자가 아닌 것은 버린다.

    사용자가 보내는 값이라 무엇이든 들어올 수 있다. 검증 없이 넘기면
    pk__in 에서 터진다.

    isascii() 를 같이 보는 이유: isdigit() 은 "²" 나 아랍-인도 숫자에도
    True 를 주는데 int() 는 그중 일부에서 터진다.

    자릿수도 본다. id 는 bigint 라 범위를 넘는 값을 pk__in 에 넣으면
    DB 가 거절해서 500 이 난다.

    쪼갠 조각 수부터 자르는 이유: 유효한 id 만 세면 "a,a,a,..." 처럼
    쓰레기만 보내 상한을 피해가며 순회를 길게 끌 수 있다.
    """
    ids = []
    for part in raw.split(",")[: MAX_EXCLUDE_IDS * 10]:
        part = part.strip()
        if part.isascii() and part.isdigit() and len(part) <= _MAX_PK_DIGITS:
            value = int(part)
            if 0 < value <= _MAX_PK:
                ids.append(value)
                if len(ids) >= MAX_EXCLUDE_IDS:
                    break
    return ids


class SentenceViewSet(LearningItemViewSet):
    """문장 조회/등록 API. 규칙은 단어와 같다."""

    model = Sentence
    list_serializer = SentenceListSerializer
    detail_serializer = SentenceDetailSerializer

    # 문장은 본문·해석·나오는 상황까지 검색 대상이다. 에러 메시지를 찾을 때
    # 원문 일부를 그대로 붙여넣는 경우가 많아 text 검색이 특히 중요하다.
    search_fields = ["text", "translation", "context", "description"]
    filterset_fields = ["category", "difficulty", "kind", "is_exam", "exam_subject"]
    ordering_fields = ["created_at", "difficulty", "id"]
    ordering = ["id"]

    # 게스트의 채점은 DB 에 쓰지 않는다 - 토큰을 풀어 맞는지 보고 정답을
    # 조회할 뿐이다. 단어 쪽 grade 와 같은 이유로 익명에게 연다. 문제풀이는
    # 로그인 없이 둘러보는 경로에도 있다.
    SAFE_POST_ACTIONS = ("grade",)

    # 참이면 검색이 붙여 넣은 에러로 찾는다(CappedSearchFilter).
    loose = False

    def get_queryset(self) -> QuerySet:
        queryset = super().get_queryset()
        # 붙여 넣은 글로 다시 찾을 때는 에러 문장만 본다. 실무 표현은 붙여 넣을 원문이 없다.
        return queryset.filter(kind=SentenceKind.ERROR) if self.loose else queryset

    def list(self, request: Request, *args, **kwargs) -> Response:
        """검색이 0건이면 붙여 넣은 에러로 보고 가장 비슷한 문장을 한 번 더 찾는다(loose_search.py).

        0건인지는 쪽 나누기가 어차피 세는 개수로 안다. 걸리는 검색에는 쿼리가 하나도 늘지 않는다.
        """
        response = super().list(request, *args, **kwargs)
        if response.data.get("count") == 0 and request.query_params.get(api_settings.SEARCH_PARAM):
            self.loose = True
            response = super().list(request, *args, **kwargs)
        return response

    @action(detail=False)
    def kinds(self, request: Request) -> Response:
        """종류 목록(실무 표현/에러 메시지). 분류와 같은 이유로 서버가 준다."""
        return Response(
            [
                {"value": value, "label": label}
                for value, label in Sentence.Kind.choices
            ]
        )

    @action(detail=False)
    def quiz(self, request: Request) -> Response:
        """문장 문제 하나를 낸다.

        단어 쪽 quiz 와 같은 이유로 출제를 서버에서 한다 - 오답을 프론트에서
        뽑으면 전부 받아야 하고, 정답을 응답에 담으면 개발자도구로 보인다.

        유형이 둘이고 둘 다 실패할 수 있다.
        - blank(빈칸 채우기): 단어가 들어 있는 문장에서만 낼 수 있다.
          2026-08 기준 380개 중 162개에는 단어가 없다.
        - situation(상황 고르기): 상황(context)이 채워진 문장만.

        그래서 하나가 안 되면 다른 쪽으로 넘어간다. 유형을 지정해서 왔는데
        그 유형을 못 내면 그대로 404 다. 다른 유형을 대신 내면 사용자가
        고른 것과 다른 문제가 나온다.

        ?category=git     분류를 좁힌다
        ?kind=blank       유형을 고정한다. 없으면 무작위(?item= 이면 상황 고르기 먼저)
        ?exclude=1,2,3    방금 낸 문장을 다시 내지 않는다
        ?item=12          이 문장으로 낸다. 상세의 "이 문장으로 문제 풀기"
        """
        # 목록과 달리 filter_queryset 을 쓰지 않는다. 단어 쪽과 같은 이유다 -
        # SearchFilter 로 풀을 좁혀 정답 후보를 추릴 수 있다.
        pool = self.model.objects.visible()

        category = request.query_params.get("category")
        if category:
            if category not in self.model.Category.values:
                return Response(
                    {"detail": "그런 분류는 없습니다."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            pool = pool.filter(category=category)

        kind = request.query_params.get("kind")
        if kind and kind not in QuizKind.SENTENCE_KINDS:
            return Response(
                {"detail": "그런 문제 유형은 없습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        item, error = _item_of(request, pool, "문장으로")
        if error is not None:
            return error

        exclude = _parse_ids(request.query_params.get("exclude", ""))

        # 유형을 안 정했으면 무작위로 고르되, 못 내면 남은 쪽으로 넘어간다.
        # 순서를 섞는 이유: 앞의 것을 늘 먼저 시도하면 그 유형이 실패하기
        # 쉬울 때만 다른 유형이 나와서 비율이 한쪽으로 쏠린다.
        #
        # 문장을 정해서 왔으면 상황 고르기부터 낸다. 오답 노트의 문장은 상황
        # 고르기에서 틀린 것인데, 빈칸은 정답이 단어라서 맞혀도 그 문장이
        # 노트에서 안 빠진다. 상황이 없는 문장이면 빈칸으로 넘어간다.
        if kind:
            order = [kind]
        elif item is not None:
            order = [QuizKind.SITUATION, QuizKind.BLANK]
        else:
            order = random.sample(
                QuizKind.SENTENCE_KINDS, k=len(QuizKind.SENTENCE_KINDS)
            )

        question = None
        for one in order:
            # 문장을 정했으면 빈칸은 그 문장에서만 뚫고, 상황 고르기는 그
            # 문장을 정답으로 한다. 보기는 둘 다 전체에서 채운다.
            if one == QuizKind.BLANK and item is not None:
                question = make_blank_question(
                    pool.filter(pk=item.pk), Word.objects.visible()
                )
            elif one == QuizKind.BLANK:
                question = make_blank_question(
                    pool, Word.objects.visible(), exclude_sentence_ids=exclude
                )
            elif item is not None:
                question = make_situation_question(pool, answer=item)
            else:
                question = make_situation_question(pool, exclude_ids=exclude)
            if question is not None:
                break

        if question is None:
            return Response(
                {"detail": "문제를 낼 문장이 모자랍니다. 분류를 넓혀보세요."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(
            {
                "kind": question.kind,
                "kind_label": question.kind_label,
                "question": question.question,
                "prompt": question.prompt,
                "category": question.category,
                "category_label": question.category_label,
                "choices": [{"id": c.id, "text": c.text} for c in question.choices],
                # 빈칸 문제는 지문이 문장인데 정답은 단어다. 화면이 이걸 보고
                # 다음 문제의 exclude 를 어느 쪽 id 로 보낼지 정한다.
                "answer_type": question.answer_type,
                "source_sentence_id": question.source_sentence_id,
                # 지문이 에러 메시지인지. 화면이 그것만 고정폭으로 그린다.
                "sentence_kind": question.sentence_kind,
                "token": sign_question(
                    question.answer_id,
                    [c.id for c in question.choices],
                    answer_type=question.answer_type,
                ),
            }
        )

    @action(detail=False, methods=["post"], throttle_classes=[PracticeGradeThrottle])
    def grade(self, request: Request) -> Response:
        """고른 보기가 정답인지 알려주고 해설을 준다.

        단어 쪽 grade 와 규칙이 같다. 다른 것은 정답을 어느 표에서
        찾느냐 하나뿐이고, 그건 토큰에 담아둔 종류로 갈린다. 빈칸 문제는
        문장을 보여주지만 정답은 단어라, 여기서 갈리지 않으면 id 가 같은
        엉뚱한 문장을 정답이라고 띄운다.
        """
        if not isinstance(request.data, dict):
            return Response(
                {"detail": "요청 형식이 올바르지 않습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        token = request.data.get("token")
        picked = request.data.get("picked")

        if not isinstance(token, str):
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새 문제를 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # bool 을 빼는 이유는 단어 쪽과 같다 - True 는 int 라 1 번 보기를
        # 고른 것으로 처리된다.
        if isinstance(picked, bool) or not isinstance(picked, int):
            picked = -1

        graded = grade_answer(token, picked)
        if graded is None:
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새 문제를 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        correct, answer_id, answer_type = graded

        # 단어 쪽과 같은 이유로 종류를 확인한다. 여기서는 두 종류를 다
        # 다루지만(빈칸 문제의 정답은 단어다), 알 수 없는 값이면 어느
        # 표를 봐야 할지 정할 수 없으므로 거절한다.
        if answer_type not in (TARGET_WORD, TARGET_SENTENCE):
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새 문제를 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # visible() 로 좁히는 이유는 단어 쪽과 같다. 문제를 낸 뒤 검수가
        # 취소됐을 수 있고, 그때 정답을 보여주면 아무도 확인하지 않은
        # 내용을 그대로 외우게 된다.
        if answer_type == TARGET_WORD:
            found = Word.objects.visible().filter(pk=answer_id).first()
            body = {"word": QuizWordSerializer(found).data} if found else None
        else:
            found = Sentence.objects.visible().filter(pk=answer_id).first()
            body = {"sentence": QuizSentenceSerializer(found).data} if found else None

        if body is None:
            return Response(
                {"detail": "이 문제는 지금 풀 수 없습니다. 다음 문제로 넘어가주세요."},
                status=status.HTTP_404_NOT_FOUND,
            )

        note_practice_answer(request.user, answer_type, answer_id, correct=correct)

        return Response(
            {
                "correct": correct,
                "answer_id": answer_id,
                "answer_type": answer_type,
                **body,
            }
        )


class TalkViewSet(viewsets.ViewSet):
    """소리내어 읽기(일상영어).

    음성이 서버로 오지 않는다. 브라우저가 음성을 텍스트로 바꿔 그
    텍스트만 보낸다. 저장소·비용·생체정보 문제가 없고, Claude API 를
    부르지 않으므로 사용자 경로 AI 금지와도 부딪히지 않는다.

    무엇을 재고 무엇을 못 재는지는 talk.py 머리에 적어뒀다. 요약하면
    발음이 아니라 철자를 잰다(인식기가 그 단어로 알아들었는지를 본다).
    이 한계는 알고 받아들인 것이다.

    ModelViewSet 이 아니라 ViewSet 인 이유: 목록·상세·쓰기가 없다.
    읽을 것을 하나 받고 채점하는 두 동작뿐이라 라우터가 만드는 CRUD 가
    전부 쓰지 않는 경로가 된다.

    로그인 없이 쓸 수 있다. 점수·순위표에 안 들어가므로 막을 이유가 없고,
    발음 연습은 게스트가 먼저 해보고 판단할 성질이다.
    """

    permission_classes = [AllowAny]

    @action(detail=False, throttle_classes=[TalkQuestionThrottle])
    def question(self, request: Request) -> Response:
        """읽을 것 하나를 낸다.

        ?kind=dev       개발 용어에서 낸다. 없으면 일상 표현
        ?exclude=1,2,3  방금 낸 것을 다시 내지 않는다
        ?level=1|2|3    그 난이도만 낸다. 없거나 모르는 값이면 전부
        ?scene=<slug>   그 상황(PhraseScene)만 낸다. 없거나 모르는 값이면
                        전부. 일상 표현에만 걸린다

        약어·숫자·기호는 출제하지 않는다. 소리로 채점할 수 없어서다
        (talk.is_speakable). 2026-11-13 기준 개발 용어 3,503개 중 3,068개만
        나온다(일상 표현은 6,113개 전부).

        그 필터를 SQL 로 옮기지 않고 파이썬에서 도는 이유: 판정이 "낱말로
        쪼개 각 낱말이 전부 대문자인지" 라 SQL 로 옮기면 정규식 세 개가
        되고, 그것이 DB 엔진마다 다르게 동작한다.

        그래서 전부를 읽어 거르지 않고 무작위로 몇 개만 읽어 그중 읽을 수
        있는 것을 낸다. 표현이 33만 개일 때 전부 읽어 거르면 문제마다 1초가
        걸렸다(2026-11-13 측정). 뽑은 것이 전부 못 읽는 것일 때만 전부를
        훑어, 정말 다 봤는지(404)를 그때 가린다. 전부 훑을 때는 is_speakable
        이 결과를 기억해 두어 두 번째부터 판정이 거의 들지 않는다(일상 표현
        6천 개에서 22ms 이던 것).
        """
        if request.query_params.get("kind") == KIND_DEV:
            kind, model, field = KIND_WORD, Word, "term"
        else:
            kind, model, field = KIND_PHRASE, DailyPhrase, "text"

        # 방금 낸 것(exclude)은 pool 에 걸지 않고 고를 때 넘긴다. 요청마다 달라서 pool 에
        # 걸면 후보 기억(pick_pooled)이 쓰이지 않는다.
        exclude = _parse_ids(request.query_params.get("exclude", ""))
        pool = model.objects.visible()

        # 난이도 고르기. 없거나 아는 값이 아니면 전부에서 낸다.
        #
        # 아는 값이 아닐 때 400 을 주지 않는다. 주소를 손으로 고쳤거나
        # 옛 화면이 부르는 경우인데, 거기서 막으면 읽을 것이 하나도 안 나온다.
        # 연습 화면이라 잘못된 값 하나로 기능을 닫을 이유가 없다.
        level = _parse_level(request.query_params.get("level"))
        if level is not None:
            pool = pool.filter(difficulty=level)

        # 상황 고르기. 난이도와 같은 규칙이다 - 모르는 값이면 전부에서 낸다.
        #
        # 개발 용어에서는 무시한다. Word 에는 상황 칸이 없다. 화면이
        # 갈래를 바꾸면서 주소에 scene 을 남겨도 개발 용어가 안 막힌다.
        scene = _parse_scene(request.query_params.get("scene"))
        if kind != KIND_PHRASE:
            scene = None
        if scene is not None:
            pool = pool.filter(scene=scene)

        # 소리로 채점할 수 있는 것을 고른다. 무작위로 몇 개 읽어 먼저 본다.
        sample = pick_pooled(pool, TALK_SAMPLE, exclude=exclude)
        item = next((one for one in sample if is_speakable(getattr(one, field))), None)
        if item is None and sample:
            # 뽑은 것이 전부 약어·숫자 든 것이었다. 드물지만 그런 것만 남은
            # 풀이면 정말 없는지 전부 훑어 가린다. values_list 로 두 칸만 읽는다.
            speakable = [
                pk
                for pk, text in pool.exclude(pk__in=exclude).values_list("pk", field)
                if is_speakable(text)
            ]
            if speakable:
                # 그 사이 검수가 취소됐으면 None 이 되어 아래 404 로 간다.
                item = pool.filter(pk=random.choice(speakable)).first()
        if item is None:
            # 다 봤거나 exclude 가 풀을 비웠다. 화면이 "다 봤습니다" 를
            # 그리고 다른 갈래로 가는 길을 둔다.
            #
            # 난이도·상황을 골랐으면 그것을 문구에 적는다. 안 적으면 "다
            # 봤습니다" 만 보고 전체를 다 읽은 줄 안다. 실제로는 고른 것
            # 하나만 비었고, 그것을 바꾸면 계속할 수 있다.
            if level is not None and scene is not None:
                detail = "이 난이도·상황은 다 봤습니다. 다른 것을 고르거나 잠시 뒤 다시 해보세요."
            elif scene is not None:
                detail = "이 상황은 다 봤습니다. 상황을 바꾸거나 잠시 뒤 다시 해보세요."
            elif level is not None:
                detail = "이 난이도는 다 봤습니다. 난이도를 바꾸거나 잠시 뒤 다시 해보세요."
            else:
                detail = "읽을 것을 다 봤습니다. 잠시 뒤 다시 시작해보세요."
            return Response(
                {"detail": detail},
                status=status.HTTP_404_NOT_FOUND,
            )

        text = getattr(item, field)

        return Response(
            {
                # 정답을 토큰에 담아 서명한다. 화면이 미리 알 수 없고
                # 서버도 세션을 저장하지 않는다.
                "token": sign(item.pk, kind),
                # 방금 낸 것을 화면이 기억했다가 exclude 로 되돌려주기
                # 위해서다. 없으면 화면이 뺄 값을 몰라 같은 것이 계속
                # 나온다.
                #
                # 정답이 새지 않는다. 이 값으로 목록 API 를 조회하면
                # 뜻은 볼 수 있지만, 애초에 화면이 뜻을 함께 받고 있고
                # 점수가 안 남는 연습이라 얻을 것이 없다.
                "id": item.pk,
                # 무엇을 읽는 것인가. 화면이 배지로 그린다.
                "kind": kind,
                # 낱말이든 표현이든 같은 칸이다. 화면이 길이만 감당하면
                # 된다(최장 6낱말).
                "term": text,
                "pronunciation": item.pronunciation,
                # 검수된 발음만 내보낸다. 시리얼라이저를 안 쓰는 자리라
                # 게이트를 직접 거친다. item.reading 을 그대로 쓰면 AI 가
                # 채운 미검수 표기가 나가고, 이 화면은 그것을 본보기로
                # 제시하며 따라 읽으라고 시킨다.
                "reading": visible_reading(item),
                "meaning": item.meaning,
                # 얼마나 어려운 것인가. 화면이 배지로 그린다.
                #
                # 갈래마다 기준이 다르다. 일상 표현은 발음이 어려운
                # 정도(seed_phrases 머리말), 개발 용어는 Word.difficulty 라
                # 개념이 어려운 정도다(TalkLevelTabs 머리말).
                #
                # 숫자와 이름을 같이 내린다. 화면이 색을 고를 때는 숫자가
                # 필요하고(1·2·3), 글자로 읽을 때는 이름이 필요하다.
                # 화면에서 이름을 다시 만들면 표와 화면이 따로 논다.
                "difficulty": item.difficulty,
                "difficulty_label": item.get_difficulty_display(),
                # 어떤 상황의 표현인가. 난이도와 같은 이유로 값과 이름을
                # 같이 내린다. 개발 용어와 아직 상황을 못 정한 표현은 빈
                # 문자열이다 - 화면은 비어 있으면 배지를 안 그려야 한다.
                "scene": item.scene if kind == KIND_PHRASE else "",
                "scene_label": item.get_scene_display() if kind == KIND_PHRASE else "",
            }
        )

    @action(detail=False, methods=["post"], throttle_classes=[TalkGradeThrottle])
    def grade(self, request: Request) -> Response:
        """읽은 것이 맞았는지 알려준다.

        POST 인 이유는 quiz 쪽과 같다 - 토큰을 URL 에 실으면 브라우저
        기록과 서버 로그에 남는다.

        빈 목록은 정상이다. 아무 소리도 안 났거나 인식이 실패한
        경우이고, 그것도 결과("안 들렸다")가 있어야 화면이 그린다.
        400 으로 막으면 그 상태를 표현할 방법이 없다.

        서버는 "소리는 났는데 인식이 실패한 것" 과 "아무 소리도 안 난 것"
        을 구분할 수 없다. 텍스트만 오기 때문이다. 그 구분은 화면이
        인식기 에러 코드로 한다.
        """
        if not isinstance(request.data, dict):
            return Response(
                {"detail": "요청 형식이 올바르지 않습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        token = request.data.get("token")
        if not isinstance(token, str):
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새로 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        heard = clean_heard(request.data.get("heard"))
        if heard is None:
            # 길이 초과나 형식 오류. 자르지 않고 막는다. 잘라서 채점하면
            # 사용자는 왜 틀렸는지 모른다.
            return Response(
                {"detail": "인식 결과가 올바르지 않습니다."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        unsigned = unsign(token)
        if unsigned is None:
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새로 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        item_id, kind = unsigned
        # 토큰에 담은 종류로 표를 고른다. 이것이 없으면 id 가 같은 엉뚱한
        # 행을 정답이라고 띄운다(talk.py 의 KIND_WORD 주석 참고).
        model, field = (
            (Word, "term") if kind == KIND_WORD else (DailyPhrase, "text")
        )

        # visible() 로 다시 거른다. 토큰을 받은 뒤 검수가 취소되면 그
        # 항목은 더 이상 내보낼 것이 아니다.
        item = model.objects.visible().filter(pk=item_id).first()
        if item is None:
            return Response(
                {"detail": "문제 정보가 올바르지 않습니다. 새로 받아주세요."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(grade_heard(heard, getattr(item, field)))
