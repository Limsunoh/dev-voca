from django.urls import path

from .views import (
    AllTimeBestView,
    DailyStudyAnswerView,
    DailyStudyStartView,
    ReviewAnswerView,
    ReviewStartView,
    RoundAnswerView,
    RoundFinishView,
    RoundStartView,
    StreakView,
    WeeklyBestView,
)
from .views_history import HistoryView, MistakesView
from .views_topics import DailyTopicView, TopicPlacesView, TopicPlaceView

app_name = "learning"

urlpatterns = [
    path("rounds/", RoundStartView.as_view(), name="round-start"),
    path("rounds/answer/", RoundAnswerView.as_view(), name="round-answer"),
    path("rounds/finish/", RoundFinishView.as_view(), name="round-finish"),
    # 순위표. 셋 다 읽기 전용이라 GET 이다.
    path("leaderboards/weekly/", WeeklyBestView.as_view(), name="leaderboard-weekly"),
    path(
        "leaderboards/all-time/",
        AllTimeBestView.as_view(),
        name="leaderboard-all-time",
    ),
    path("leaderboards/streak/", StreakView.as_view(), name="leaderboard-streak"),
    # 일일공부. 하루 한 번이고 끝내기가 따로 없다. 마지막 문제를 풀거나, 이어진 개념을
    # 다 보면 서버가 닫는다.
    path("daily/", DailyStudyStartView.as_view(), name="daily-study"),
    path("daily/answer/", DailyStudyAnswerView.as_view(), name="daily-study-answer"),
    path("daily/topic/", DailyTopicView.as_view(), name="daily-study-topic"),
    # 개념 주제를 어디까지 봤는지. 주제의 글은 /api/concepts/ 가 준다.
    path("topics/", TopicPlacesView.as_view(), name="topic-places"),
    path("topics/<int:pk>/", TopicPlaceView.as_view(), name="topic-place"),
    # 복습. 점수가 없어 끝내기도 없다 - 목록을 다 풀면 끝난다.
    path("review/", ReviewStartView.as_view(), name="review"),
    path("review/answer/", ReviewAnswerView.as_view(), name="review-answer"),
    # 오답 노트. 읽기만 하는 목록이라 GET 하나다. 복습과 목록이 다르다 -
    # 여기는 마지막에 틀린 것만이고 복습은 오래된 것까지 낸다.
    path("mistakes/", MistakesView.as_view(), name="mistakes"),
    # 내 학습 기록. 내정보가 부른다. 최근 14일 하루 점수와 최근 판.
    path("history/", HistoryView.as_view(), name="history"),
]
