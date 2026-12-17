from django.http import Http404, HttpRequest, HttpResponse
from django.views import View
from rest_framework.generics import ListAPIView, RetrieveAPIView
from rest_framework.permissions import AllowAny

from . import audio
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


class TopicAudioView(View):
    """GET audio/<slug>/<카드 번호>-<지문>.mp3. 카드 하나의 소리를 버킷에서 받아 넘긴다.

    공개된 주제이고 지문이 지금 자막과 맞을 때만 준다. 요청에서 오는 것은 주제와 파일 이름이고,
    버킷의 파일 이름은 그 둘이 audio.json 과 지금 글에 맞을 때만 만들어진다.
    DRF 를 거치지 않는다. JSON 만 그리는 DRF 는 Accept: audio/* 요청에 406 을 준다.
    """

    def get(self, request: HttpRequest, slug: str, file: str) -> HttpResponse:
        # 카드는 많아야 5장(schema.CARDS)이라 번호가 한 자리다. 주소 꼴(urls.py)도 그렇게 받는다.
        number, card_digest = int(file[0]), file[2:]
        topic = Topic.objects.visible().filter(slug=slug).only("cards").first()
        if topic is None or number > len(topic.cards):
            raise Http404
        entry = audio.entry_for(slug, number, topic.cards[number - 1])
        if entry is None or entry["digest"] != card_digest:
            raise Http404
        data = audio.fetch(audio.object_key(slug, number, card_digest))
        if data is None:
            # 앱은 소리 없이 2.6초마다 장면을 넘긴다.
            return HttpResponse(status=503)
        response = HttpResponse(data, content_type="audio/mpeg")
        response["Content-Length"] = str(len(data))
        # 자막이 바뀌면 지문이 바뀌어 주소가 달라진다. 같은 주소의 내용은 바뀌지 않는다.
        response["Cache-Control"] = "public, max-age=31536000, immutable"
        return response
