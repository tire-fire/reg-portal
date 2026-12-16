from django.urls import path

from . import views

app_name = "teams"

urlpatterns = [
    path("register/", views.register, name="register"),
    path("register/<uuid:code>/", views.register, name="register_region"),
    path("register/check/", views.register_check, name="register_check"),
    path("verify/<str:token>/", views.verify, name="verify"),
    path("invite/<str:token>/", views.invite, name="invite"),
    path("team/", views.dashboard, name="dashboard"),
    path("team/<str:team_id>/payment/", views.payment, name="payment"),
    path("team/<str:team_id>/members/add/", views.member_add, name="member_add"),
    path("team/<str:team_id>/members/<int:member_id>/", views.member_edit, name="member_edit"),
    path(
        "team/<str:team_id>/members/<int:member_id>/remove/",
        views.member_remove,
        name="member_remove",
    ),
    path(
        "team/<str:team_id>/members/<int:member_id>/resend/",
        views.member_resend,
        name="member_resend",
    ),
    path("team/<str:team_id>/details/", views.team_details, name="team_details"),
    path("team/<str:team_id>/coaches/add/", views.coach_add, name="coach_add"),
    path("team/<str:team_id>/coaches/<int:member_id>/", views.coach_change, name="coach_change"),
    path("team/<str:team_id>/coaches/<int:member_id>/remove/", views.coach_remove, name="coach_remove"),
    path("team/<str:team_id>/join-link/", views.join_link, name="join_link"),
    path("join/<uuid:code>/", views.join, name="join"),
]
