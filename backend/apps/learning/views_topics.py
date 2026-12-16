"""개념 주제 API 가운데 사람마다 다른 것. 글은 apps.concepts 가 준다.

    GET  /api/learning/topics/        내가 본 위치 전부
    PUT  /api/learning/topics/<id>/   {card, done} 본 카드를 적는다
    POST /api/learning/daily/topic/   {topic} 일일공부에 나온 주제 하나를 마쳤다

횟수 제한은 일일공부 답하기와 한 통을 쓴다. 카드를 넘기거나 문제에 답하거나 한 번에 하나씩
하는 일이라, 사람이 손으로 하는 속도로는 그 통이 차지 않는다.
"""

from __future__ import annotations

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.concepts.models import Topic

from . import daily_study, session, topics
from .models import TopicProgress
from .throttles import DailyStudyAnswerThrottle
from .views import _fail, _study_body


def _body_of(request: Request) -> dict:
    return request.data if isinstance(request.data, dict) else {}


def _is_count(value: object) -> bool:
    """0 이상의 정수인가. True 는 파이썬에서 1 이라 따로 뺀다."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _place_body(progress: TopicProgress) -> dict:
    return {
        "topic": progress.topic_id,
        # 본 뒤에 글이 짧아졌으면 마지막 카드다.
        "card": min(progress.card, progress.topic.card_count - 1),
        "done": progress.done_at is not None,
    }


class TopicPlacesView(APIView):
    """내가 본 위치. 익히기의 개념 목록이 "마침" 과 "이어 보기" 를 그린다."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [DailyStudyAnswerThrottle]

    def get(self, request: Request) -> Response:
        places = (
            TopicProgress.objects.filter(user=request.user)
            .select_related("topic")
            .only("topic__card_count", "card", "done_at")
            .order_by("topic_id")
        )
        return Response([_place_body(p) for p in places])


class TopicPlaceView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [DailyStudyAnswerThrottle]

    def put(self, request: Request, pk: int) -> Response:
        body = _body_of(request)
        card, done = body.get("card"), body.get("done")
        if not _is_count(card) or not isinstance(done, bool):
            return Response(
                {"detail": "본 위치가 올바르지 않습니다."}, status=status.HTTP_400_BAD_REQUEST
            )
        topic = get_object_or_404(Topic.objects.visible().only("card_count"), pk=pk)
        return Response(_place_body(topics.save_place(request.user.pk, topic, card, done)))


class DailyTopicView(APIView):
    """일일공부의 개념 하나를 마쳤다. 마지막 주제면 공부가 끝나고 보너스가 붙는다."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [DailyStudyAnswerThrottle]

    def post(self, request: Request) -> Response:
        topic_id = _body_of(request).get("topic")
        if not _is_count(topic_id):
            return Response(
                {"detail": "주제를 골라주세요."}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            study, left = daily_study.finish_topic(request.user, topic_id)
        except session.SessionError as exc:
            return _fail(exc)
        return Response(
            {"finished": study.is_done, "study": _study_body(study), "topics": left}
        )
