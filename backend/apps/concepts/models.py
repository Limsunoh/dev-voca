from typing import Callable

from django.db import models

from apps.vocab.models import LearningItem, Word


def word_finder(words: models.QuerySet[Word]) -> Callable[[str], int | None]:
    """글에 적힌 말로 단어 번호를 찾는 함수를 만든다.

    대소문자만 다른 단어(GET, get)가 둘 다 있으면 적은 그대로인 쪽을 준다. 넣을 때와 내보낼
    때가 같은 규칙을 써야 해서 한곳에 둔다.
    """
    pairs = [(term.strip(), pk) for pk, term in words.order_by("pk").values_list("pk", "term")]
    exact = dict(reversed(pairs))
    loose = {term.lower(): pk for term, pk in reversed(pairs)}
    return lambda term: exact.get(term) or loose.get(term.lower())


class Topic(LearningItem):
    """개념 주제 하나. 카드 3~5장을 "다음" 으로 넘겨 가며 본다.

    글은 content/<slug>.json 에 있고 load_topics 명령이 여기로 옮긴다. Admin 에서는 공개
    여부만 바꾼다.
    """

    class Area(models.TextChoices):
        """익히기 목록의 묶음 제목. 적힌 순서대로 화면에 나온다."""

        COMPUTER = "computer", "컴퓨터와 운영체제"
        DATABASE = "database", "데이터베이스"
        SYSTEM = "system", "성능과 운영"
        NETWORK = "network", "네트워크"
        WEB = "web", "웹"
        SECURITY = "security", "보안"
        ALGORITHM = "algorithm", "자료구조와 알고리즘"
        CLOUD = "cloud", "도커와 클라우드"
        TOOL = "tool", "도구와 설계"

    slug = models.SlugField("글 파일 이름", unique=True)
    # 배우는 순서. 파일의 번호(code)로 계산한다(schema.order_of).
    order = models.PositiveSmallIntegerField("순서")
    area = models.CharField("분야", max_length=20, choices=Area.choices)
    title = models.CharField("제목", max_length=60)
    summary = models.CharField("한 줄 소개", max_length=100)
    # 카드의 모양은 schema.py 가 정하고 검사한다.
    cards = models.JSONField("카드")
    # 목록과 일일공부는 카드 수만 쓴다. 글 전체를 읽지 않게 따로 둔다.
    card_count = models.PositiveSmallIntegerField("카드 수")
    # 카드의 "영어로는" 에 나온 단어. 검수 안 된 단어도 이어 두고, 내보낼 때 거른다.
    words = models.ManyToManyField(Word, verbose_name="단어", related_name="topics", blank=True)

    class Meta:
        verbose_name = "개념 주제"
        verbose_name_plural = "개념 주제"
        # 파일 이름을 바꾸면 옛 주제와 새 주제의 순서가 같아진다. pk 로 순서를 고정한다.
        ordering = ["order", "pk"]

    def __str__(self) -> str:
        return self.title
