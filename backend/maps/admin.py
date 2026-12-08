from django.contrib import admin
from .models import Campus, Building, Floor, FloorVersion, Space, NavigationEdge, Portal, VConn


@admin.register(Campus)
class CampusAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'created_at')
    prepopulated_fields = {'slug': ('name',)}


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
