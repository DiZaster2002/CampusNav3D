from django.contrib import admin
from django.db import transaction
from .models import (
    Campus, CampusVersion, Building, BuildingFootprint, Floor, FloorVersion,
    Space, NavigationEdge, Portal, VConn, SpatialPlan,
)
from .services import PlanService


@admin.register(Campus)
class CampusAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'created_at')
    prepopulated_fields = {'slug': ('name',)}


@admin.register(CampusVersion)
class CampusVersionAdmin(admin.ModelAdmin):
    list_display = ('campus', 'version_number', 'source_plan', 'created_at')
    list_filter = ('campus',)
    ordering = ('campus', 'version_number')


@admin.register(BuildingFootprint)
class BuildingFootprintAdmin(admin.ModelAdmin):
    list_display = ('building', 'campus_version')
    list_filter = ('campus_version__campus', 'campus_version')


@admin.register(Building)
class BuildingAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'campus')
    search_fields = ('name', 'code')
    list_filter = ('campus',)


@admin.register(Floor)
class FloorAdmin(admin.ModelAdmin):
    list_display = ('name', 'level', 'building')
    list_filter = ('building',)
    ordering = ('building', 'level')


@admin.register(FloorVersion)
class FloorVersionAdmin(admin.ModelAdmin):
    list_display = ('floor', 'version_number', 'source_plan', 'created_at')
    list_filter = ('floor__building',)


@admin.register(Space)
class SpaceAdmin(admin.ModelAdmin):
    list_display = ('name', 'space_type', 'floor')
    list_filter = ('space_type', 'floor_version__floor__building', 'floor_version__floor')
    search_fields = ('name',)


@admin.register(NavigationEdge)
class NavigationEdgeAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'source_space', 'target_space', 'is_accessible')
    list_filter = ('is_accessible', 'source_space__floor_version__floor__building')
    search_fields = ('name',)


@admin.register(Portal)
class PortalAdmin(admin.ModelAdmin):
    list_display = ('id', 'type', 'floor', 'space_a', 'space_b', 'validation_status')


@admin.register(VConn)
class VConnAdmin(admin.ModelAdmin):
    list_display = ('id', 'type', 'group_id', 'space', 'vconn_next', 'validation_status')


@admin.register(SpatialPlan)
class SpatialPlanAdmin(admin.ModelAdmin):
    list_display = ('id', 'target_object', 'status', 'file_hash', 'reviewed_at', 'deleted_at', 'created_at')
    list_filter = ('status', 'deleted_at', 'reviewed_at')
    search_fields = ('file_hash', 'error_log', 'review_notes')
    readonly_fields = ('file_hash', 'created_at', 'updated_at', 'reviewed_at', 'deleted_at', 'deleted_by')
    actions = ('mark_selected_as_deleted',)

    @admin.display(description='Objeto asociado')
    def target_object(self, obj):
        return obj.spatial_object

    @admin.action(description='Marcar los planos seleccionados como borrados')
    @transaction.atomic
    def mark_selected_as_deleted(self, request, queryset):
        for plan_id in queryset.values_list('pk', flat=True):
            PlanService.soft_delete_plan(plan_id, request.user)

    def has_delete_permission(self, request, obj=None):
        # Los registros se conservan para auditoría; solo se permite el borrado lógico.
        return False
