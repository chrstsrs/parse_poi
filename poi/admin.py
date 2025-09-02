from django.contrib import admin
from .models import PoI


@admin.register(PoI)
class PoIAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "external_id", "category", "ratings_avg")
    search_fields = ("=id", "external_id")
    list_filter = ("category",)
    ordering = ("-id",)
