from django.urls import path

from .views import PushTokenView, PushView

urlpatterns = [
    path("", PushView.as_view(), name="push"),
    path("token/", PushTokenView.as_view(), name="push-token"),
]
