from typing import Any, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Point2D(BaseModel):
    x: float = Field(..., description="Coordenada X en píxeles locales")
    y: float = Field(..., description="Coordenada Y en píxeles locales")


class ExtractedElement(BaseModel):
    name: str = Field(..., description="Nombre propuesto para el elemento")
    external_id: str = Field(..., description="Identificador temporal dentro de la propuesta")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Confianza del extractor")


class WallContourProposal(ExtractedElement):
    coordinates: List[Point2D] = Field(..., description="Anillo exterior del espacio")
    space_type: str = Field(default="ROOM", description="Tipo de espacio")


class DoorProposal(ExtractedElement):
    location: Tuple[float, float] = Field(..., description="Punto de paso en píxeles locales")
    connects_with: List[str] = Field(..., min_length=2, max_length=2,
                                     description="external_id de los dos espacios conectados")


class NavigationEdgeProposal(BaseModel):
    external_id: str
    name: str = ""
    source_space: str
    target_space: str
    geometry: dict[str, Any] = Field(..., description="GeoJSON LineString en píxeles locales")
    is_accessible: bool = True


class SpatialExtractionProposal(BaseModel):
    """Contrato de extracción del proveedor; VConn se crea manualmente en otro flujo."""
    campus_external_id: str = ""
    building_code: str = ""
    floor_level: int = 0
    floor_boundary: Optional[dict[str, Any]] = Field(
        default=None,
        description="GeoJSON Polygon de la frontera; si falta, se conserva la frontera activa",
    )
    spaces: List[WallContourProposal] = Field(default_factory=list)
    doors_and_connections: List[DoorProposal] = Field(default_factory=list)
    navigation_edges: List[NavigationEdgeProposal] = Field(default_factory=list)


class ProposalModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class PolygonGeometry(ProposalModel):
    type: Literal['Polygon']
    coordinates: List[List[Tuple[float, float]]]

    @model_validator(mode='after')
    def validate_closed_rings(self):
        if not self.coordinates:
            raise ValueError('Un Polygon debe contener al menos un anillo.')
        if any(len(ring) < 4 or ring[0] != ring[-1] for ring in self.coordinates):
            raise ValueError('Cada anillo del Polygon debe tener al menos cuatro puntos y estar cerrado.')
        return self


class PointGeometry(ProposalModel):
    type: Literal['Point']
    coordinates: Tuple[float, float]


class LineStringGeometry(ProposalModel):
    type: Literal['LineString']
    coordinates: List[Tuple[float, float]] = Field(..., min_length=2)


class FloorSpaceProposal(ProposalModel):
    external_id: str
    name: str = 'Espacio Detectado'
    space_type: Literal['ROOM', 'CORRIDOR', 'STAIRS', 'ELEVATOR', 'RESTROOM', 'RESTRICTED'] = 'ROOM'
    geometry: PolygonGeometry
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class FloorPortalProposal(ProposalModel):
    external_id: str
    name: str = ''
    type: Literal['DOOR', 'VIRTUAL'] = 'DOOR'
    geometry: PointGeometry
    space_a: str
    space_b: str
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class FloorNavigationEdgeProposal(ProposalModel):
    external_id: str
    name: str = ''
    source_space: str
    target_space: str
    geometry: LineStringGeometry
    is_accessible: bool = True


class CoordinateSpace(ProposalModel):
    type: Literal['pixel'] = 'pixel'
    origin: Literal['top_left'] = 'top_left'
    srid: Literal[0] = 0


class FloorSpatialProposal(ProposalModel):
    """Contrato común guardado tras procesar y usado para aprobar una planta."""
    schema_version: Literal['1.0'] = '1.0'
    coordinate_space: CoordinateSpace = Field(default_factory=CoordinateSpace)
    floor_boundary: PolygonGeometry
    spaces: List[FloorSpaceProposal] = Field(..., min_length=1)
    portals: List[FloorPortalProposal] = Field(default_factory=list)
    navigation_edges: List[FloorNavigationEdgeProposal] = Field(default_factory=list)

    @model_validator(mode='after')
    def validate_entity_references(self):
        entity_ids = [
            entity.external_id
            for entity in [*self.spaces, *self.portals, *self.navigation_edges]
        ]
        if any(not entity_id.strip() for entity_id in entity_ids):
            raise ValueError('Los external_id deben ser textos no vacíos.')
        if len(entity_ids) != len(set(entity_ids)):
            raise ValueError('Los external_id deben ser únicos dentro de la propuesta.')

        space_ids = {space.external_id for space in self.spaces}
        for portal in self.portals:
            if portal.space_a not in space_ids or portal.space_b not in space_ids:
                raise ValueError(f'El portal {portal.external_id} referencia un espacio inexistente.')
            if portal.space_a == portal.space_b:
                raise ValueError(f'El portal {portal.external_id} debe conectar espacios distintos.')
        for edge in self.navigation_edges:
            if edge.source_space not in space_ids or edge.target_space not in space_ids:
                raise ValueError(f'La arista {edge.external_id} referencia un espacio inexistente.')
            if edge.source_space == edge.target_space:
                raise ValueError(f'La arista {edge.external_id} debe conectar espacios distintos.')
        return self


class CampusBuildingFootprintProposal(ProposalModel):
    """Huella de un Building existente sobre la imagen del Campus propuesta."""
    building_id: int = Field(..., gt=0)
    geometry: PolygonGeometry


class CampusSpatialProposal(ProposalModel):
    """Instantánea completa del límite y las huellas visibles de un Campus."""
    schema_version: Literal['1.0'] = '1.0'
    coordinate_space: CoordinateSpace = Field(default_factory=CoordinateSpace)
    campus_boundary: PolygonGeometry
    building_footprints: List[CampusBuildingFootprintProposal] = Field(default_factory=list)

    @model_validator(mode='after')
    def validate_unique_buildings(self):
        building_ids = [footprint.building_id for footprint in self.building_footprints]
        if len(building_ids) != len(set(building_ids)):
            raise ValueError('Cada edificio solo puede tener una huella por versión de campus.')
        return self
