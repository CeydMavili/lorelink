from django.contrib import admin

from .models import Genre, Media, UserMediaList


@admin.register(Genre)
class GenreAdmin(admin.ModelAdmin):
    search_fields = ["name"]


@admin.register(Media)
class MediaAdmin(admin.ModelAdmin):
    list_display = ["title", "media_type", "release_year"]
    list_filter = ["media_type", "genres"]
    search_fields = ["title"]


@admin.register(UserMediaList)
class UserMediaListAdmin(admin.ModelAdmin):
    list_display = ["user", "media", "status", "score"]
    list_filter = ["status"]
