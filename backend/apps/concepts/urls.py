from django.urls import path

from .views import TopicDetailView, TopicListView

urlpatterns = [
    path("topics/", TopicListView.as_view(), name="topic-list"),
    path("topics/<int:pk>/", TopicDetailView.as_view(), name="topic-detail"),
]
