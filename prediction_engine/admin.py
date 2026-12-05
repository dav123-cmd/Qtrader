from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import ModelCheck, ModelVersion


class ModelCheckInline(admin.TabularInline):
    model = ModelCheck
    extra = 0
    can_delete = False
    readonly_fields = [f.name for f in ModelCheck._meta.fields]


@admin.register(ModelVersion)
class ModelVersionAdmin(admin.ModelAdmin):
    list_display = ("id", "algorithm", "side", "status", "threshold", "holdout_rows", "created_at")
    list_filter = ("status", "algorithm", "side")
    readonly_fields = [f.name for f in ModelVersion._meta.fields]
    inlines = [ModelCheckInline]