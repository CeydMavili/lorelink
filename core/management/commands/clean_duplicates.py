from collections import defaultdict

from django.conf import settings
from django.core.management.base import BaseCommand
from dotenv import load_dotenv

from core.management.commands.import_media import merge_and_delete
from core.models import Media


class Command(BaseCommand):
    help = "Remove duplicate media entries while preserving user lists and ratings."

    def handle(self, *args, **options):
        load_dotenv(settings.BASE_DIR / ".env")
        removed = 0

        # 1. Merge items with the same TMDB ID saved as both TV Series and Anime (keep Anime)
        by_ext = defaultdict(list)
        for m in Media.objects.filter(
            external_id__isnull=False, media_type__in=[Media.TV, Media.ANIME]
        ):
            by_ext[m.external_id].append(m)

        for items in by_ext.values():
            if len(items) > 1:
                items.sort(key=lambda x: (x.media_type != Media.ANIME, x.id))
                keep = items[0]
                for dup in items[1:]:
                    self.stdout.write(f"Removing (TV/Anime duplicate): {dup}")
                    merge_and_delete(keep, dup)
                    removed += 1

        # 2. Merge duplicates with the same media type, title, and release year (keep the one with external_id)
        by_title = defaultdict(list)
        for m in Media.objects.all():
            key = (m.media_type, m.title.strip().lower(), m.release_year)
            by_title[key].append(m)

        for items in by_title.values():
            if len(items) > 1:
                items.sort(
                    key=lambda x: (x.external_id is None, not bool(x.poster_url), x.id)
                )
                keep = items[0]
                for dup in items[1:]:
                    self.stdout.write(f"Removing (Title duplicate): {dup}")
                    merge_and_delete(keep, dup)
                    removed += 1

        self.stdout.write(
            self.style.SUCCESS(f"Done. {removed} duplicate media entries removed.")
        )