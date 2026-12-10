from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from core import views as core_views

urlpatterns = [
    path("", core_views.home, name="home"),
    path("events/", core_views.event_list, name="event_list"),
    path("events/<int:pk>/", core_views.event_detail, name="event_detail"),
    path("", include("accounts.urls")),
    path("", include("teams.urls")),
    path("", include("documents.urls")),
    path("staff/", include("teams.staff_urls")),
    path("admin/", admin.site.urls),
]

if settings.OIDC_ENABLED:
    urlpatterns.append(path("oidc/", include("mozilla_django_oidc.urls")))
