from django.contrib import admin

from .models import Topic


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    """공개를 켜고 끄는 곳. 글은 파일에서 고친다(load_topics)."""

    list_display = ("title", "area", "card_count", "is_reviewed", "updated_at")
    list_filter = ("is_reviewed", "area")
    list_editable = ("is_reviewed",)
    search_fields = ("title", "summary", "slug")
    fields = ("title", "summary", "area", "order", "slug", "card_count", "cards", "is_reviewed")
    readonly_fields = ("title", "summary", "area", "order", "slug", "card_count", "cards")

    def has_add_permission(self, request) -> bool:
        return False
