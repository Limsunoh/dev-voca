from functools import cache

from django.utils.encoding import force_str
from django.utils.hashable import make_hashable
from rest_framework import serializers

from .models import LearningItem, Sentence, Word


@cache
def _choice_labels(model, field_name: str) -> dict[object, object]:
    return dict(make_hashable(model._meta.get_field(field_name).flatchoices))


class ChoiceLabelField(serializers.CharField):
    """선택지 칸의 한글 이름. 모델의 get_FOO_display() 와 같은 값을 준다.

    source="get_difficulty_display" 로 두면 DRF 가 값을 꺼낼 때마다 그 메서드의 시그니처를
    inspect 로 다시 읽는다(rest_framework.fields.is_simple_callable). 단어 20개 목록이면
    라벨 셋 x 20 = 60번이고, 목록 요청 CPU 의 약 15%였다. 여기서는 칸의 choices 로 만든
    사전을 한 번 만들어 두고 찾는다. 없는 값이면 값을 그대로 글자로 준다(get_FOO_display 와
    같다). 값이 None 이면 DRF 가 이 필드를 부르지 않고 null 을 준다(예전과 같다).

    ModelSerializer 안에서만 쓴다. 칸의 choices 를 부모 시리얼라이저의 Meta.model 에서 찾는다.
    CharField 를 물려받는 이유: 예전 선언(CharField)과 같게 OPTIONS 응답에 칸 종류가 string 으로
    나가게 하려고.
    """

    def __init__(self, field_name: str, **kwargs):
        super().__init__(source=field_name, read_only=True, **kwargs)

    def to_representation(self, value) -> str:
        labels = _choice_labels(self.parent.Meta.model, self.source)
        label = labels.get(make_hashable(value), value)
        return str(force_str(label, strings_only=True))


def visible_reading(instance, field_name: str = "reading") -> str:
    """검수된 한글 발음만 돌려준다. 아니면 빈 문자열.

    이 규칙은 여기에만 있다. 아래 ReviewedReadingField 도 이것을 부르고,
    시리얼라이저를 안 쓰는 곳(apps.vocab.views 의 TalkViewSet 처럼 응답
    dict 를 손으로 만드는 자리)도 이것을 부른다.

    함수로 뺀 이유: 규칙이 필드 클래스 안에만 있으면 시리얼라이저를 거치지
    않는 응답이 게이트를 건너뛴다. 말하기 API 가 그런 자리다. 검수된 단어에
    AI 가 채운 미검수 발음이 붙어 있으면 그것을 본보기로 제시하며 따라
    읽으라고 시키게 된다.

    reading_reviewed 가 없는 모델(DailyPhrase 처럼 사람이 손으로 쓴 것)은
    검수된 것으로 본다. 없는 칸을 False 로 읽으면 발음이 전부 사라진다.
    """
    if not getattr(instance, "reading_reviewed", True):
        return ""

    # 칸 이름에는 기본값을 두지 않는다. 오타가 나면 그 자리에서 에러가 나야
    # 한다. 기본값을 주면 빈 문자열이 돌아가는데, 그것은 "미검수라 가렸다"
    # 와 화면에서 구분이 안 돼 발음이 사라진 것을 아무도 모른다.
    #
    # reading_reviewed 쪽 기본값 True 는 다르다. 그 칸이 없는 모델
    # (DailyPhrase)이 실제로 있고, 없으면 검수된 것으로 보는 것이 맞다.
    return getattr(instance, field_name) or ""


class ReviewedReadingField(serializers.CharField):
    """검수된 한글 발음만 내보낸다. 아니면 빈 문자열.

    is_reviewed 는 항목 단위라 이 자리를 지키지 못한다(models.Word 의
    reading_reviewed 주석 참고).

    설명(reading_note)도 같은 플래그를 따른다. 필드 이름을 인자로 받아
    한 클래스가 둘을 다 맡는다 - 하위 클래스로 나누면 그 클래스가 어느
    칸을 읽는지가 메서드 본문에만 있어 호출부에서 안 보인다.

    빈 문자열로 내보내는 이유: 화면이 이미 "발음이 없으면 안 그린다" 를
    하고 있다(발음기호가 갈리는 용어는 원래 비워둔다). 그 처리를 그대로
    타므로 화면을 안 고쳐도 된다.
    """

    def __init__(self, field_name: str = "reading", **kwargs) -> None:
        # 위치 인자로 받는다. DRF 가 필드를 deepcopy 할 때 _args 를 그대로
        # 넘기므로, kwargs 에서 꺼내면 복제본이 기본값으로 돌아간다.
        kwargs.setdefault("read_only", True)
        kwargs.setdefault("source", "*")
        self.field_name = field_name
        super().__init__(**kwargs)

    def to_representation(self, instance) -> str:
        # 규칙은 visible_reading 한 곳에 있다. 여기서 다시 쓰면 두 곳이
        # 갈린다.
        return visible_reading(instance, self.field_name)


class UnreviewOnContentChangeMixin:
    """내용을 고치면 검수 상태를 되돌린다.

    검수는 "사람이 이 내용을 확인했다"는 뜻이다. 뜻·예문을 갈아끼웠는데
    플래그가 True 로 남으면, 아무도 확인한 적 없는 내용이 검수 완료
    상태로 사용자에게 나간다. AI 파이프라인이 기존 항목을 갱신하게 되면
    미검수 내용이 그대로 노출된다.

    쓰는 쪽에서 CONTENT_FIELDS 를 정의한다. 난이도·분류·출처처럼 분류
    정보에 해당하는 필드는 빼둔다 - 바뀌어도 "확인한 내용" 이 달라지지 않는다.
    """

    # 기본값을 주지 않는다. 빈 튜플을 기본으로 두면 정의를 빠뜨렸을 때
    # any() 가 항상 False 라 검수 되돌리기가 에러 없이 꺼지고, 아무도 확인
    # 안 한 내용이 검수 완료 상태로 나간다.
    # 선언만 남겨 미정의 시 AttributeError 로 즉시 터지게 한다.
    CONTENT_FIELDS: tuple[str, ...]

    def __init_subclass__(cls, **kwargs) -> None:
        """정의 누락을 앱 로드 시점에 잡는다.

        런타임 AttributeError 는 그 엔드포인트를 실제로 호출해야 드러난다.
        여기서 막으면 배포 전에 걸린다.
        """
        super().__init_subclass__(**kwargs)
        if not getattr(cls, "CONTENT_FIELDS", None):
            raise TypeError(
                f"{cls.__name__} 이 CONTENT_FIELDS 를 정의하지 않았습니다. "
                "내용이 바뀌었을 때 검수를 되돌릴 필드를 지정해야 합니다."
            )

    def update(self, instance: LearningItem, validated_data: dict) -> LearningItem:
        content_changed = any(
            field in validated_data and validated_data[field] != getattr(instance, field)
            for field in self.CONTENT_FIELDS
        )
        if content_changed:
            instance.is_reviewed = False
            # 발음 검수도 함께 되돌린다. 단어나 발음기호가 바뀌면 그 한글
            # 발음은 더는 확인된 것이 아니다. "deploy" 를 "deploys" 로
            # 고쳤는데 "드플로이" 가 검수 완료로 남아 있으면, 다시 검수를
            # 통과시킨 순간 아무도 확인 안 한 발음이 나간다.
            #
            # 이 믹스인이 막으려는 것과 같은 문제이고, 발음은 IPA 보다 더
            # 그대로 외우는 값이라 더 위험하다.
            instance.reading_reviewed = False
        return super().update(instance, validated_data)


class WordListSerializer(serializers.ModelSerializer):
    """목록용 - 카드에 필요한 만큼만.

    설명·예문 같은 긴 텍스트는 빼서 목록 응답을 가볍게 유지한다.
    """

    difficulty_label = ChoiceLabelField("difficulty")
    # 화면은 이 라벨만 쓴다. category(영어 코드)는 필터 링크를 만들 때 필요해서 함께 준다.
    category_label = ChoiceLabelField("category")
    exam_subject_label = ChoiceLabelField("exam_subject")
    reading = ReviewedReadingField()

    class Meta:
        model = Word
        fields = [
            "id",
            "term",
            "pronunciation",
            "reading",
            "meaning",
            # 화면에 그리지 않는다. 표기로 찾은 카드에 "설명에 검색어가 있습니다" 가
            # 붙지 않도록 프론트가 검색어와 대조하는 데만 쓴다.
            "aliases",
            "difficulty",
            "difficulty_label",
            "category",
            "category_label",
            # 카드에 "정처기" 배지를 달려면 목록에도 있어야 한다. 과목은
            # 목록에서 안 쓰지만 같이 내려보낸다 - 상세로 들어가지 않고도
            # 몇 과목인지 보이는 편이 훑을 때 낫다.
            "is_exam",
            "exam_subject",
            "exam_subject_label",
        ]


class QuizWordSerializer(serializers.ModelSerializer):
    """채점 후 해설용.

    상세 시리얼라이저를 그대로 쓰면 is_reviewed 와 source 까지 나간다.
    채점은 로그인 없이 되는 경로라, 어떤 항목이 AI 생성인지 같은
    검수 워크플로우 내부 정보를 익명에게 흘리지 않는다.
    """

    reading = ReviewedReadingField()

    class Meta:
        model = Word
        fields = [
            "id",
            "term",
            "pronunciation",
            "reading",
            "meaning",
            "description",
            "example",
            "example_translation",
            "category",
        ]


class ExamScopeValidationMixin:
    """정처기 범위와 과목이 앞뒤가 맞는지 본다.

    DB 에도 같은 제약(CheckConstraint)이 있지만 그건 최후 방어라, 거기까지
    가면 IntegrityError 가 500 으로 나간다. 관리자가 Admin 이 아니라 API 로
    과목만 보내는 것은 흔한 실수이므로 여기서 400 과 이유를 준다.

    부분 수정(PATCH)도 봐야 해서 인스턴스의 현재 값과 합쳐서 판단한다 -
    이미 정처기인 항목에 과목만 보내는 것은 정상이다.
    """

    def validate(self, attrs):
        attrs = super().validate(attrs)

        current = getattr(self, "instance", None)
        is_exam = attrs.get(
            "is_exam", getattr(current, "is_exam", False) if current else False
        )
        subject = attrs.get(
            "exam_subject", getattr(current, "exam_subject", "") if current else ""
        )

        if subject and not is_exam:
            raise serializers.ValidationError(
                {
                    "exam_subject": [
                        "정처기 범위가 아닌 항목에는 과목을 넣을 수 없습니다. "
                        "is_exam 을 먼저 켜세요."
                    ]
                }
            )
        return attrs


class QuizSentenceSerializer(serializers.ModelSerializer):
    """채점 후 해설용. 단어 쪽 QuizWordSerializer 와 같은 이유로 필드를 좁힌다.

    상세 시리얼라이저를 그대로 쓰면 is_reviewed 와 source 까지 나간다.
    채점은 로그인 없이 되는 경로라, 어떤 항목이 AI 생성인지 같은 검수
    워크플로우 내부 정보를 익명에게 흘리지 않는다.
    """

    kind_label = ChoiceLabelField("kind")
    reading = ReviewedReadingField()

    class Meta:
        model = Sentence
        fields = [
            "id",
            "text",
            "reading",
            "translation",
            # 상황 고르기는 이 값이 정답 보기다. 채점 뒤에도 보여줘야
            # 무엇을 골랐어야 했는지 읽을 수 있다.
            "context",
            "description",
            "kind",
            "kind_label",
            "category",
        ]


class WordDetailSerializer(
    ExamScopeValidationMixin, UnreviewOnContentChangeMixin, serializers.ModelSerializer
):
    """상세 조회 + 생성/수정 공용."""

    difficulty_label = ChoiceLabelField("difficulty")
    category_label = ChoiceLabelField("category")
    exam_subject_label = ChoiceLabelField("exam_subject")
    # 읽기 전용이다. API 로 고치게 하면 고쳤을 때 reading_reviewed 를
    # 되돌리는 처리가 또 필요한데, 발음은 Admin 에서만 손보므로 그 경로를
    # 만들지 않는다.
    reading = ReviewedReadingField()
    reading_note = ReviewedReadingField("reading_note")
    # 이 단어가 나오는 개념 주제. Android 앱만 쓴다.
    topics = serializers.SerializerMethodField()

    class Meta:
        model = Word
        fields = [
            "id",
            "term",
            "pronunciation",
            "reading",
            "reading_note",
            "meaning",
            "description",
            "example",
            "example_translation",
            "difficulty",
            "difficulty_label",
            "category",
            "category_label",
            "is_exam",
            "exam_subject",
            "exam_subject_label",
            "source",
            "is_reviewed",
            "created_at",
            "updated_at",
            "topics",
        ]
        # is_reviewed 는 API 로 못 바꾼다. 검수는 Admin 에서만 한다
        # (API 로 열면 검수 게이트를 클라이언트가 스스로 통과시킬 수 있다).
        read_only_fields = ["is_reviewed", "created_at", "updated_at"]

    def get_topics(self, word: Word) -> list[dict]:
        return list(word.topics.visible().values("id", "title"))

    # 내용이 바뀌면 다시 검수받아야 하는 필드. 난이도·분류·출처는 분류 정보라
    # 바뀌어도 "사람이 확인한 내용"이 달라지지 않으므로 제외한다.
    CONTENT_FIELDS = (
        "term",
        # 학습자가 그대로 외우는 내용이라, 바뀌면 사람이 다시 확인해야 한다.
        "pronunciation",
        "meaning",
        "description",
        "example",
        "example_translation",
    )

    # 앞뒤 공백 제거와 빈 값 거부는 CharField 가 이미 한다
    # (trim_whitespace=True, allow_blank=False 가 기본값).
    # validate_<field> 에서 strip 을 다시 하면 유니크 검사가 도는 시점보다
    # 늦어서, "deploy " 처럼 공백만 다른 중복이 DB 까지 내려갈 수 있다.
    # 안내 문구만 한글로 바꿔 준다.
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["term"].error_messages["blank"] = "단어를 입력해주세요."
        self.fields["meaning"].error_messages["blank"] = "뜻을 입력해주세요."


class SentenceListSerializer(serializers.ModelSerializer):
    """목록용.

    문장은 단어와 달리 본문(text)이 곧 제목이라 목록에서도 전부 보여준다.
    대신 설명은 뺀다.
    """

    difficulty_label = ChoiceLabelField("difficulty")
    category_label = ChoiceLabelField("category")
    kind_label = ChoiceLabelField("kind")
    exam_subject_label = ChoiceLabelField("exam_subject")
    reading = ReviewedReadingField()

    class Meta:
        model = Sentence
        fields = [
            "id",
            "text",
            "reading",
            "translation",
            "kind",
            "kind_label",
            "context",
            "difficulty",
            "difficulty_label",
            "category",
            "category_label",
            # 카드에 정처기 배지를 달려면 목록에도 있어야 한다.
            "is_exam",
            "exam_subject",
            "exam_subject_label",
        ]


class SentenceDetailSerializer(
    ExamScopeValidationMixin, UnreviewOnContentChangeMixin, serializers.ModelSerializer
):
    """상세 조회 + 생성/수정 공용."""

    difficulty_label = ChoiceLabelField("difficulty")
    category_label = ChoiceLabelField("category")
    kind_label = ChoiceLabelField("kind")
    exam_subject_label = ChoiceLabelField("exam_subject")
    reading = ReviewedReadingField()

    class Meta:
        model = Sentence
        fields = [
            "id",
            "text",
            "reading",
            "translation",
            "kind",
            "kind_label",
            "context",
            "description",
            "difficulty",
            "difficulty_label",
            "category",
            "category_label",
            "is_exam",
            "exam_subject",
            "exam_subject_label",
            "source",
            "is_reviewed",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["is_reviewed", "created_at", "updated_at"]

    # kind 는 어디서 마주치는 문장인지를 나타내는 분류라, 바뀌어도 문장
    # 내용 자체가 달라지지 않는다. context 는 뜻을 좌우하므로 포함한다.
    CONTENT_FIELDS = ("text", "translation", "context", "description")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["text"].error_messages["blank"] = "문장을 입력해주세요."
        self.fields["translation"].error_messages["blank"] = "해석을 입력해주세요."
