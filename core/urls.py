from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("media/", views.media_list, name="media_list"),
    path("media/<int:pk>/", views.media_detail, name="media_detail"),
    path("media/<int:pk>/list/", views.update_list, name="update_list"),
    path("media/<int:pk>/remove/", views.remove_from_list, name="remove_from_list"),
    path("register/", views.register, name="register"),
    path("profile/", views.profile, name="profile"),
    path("u/<str:username>/", views.public_profile, name="public_profile"),
    path("members/", views.members, name="members"),
     path("account/delete/", views.delete_account, name="delete_account"),
    path("account/export/", views.export_data, name="export_data"),

]