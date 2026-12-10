from django.urls import path

from . import views

app_name = "documents"

urlpatterns = [
    path("team/<str:team_id>/documents/", views.team_documents, name="team"),
    path("team/<str:team_id>/documents/link/<int:member_id>/", views.send_link, name="send_link"),
    path("documents/<int:pk>/download/", views.download, name="download"),
    path("documents/types/<int:pk>/blank/", views.template_download, name="template"),
    path("documents/u/<str:token>/", views.link_page, name="link"),
    path("documents/u/<str:token>/<int:pk>/", views.link_download, name="link_download"),
]
