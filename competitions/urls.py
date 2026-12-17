from django.urls import path

from . import views

app_name = "competitions"

urlpatterns = [
    path("team/<str:team_id>/competitions/", views.team_list, name="team_list"),
    path("team/<str:team_id>/competitions/<int:pk>/", views.team_detail, name="team_detail"),
    path("submissions/<int:pk>/download/", views.download, name="download"),
    path("grading/", views.grading, name="grading"),
    path("grading/<int:pk>/", views.grading_detail, name="grading_detail"),
]
