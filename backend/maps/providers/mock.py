import json
import time
from typing import Tuple, Dict, Any
from maps.providers.base import AIExtractionProvider
from maps.models import SpatialPlan
from maps.schemas import SpatialExtractionProposal, WallContourProposal, Point2D, DoorProposal

class MockProceduralAdapter(AIExtractionProvider):
    """
    Adaptador de línea base determinista (sin IA real).
    Retorna un esquema hardcodeado para validar el pipeline asíncrono y la integración con Pydantic.
    """
    def extract_layout(self, spatial_plan: SpatialPlan) -> Tuple[SpatialExtractionProposal, Dict[str, Any]]:
        # Simulamos un tiempo de procesamiento pesado (ej: 3 segundos)
        time.sleep(3)
        
        # El proveedor de prueba reutiliza la frontera activa o propone un lienzo 10x10
        # para que una planta nueva pueda llegar al paso de revisión.
        target = spatial_plan.spatial_object
        active_version = getattr(target, 'active_version', None)
        floor_boundary = (
            json.loads(active_version.geometry.geojson)
            if active_version is not None
            else {'type': 'Polygon', 'coordinates': [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]]}
        )

        # Generamos una propuesta que cumple estrictamente con el contrato de Pydantic
        proposal = SpatialExtractionProposal(
            campus_external_id="mock_campus_01",
            building_code="mock_bld_A",
            floor_level=1,
            floor_boundary=floor_boundary,
            spaces=[
                WallContourProposal(
                    name="Sala de Pruebas",
                    external_id="mock-space-1",
                    confidence=1.0,  # 100% al ser determinista
                    coordinates=[
                        Point2D(x=1.0, y=1.0),
                        Point2D(x=4.0, y=1.0),
                        Point2D(x=4.0, y=9.0),
                        Point2D(x=1.0, y=9.0),
                    ],
                    space_type="ROOM"
                ),
                WallContourProposal(
                    name="Pasillo de Pruebas",
                    external_id="mock-space-2",
                    confidence=1.0,
                    coordinates=[
                        Point2D(x=4.0, y=1.0),
                        Point2D(x=9.0, y=1.0),
                        Point2D(x=9.0, y=9.0),
                        Point2D(x=4.0, y=9.0),
                    ],
                    space_type="CORRIDOR"
                ),
            ],
            doors_and_connections=[
                DoorProposal(
                    name="Puerta de Pruebas",
                    external_id="mock-door-1",
                    confidence=1.0,
                    location=(4.0, 5.0),
                    connects_with=["mock-space-1", "mock-space-2"],
                )
            ]
        )
        
        # Metadatos falsos de facturación
        ai_metadata = {
            "provider": "MockProceduralAdapter",
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "estimated_cost_usd": 0.00
        }
        
        return proposal, ai_metadata
