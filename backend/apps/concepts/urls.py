from django.urls import path, re_path

from .views import TopicAudioView, TopicDetailView, TopicListView

urlpatterns = [
    path("topics/", TopicListView.as_view(), name="topic-list"),
    path("topics/<int:pk>/", TopicDetailView.as_view(), name="topic-detail"),
    re_path(
        r"^audio/(?P<slug>[a-z0-9-]+)/(?P<file>[1-9]-[0-9a-f]{8})\.mp3$",
        TopicAudioView.as_view(),
        name="topic-audio",
    ),
]
