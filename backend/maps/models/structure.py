from django.contrib.gis.db import models
from .base import SpatialComponent


class FloorVersion(models.Model):
    """Versión aprobada del modelo espacial de una planta."""
    floor = models.ForeignKey('Floor', on_delete=models.CASCADE, related_name='versions')
    version_number = models.PositiveIntegerField()
    geometry = models.PolygonField(
        srid=0,
        help_text="Frontera de la planta en el marco local de píxeles de esta versión",
    )
    source_plan = models.ForeignKey(
        'maps.SpatialPlan', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='created_floor_versions',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['floor_id', 'version_number']
        constraints = [
            models.UniqueConstraint(fields=('floor', 'version_number'), name='unique_floor_version_number'),
        ]

    def clean(self):
        from django.core.exceptions import ValidationError
        from ..geometry_utils import ensure_valid_pixel_geometry
        try:
            self.geometry = ensure_valid_pixel_geometry(self.geometry, 'floor version geometry')
        except ValueError as exc:
            raise ValidationError({'geometry': str(exc)}) from exc

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        self.clean()
        if self.pk:
            for relation in ('spaces', 'navigation_edges', 'portals', 'vertical_connections'):
                for child in getattr(self, relation).only('pk', 'geometry'):
                    if child.geometry and not self.geometry.covers(child.geometry):
                        raise ValidationError({'geometry': f'La nueva frontera dejaría fuera una geometría asociada ({relation}).'})
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"Versión {self.version_number} - {self.floor}"


class Campus(models.Model, SpatialComponent):
    """Representa el recinto universitario global."""
    name = models.CharField(max_length=100, unique=True)
    institution = models.CharField(max_length=200, blank=True, default="")
    slug = models.SlugField(max_length=100, unique=True)
    # Geometría: Polígono que delimita todo el campus exterior
    geometry = models.PolygonField(srid=0, help_text="Geometría en píxeles del plano asociado al campus")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    _child_relation = 'buildings'

    @property
    def is_leaf(self) -> bool:
        return False

    def __str__(self):
        return f"Campus: {self.name}"

    class Meta:
        verbose_name_plural = "Campuses"


class Building(models.Model, SpatialComponent):
    """Representa un edificio físico dentro de un campus."""
    campus = models.ForeignKey(Campus, on_delete=models.CASCADE, related_name='buildings')
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=10, unique=True, help_text="Código identificador del edificio (ej: EPS-I)")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    metadata = models.JSONField(default=dict, blank=True)
    # Geometría: Polígono del contorno en planta baja del edificio
    geometry = models.PolygonField(srid=0, help_text="Geometría en píxeles del plano del campus")

    _child_relation = 'floors'

    @property
    def is_leaf(self) -> bool:
        return False

    def __str__(self):
        return f"{self.name} - ({self.code})"


class Floor(models.Model, SpatialComponent):
    """Representa una planta/piso específico de un edificio."""
    building = models.ForeignKey(Building, on_delete=models.CASCADE, related_name='floors')
    level = models.IntegerField(help_text="Número de planta (0=Baja, 1=Primera, -1=Sótano)")
    name = models.CharField(max_length=50, help_text="Nombre de la planta (ej: Planta Primera)")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    active_version = models.ForeignKey(
        FloorVersion, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='active_for_floors',
    )

    _child_relation = 'spaces'

    @property
    def is_leaf(self) -> bool:
        return False

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.active_version_id and self.pk and self.active_version.floor_id != self.pk:
            raise ValidationError({'active_version': 'La versión activa debe pertenecer a esta planta.'})

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    def get_total_area(self) -> float:
        return self.active_version.geometry.area if self.active_version_id else 0.0

    def get_children(self):
        return self.active_version.spaces.all() if self.active_version_id else []

    class Meta:
        unique_together = ('building', 'level')
        ordering = ['level']

    def __str__(self):
        return f"{self.building.code} - {self.name}"
