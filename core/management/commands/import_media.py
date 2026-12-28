import os
from django.db import transaction
import time

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from dotenv import load_dotenv

from core.models import Genre, Media, UserMediaList

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p/w500"
ANIMATION_GENRE_ID = 16

GENRE_RENAMES = {
    "Science Fiction": "Sci-Fi",
}


def fetch(url, params=None, retries=4):
    """GET isteği atar; geçici hatalarda ve hız sınırında tekrar dener."""
    for attempt in range(retries):
        try:
            response = requests.get(url, params=params, timeout=20)
        except requests.RequestException as exc:
            print(f"Bağlantı hatası: {exc}")
            time.sleep(2)
            continue
        if response.status_code == 429:
            time.sleep(2 + attempt * 2)
            continue
        if response.status_code == 401:
            raise CommandError("TMDB API anahtarı geçersiz veya eksik.")
        response.raise_for_status()
        return response.json()
    raise CommandError(f"İstek başarısız oldu: {url}")


def normalize_genres(names):
    result = []
    for raw in names:
        for part in raw.split(" & "):
            name = GENRE_RENAMES.get(part.strip(), part.strip())
            if name and name not in result:
                result.append(name)
    return result


def set_genres(media, names):
    genres = [Genre.objects.get_or_create(name=n)[0] for n in normalize_genres(names)]
    media.genres.set(genres)


def is_anime(item):
    return (
        ANIMATION_GENRE_ID in item.get("genre_ids", [])
        and item.get("original_language") == "ja"
    )


def merge_and_delete(keep, duplicate):
    """Kullanıcı listelerini koruyarak kopya içeriği asıl içeriğe aktarır."""
    if keep.pk == duplicate.pk:
        return
    for entry in UserMediaList.objects.filter(media=duplicate):
        existing = UserMediaList.objects.filter(user=entry.user, media=keep).first()
        if not existing:
            entry.media = keep
            entry.save(update_fields=["media"])
        else:
            if existing.score is None and entry.score is not None:
                existing.score = entry.score
                existing.status = entry.status
                existing.save(update_fields=["score", "status"])
            entry.delete()
    duplicate.delete()


class Command(BaseCommand):
    help = "TMDB üzerinden film, dizi ve anime içe aktarır."

    def add_arguments(self, parser):
        parser.add_argument("--pages", type=int, default=2,
                            help="Her kategori için çekilecek sayfa sayısı")
        parser.add_argument("--only", choices=["movie", "tv", "anime"],
                            help="Sadece tek bir kategoriyi çek")

    def handle(self, *args, **options):
        load_dotenv(settings.BASE_DIR / ".env")
        key = os.environ.get("TMDB_API_KEY")
        if not key:
            raise CommandError("TMDB_API_KEY bulunamadı. .env dosyasına ekle.")

        pages = options["pages"]
        only = options["only"]

        if only in (None, "movie"):
            self.import_tmdb(key, "movie", pages)
        if only in (None, "tv"):
            self.import_tmdb(key, "tv", pages)
        if only in (None, "anime"):
            self.import_anime(key, pages)

        self.stdout.write(self.style.SUCCESS(
            f"Bitti. Veritabanındaki toplam içerik: {Media.objects.count()}"
        ))

    def genre_map(self, key, kind):
        data = fetch(f"{TMDB_BASE}/genre/{kind}/list",
                     {"api_key": key, "language": "en-US"})
        return {g["id"]: g["name"] for g in data["genres"]}

    def save_item(self, item, media_type, genre_map):
        title = item.get("title") or item.get("name")
        date = item.get("release_date") or item.get("first_air_date") or ""
        year = int(date[:4]) if date[:4].isdigit() else None
        poster = f"{TMDB_IMG}{item['poster_path']}" if item.get("poster_path") else ""

        with transaction.atomic():
            media, _ = Media.objects.update_or_create(
                media_type=media_type,
                external_id=item["id"],
                defaults={
                    "title": title[:255],
                    "synopsis": item.get("overview", ""),
                    "poster_url": poster,
                    "release_year": year,
                },
            )
            names = [genre_map[g] for g in item.get("genre_ids", []) if g in genre_map]
            set_genres(media, names)
        return media

    def import_tmdb(self, key, kind, pages):
        media_type = Media.MOVIE if kind == "movie" else Media.TV
        genre_map = self.genre_map(key, kind)

        count = 0
        for page in range(1, pages + 1):
            data = fetch(f"{TMDB_BASE}/{kind}/top_rated",
                         {"api_key": key, "language": "en-US", "page": page})
            for item in data["results"]:
                if kind == "tv" and is_anime(item):
                    anime_obj = Media.objects.filter(
                        media_type=Media.ANIME, external_id=item["id"]
                    ).first()
                    for tv_dup in Media.objects.filter(
                        media_type=Media.TV, external_id=item["id"]
                    ):
                        if anime_obj:
                            merge_and_delete(anime_obj, tv_dup)
                        else:
                            tv_dup.delete()
                    continue
                self.save_item(item, media_type, genre_map)
                count += 1
        self.stdout.write(f"{media_type}: {count} içerik işlendi.")

    def import_anime(self, key, pages):
        genre_map = self.genre_map(key, "tv")
        count = 0
        for page in range(1, pages + 1):
            data = fetch(f"{TMDB_BASE}/discover/tv", {
                "api_key": key,
                "language": "en-US",
                "with_genres": ANIMATION_GENRE_ID,
                "with_original_language": "ja",
                "sort_by": "vote_average.desc",
                "vote_count.gte": 300,
                "page": page,
            })
            for item in data["results"]:
                anime_obj = self.save_item(item, Media.ANIME, genre_map)
                for tv_dup in Media.objects.filter(
                    media_type=Media.TV, external_id=item["id"]
                ):
                    merge_and_delete(anime_obj, tv_dup)
                count += 1
        self.stdout.write(f"anime: {count} içerik işlendi.")