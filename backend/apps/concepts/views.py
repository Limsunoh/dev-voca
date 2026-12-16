from rest_framework.generics import ListAPIView, RetrieveAPIView
from rest_framework.permissions import AllowAny

from .models import Topic
from .serializers import TopicRowSerializer, TopicSerializer


class TopicListView(ListAPIView):
    """GET topics/. 공개된 주제를 배우는 순서대로 모두 준다.

    누가 부르든 답이 같아서 로그인을 보지 않는다. 끝난 토큰이 붙어 와도 401 을 주지 않는다.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    # 주제는 100개 남짓이고 앱이 한 화면에 모두 보인다.
    pagination_class = None
    serializer_class = TopicRowSerializer
    queryset = Topic.objects.visible().defer("cards")


class TopicDetailView(RetrieveAPIView):
    """GET topics/<id>/. 주제 하나와 카드 전부."""

    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = TopicSerializer
    queryset = Topic.objects.visible()
