from django.contrib.gis.db import models
from .base import SpatialComponent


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
    # Geometría: Huella específica de esta planta (puede diferir de la baja)
    geometry = models.PolygonField(srid=0, help_text="Geometría en píxeles del plano de esta planta")

    _child_relation = 'spaces'

    @property
    def is_leaf(self) -> bool:
        return False

    class Meta:
        unique_together = ('building', 'level')
        ordering = ['level']

    def __str__(self):
        return f"{self.building.code} - {self.name}"
