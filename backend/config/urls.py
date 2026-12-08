"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from apps.accounts.views import admin_login
from django.contrib import admin
from django.urls import include, path

from config.app_version import AppVersionView
from config.ip_probe import IpProbeView

urlpatterns = [
    # Admin 로그인 시도를 센다. admin/ 보다 앞에 있어야 가로챈다.
    path("admin/login/", admin_login),
    path("admin/", admin.site.urls),
    path("api/vocab/", include("apps.vocab.urls")),
    path("api/accounts/", include("apps.accounts.urls")),
    path("api/learning/", include("apps.learning.urls")),
    # Android 앱이 켤 때 부른다. 어느 도메인 앱에도 속하지 않아 여기 둔다.
    path("api/app/version/", AppVersionView.as_view(), name="app-version"),
    # 임시. Railway 가 접속 IP 머리를 어떻게 다루는지 재고 나면 지운다(config/ip_probe.py).
    path("api/app/ip-probe/", IpProbeView.as_view()),
]
