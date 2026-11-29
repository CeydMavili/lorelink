from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Genre(models.Model):
    name = models.CharField(max_length=50, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Media(models.Model):
    MOVIE = "movie"
    TV = "tv"
    ANIME = "anime"
    MEDIA_TYPES = [
        (MOVIE, "Movie"),
        (TV, "TV Series"),
        (ANIME, "Anime"),
    ]

    title = models.CharField(max_length=255)
    synopsis = models.TextField(blank=True)
    poster_url = models.URLField(max_length=500, blank=True)
    release_year = models.PositiveIntegerField(null=True, blank=True)
    media_type = models.CharField(max_length=10, choices=MEDIA_TYPES)
   
    external_id = models.PositiveIntegerField(null=True, blank=True)
    
    genres = models.ManyToManyField(Genre, related_name="media", blank=True)

    class Meta:
        verbose_name_plural = "media"
        ordering = ["title"]
        constraints = [
            models.UniqueConstraint(
                fields=["media_type", "external_id"],
                name="unique_media_per_source",
            )
        ]

    def __str__(self):
        return f"{self.title} ({self.get_media_type_display()})"


class UserMediaList(models.Model):
    WATCHING = "watching"
    FINISHED = "finished"
    PLAN = "plan"
    STATUS_CHOICES = [
        (WATCHING, "Watching"),
        (FINISHED, "Finished"),
        (PLAN, "Plan to Watch"),
    ]

   
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="media_list",
    )
    media = models.ForeignKey(
        Media,
        on_delete=models.CASCADE,
        related_name="list_entries",
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PLAN)
    score = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "media"],
                name="unique_media_per_user",
            )
        ]

    def __str__(self):
        return f"{self.user} - {self.media.title} ({self.status})"