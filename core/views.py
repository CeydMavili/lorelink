import logging
from django.db import DatabaseError, transaction
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db.models import Avg, Count, F
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import RegisterForm
from .models import Genre, Media, UserMediaList
logger = logging.getLogger(__name__)

SORT_OPTIONS = [
    ("rating", "Highest rated"),
    ("rating_asc", "Lowest rated"),
    ("year", "Newest"),
    ("title", "A-Z"),
]

PROFILE_SORT_OPTIONS = [
    ("score", "Highest rated"),
    ("recent", "Recently updated"),
    ("title", "A-Z"),
    ("year", "Newest release"),
]

BADGE_TIERS = [
    (
        Media.MOVIE,
        "movie",
        [
            (25, "Sofa Critic", "25+ Movies", "tier-1", 1),
            (50, "Plot Twist Sniffer", "50+ Movies", "tier-2", 2),
            (100, "No Sunlight Left", "100+ Movies", "tier-3", 3),
        ],
    ),
    (
        Media.TV,
        "tv",
        [
            (25, '"One More Episode"', "25+ TV Series", "tier-1", 1),
            (50, "Sleep Schedule Ruined", "50+ TV Series", "tier-2", 2),
            (100, "Season Finale Survivor", "100+ TV Series", "tier-3", 3),
        ],
    ),
    (
        Media.ANIME,
        "anime",
        [
            (25, "Kouhai", "25+ Anime", "tier-1", 1),
            (50, "Senpai", "50+ Anime", "tier-2", 2),
            (100, "Otaku", "100+ Anime", "tier-3", 3),
        ],
    ),
]


def get_user_badges(by_type):
    """Compute temporary milestone badges and pick the highest one as profile lakap."""
    badges = []
    primary_badge = None
    best_key = (-1, -1)

    for media_key, theme, milestones in BADGE_TIERS:
        count = by_type.get(media_key, 0)
        for threshold, name, subtitle, tier, rank in milestones:
            if count >= threshold:
                badge = {
                    "name": name,
                    "subtitle": subtitle,
                    "theme": theme,
                    "tier": tier,
                }
                badges.append(badge)
                if (rank, count) > best_key:
                    best_key = (rank, count)
                    primary_badge = badge

    return badges, primary_badge


def get_ordering(sort):
    """Return order_by arguments based on the selected sort option."""
    if sort == "rating_asc":
        return [F("avg_score").asc(nulls_last=True), "title"]
    if sort == "year":
        return [F("release_year").desc(nulls_last=True), "title"]
    if sort == "title":
        return ["title"]
    return [F("avg_score").desc(nulls_last=True), "title"]


def home(request):
    """Home page: top-rated items for each media category."""
    sections = []
    for key, label in Media.MEDIA_TYPES:
        top = (
            Media.objects.filter(media_type=key)
            .annotate(avg_score=Avg("list_entries__score"))
            .order_by(*get_ordering("rating"))[:8]
        )
        sections.append({"key": key, "label": label, "items": top})
    return render(request, "home.html", {"sections": sections})


def media_list(request):
    """Explore page: search, filters, sorting, and pagination."""
    qs = Media.objects.annotate(avg_score=Avg("list_entries__score"))

    q = request.GET.get("q", "").strip()
    media_type = request.GET.get("type", "")
    genre = request.GET.get("genre", "")
    year = request.GET.get("year", "")
    sort = request.GET.get("sort", "rating")
    if sort not in dict(SORT_OPTIONS):
        sort = "rating"

    if q:
        qs = qs.filter(title__icontains=q)
    if media_type in dict(Media.MEDIA_TYPES):
        qs = qs.filter(media_type=media_type)
    else:
        media_type = ""
    if genre.isdigit():
        qs = qs.filter(genres__id=int(genre))
    if year.isdigit():
        qs = qs.filter(release_year=int(year))

    paginator = Paginator(qs.order_by(*get_ordering(sort)), 12)
    page = paginator.get_page(request.GET.get("page"))

    params = request.GET.copy()
    params.pop("page", None)
    querystring = params.urlencode()
    params.pop("type", None)
    qs_no_type = params.urlencode()

    context = {
        "page": page,
        "total": paginator.count,
        "genres": Genre.objects.all(),
        "media_types": Media.MEDIA_TYPES,
        "sort_options": SORT_OPTIONS,
        "filters": {"q": q, "type": media_type, "genre": genre, "year": year, "sort": sort},
        "querystring": querystring,
        "qs_no_type": qs_no_type,
    }
    return render(request, "media_list.html", context)


def media_detail(request, pk):
    media = get_object_or_404(Media.objects.prefetch_related("genres"), pk=pk)
    stats = media.list_entries.aggregate(avg=Avg("score"), votes=Count("score"))
    finished_count = media.list_entries.filter(status=UserMediaList.FINISHED).count()
    entry = None
    if request.user.is_authenticated:
        entry = UserMediaList.objects.filter(user=request.user, media=media).first()
    community_entries = media.list_entries.select_related("user").order_by("-updated_at")[:15]
    context = {
        "media": media,
        "avg_score": stats["avg"],
        "votes": stats["votes"],
        "finished_count": finished_count,
        "entry": entry,
        "community_entries": community_entries,
        "statuses": UserMediaList.STATUS_CHOICES,
        "scores": range(1, 11),
    }
    return render(request, "media_detail.html", context)


@login_required
@require_POST
def update_list(request, pk):
    media = get_object_or_404(Media, pk=pk)
    status = request.POST.get("status")
    score = request.POST.get("score", "")

    if status not in dict(UserMediaList.STATUS_CHOICES):
        messages.error(request, "Invalid status selected.")
        return redirect("media_detail", pk=pk)

    score_value = None
    if status == UserMediaList.FINISHED and score.isdigit() and 1 <= int(score) <= 10:
        score_value = int(score)

    existing = UserMediaList.objects.filter(user=request.user, media=media).first()
    if status != UserMediaList.FINISHED and ((existing and existing.score) or score):
        messages.info(
            request,
            "You can only rate Finished items; your score was removed.",
        )
    try:
        with transaction.atomic():
            UserMediaList.objects.update_or_create(
                user=request.user,
                media=media,
                defaults={"status": status, "score": score_value},
            )
    except DatabaseError:
        # The transaction block above has already rolled back: nothing was saved.
        logger.exception(
            "Could not save list entry (user_id=%s, media_id=%s)", request.user.id, pk
        )
        return HttpResponse(render_to_string("500.html"), status=503)
    
    messages.success(request, "Your list has been updated.")
    return redirect("media_detail", pk=pk)


@login_required
@require_POST
def remove_from_list(request, pk):
    UserMediaList.objects.filter(user=request.user, media_id=pk).delete()
    messages.success(request, "Item removed from your list.")
    return redirect("media_detail", pk=pk)


def register(request):
    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            return redirect("home")
    else:
        form = RegisterForm()
    return render(request, "registration/register.html", {"form": form})


def _render_profile(request, target_user):
    """Shared helper to render either own profile or another user's public profile."""
    status = request.GET.get("status", "")
    media_type = request.GET.get("type", "")
    sort = request.GET.get("sort", "score")
    if sort not in dict(PROFILE_SORT_OPTIONS):
        sort = "score"

    all_entries = UserMediaList.objects.filter(user=target_user)

    finished_by_type = dict(
        all_entries.filter(status=UserMediaList.FINISHED)
        .values_list("media__media_type")
        .annotate(n=Count("id"))
    )
    stats = [
        {"label": label, "count": finished_by_type.get(key, 0)}
        for key, label in Media.MEDIA_TYPES
    ]
    finished_total = sum(item["count"] for item in stats)
    badges, primary_badge = get_user_badges(finished_by_type)

    entries = all_entries.select_related("media")
    if status in dict(UserMediaList.STATUS_CHOICES):
        entries = entries.filter(status=status)
    else:
        status = ""

    if media_type in dict(Media.MEDIA_TYPES):
        entries = entries.filter(media__media_type=media_type)
    else:
        media_type = ""

    if sort == "recent":
        ordering = ["-updated_at"]
    elif sort == "title":
        ordering = ["media__title"]
    elif sort == "year":
        ordering = [F("media__release_year").desc(nulls_last=True), "media__title"]
    else:
        ordering = [F("score").desc(nulls_last=True), "-updated_at"]

    ordered_entries = list(entries.order_by(*ordering))
    sections = []
    for key, label in UserMediaList.STATUS_CHOICES:
        if status and status != key:
            continue
        items = [e for e in ordered_entries if e.status == key]
        if items or status == key:
            sections.append({"key": key, "label": label, "items": items})

    context = {
        "profile_user": target_user,
        "is_own_profile": request.user.is_authenticated and request.user == target_user,
        "sections": sections,
        "has_any_entries": bool(ordered_entries),
        "badges": badges,
        "primary_badge": primary_badge,
        "statuses": UserMediaList.STATUS_CHOICES,
        "media_types": Media.MEDIA_TYPES,
        "sort_options": PROFILE_SORT_OPTIONS,
        "current_status": status,
        "current_type": media_type,
        "current_sort": sort,
        "stats": stats,
        "finished_total": finished_total,
    }
    return render(request, "profile.html", context)


@login_required
def profile(request):
    return _render_profile(request, request.user)


def public_profile(request, username):
    target_user = get_object_or_404(User, username__iexact=username)
    return _render_profile(request, target_user)


def members(request):
    q = request.GET.get("q", "").strip()
    users = (
        User.objects.filter(is_active=True)
        .exclude(username="")
        .exclude(username__contains="/")
        .order_by("username")
    )
    if q:
        users = users.filter(username__icontains=q)
    return render(request, "members.html", {"members": users, "q": q})

# ===== core/views.py dosyasının EN ALTINA yapıştır =====
from django.contrib.auth import logout
from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string


def server_error(request):
    """Custom 500 handler: a standalone page that needs no database access,
    so it still works when the database itself is down."""
    return HttpResponse(render_to_string("500.html"), status=500)


@login_required
@require_POST
def delete_account(request):
    """Single-step account and data deletion. The user's list entries are
    removed by the CASCADE rule on the foreign key."""
    user = request.user
    logout(request)
    user.delete()
    messages.success(request, "Your account and all your data have been deleted.")
    return redirect("home")


@login_required
def export_data(request):
    """Lets users download everything the site stores about them."""
    entries = UserMediaList.objects.filter(user=request.user).select_related("media")
    data = {
        "username": request.user.username,
        "email": request.user.email,
        "date_joined": request.user.date_joined.isoformat(),
        "list": [
            {
                "title": e.media.title,
                "type": e.media.media_type,
                "status": e.status,
                "score": e.score,
                "updated_at": e.updated_at.isoformat(),
            }
            for e in entries
        ],
    }
    response = JsonResponse(data, json_dumps_params={"indent": 2})
    response["Content-Disposition"] = 'attachment; filename="lorelink-data.json"'
    return response
