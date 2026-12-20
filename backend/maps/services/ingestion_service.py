import logging
import json
from ..models import Campus, Floor, SpatialPlan, SpatialPlanStatus
from ..providers.mock import MockProceduralAdapter
from ..schemas import CampusSpatialProposal, FloorSpatialProposal

logger = logging.getLogger(__name__)

PROVIDERS_MAP = {
    'mock': MockProceduralAdapter,
    # Futuras integraciones:
    # 'openai': OpenAIProvider,
    # 'claude': ClaudeVisionProvider,
}


class IngestionService:
    """Servicio para la extracción, preprocesamiento e ingesta con IA de planos espaciales."""

    @classmethod
    def process_plan(cls, plan_id: int, provider_name: str = 'mock') -> SpatialPlan | None:
        """
        Orquesta el preprocesamiento de la imagen, la extracción mediante el adaptador seleccionado
        y la actualización de estados de la máquina de estados.
        """
        try:
            plan = SpatialPlan.objects.get(id=plan_id)
        except SpatialPlan.DoesNotExist:
            logger.error(f"SpatialPlan con ID {plan_id} no encontrado. Abortando procesamiento.")
            return None

        if plan.is_deleted:
            logger.info("SpatialPlan %s está marcado como borrado; se omite su procesamiento.", plan_id)
            return plan

        # 1. Transición a Preprocesamiento
        plan.transition_to(SpatialPlanStatus.PREPROCESSING)

        try:
            # 2. Transición a Extracción
            plan.transition_to(SpatialPlanStatus.EXTRACTING)

            # Inyección de dependencias basada en el parámetro seleccionado
            adapter_class = PROVIDERS_MAP.get(provider_name, MockProceduralAdapter)
            provider = adapter_class()

            # 3. Extraer layout usando el adaptador
            proposal, metadata = provider.extract_layout(plan)
            target = plan.spatial_object
            if isinstance(target, Campus):
                plan.intermediate_proposal = CampusSpatialProposal.model_validate(
                    proposal.model_dump(mode='json')
                ).model_dump(mode='json')
                plan.ai_metadata = metadata
                plan.save(update_fields=['intermediate_proposal', 'ai_metadata'])
                plan.transition_to(SpatialPlanStatus.REQUIRES_REVIEW)
                logger.info('Propuesta de campus %s procesada con %s; requiere revisión.', plan_id, provider_name)
                return plan

            # 4. Convertir la respuesta del proveedor al contrato que revisa y aprueba el humano.
            proposal_data = proposal.model_dump(mode='json')
            spaces_by_id = {}
            spaces = []
            for space in proposal_data.get('spaces', []):
                coordinates = [
                    [point['x'], point['y']] if isinstance(point, dict) else list(point)
                    for point in space.get('coordinates', [])
                ]
                if coordinates and coordinates[0] != coordinates[-1]:
                    coordinates.append(coordinates[0])
                space_id = space['external_id']
                spaces_by_id[space_id] = space
                spaces.append({
                    'external_id': space_id,
                    'name': space['name'],
                    'space_type': space.get('space_type', 'ROOM'),
                    'geometry': {'type': 'Polygon', 'coordinates': [coordinates]},
                    'confidence': space.get('confidence'),
                })

            portals = []
            for door in proposal_data.get('doors_and_connections', []):
                connected_spaces = door.get('connects_with', [])
                if len(connected_spaces) != 2 or any(space_id not in spaces_by_id for space_id in connected_spaces):
                    raise ValueError(f"La puerta '{door.get('external_id')}' debe referenciar dos espacios de la propuesta.")
                portals.append({
                    'external_id': door['external_id'],
                    'name': door.get('name', ''),
                    'type': 'DOOR',
                    'geometry': {'type': 'Point', 'coordinates': list(door['location'])},
                    'space_a': connected_spaces[0],
                    'space_b': connected_spaces[1],
                    'confidence': door.get('confidence'),
                })

            target_floor = target
            if isinstance(target_floor, Floor):
                floor_boundary = proposal_data.get('floor_boundary')
                if floor_boundary is None and target_floor.active_version_id:
                    floor_boundary = json.loads(target_floor.active_version.geometry.geojson)
                if isinstance(floor_boundary, dict):
                    floor_boundary.pop('crs', None)
                normalized_proposal = {
                    'schema_version': '1.0',
                    'coordinate_space': {
                        'type': 'pixel', 'origin': 'top_left', 'srid': 0,
                    },
                    'floor_boundary': floor_boundary,
                    'spaces': spaces,
                    'portals': portals,
                    'navigation_edges': proposal_data.get('navigation_edges', []),
                }
                plan.intermediate_proposal = FloorSpatialProposal.model_validate(
                    normalized_proposal
                ).model_dump(mode='json')
            else:
                # Mantener disponible la extracción genérica de campus/edificio; su aprobación
                # requiere flujos de versionado propios que quedan fuera de este bloque.
                plan.intermediate_proposal = proposal.model_dump(mode='json')
            plan.ai_metadata = metadata
            plan.save(update_fields=['intermediate_proposal', 'ai_metadata'])

            # 5. Finalizar con éxito
            plan.transition_to(SpatialPlanStatus.REQUIRES_REVIEW)
            logger.info(f"Plano {plan_id} procesado exitosamente usando {provider_name}. Requiere revisión manual.")
            return plan

        except Exception as e:
            logger.exception(f"Error procesando el plano {plan_id}")
            plan.transition_to(SpatialPlanStatus.FAILED, error_message=str(e))
            raise e
