import logging
import json
from django.db import transaction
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

    @staticmethod
    def _transition_if_not_deleted(plan_id, new_status, error_message=None):
        """Avanza el estado solo si el plano no fue borrado mientras esperaba el worker."""
        with transaction.atomic():
            plan = SpatialPlan.objects.select_for_update().filter(pk=plan_id).first()
            if plan is None or plan.is_deleted:
                return plan
            plan.transition_to(new_status, error_message=error_message)
            return plan

    @staticmethod
    def _save_proposal_if_not_deleted(plan_id, proposal, metadata):
        """Guarda la propuesta y su estado final en una única sección protegida."""
        with transaction.atomic():
            plan = SpatialPlan.objects.select_for_update().filter(pk=plan_id).first()
            if plan is None or plan.is_deleted:
                return plan
            plan.intermediate_proposal = proposal
            plan.ai_metadata = metadata
            plan.status = SpatialPlanStatus.REQUIRES_REVIEW
            plan.save(update_fields=[
                'intermediate_proposal', 'ai_metadata', 'status', 'updated_at',
            ])
            return plan

    @classmethod
    def process_plan(cls, plan_id: int, provider_name: str = 'mock') -> SpatialPlan | None:
        """
        Orquesta el preprocesamiento de la imagen, la extracción mediante el adaptador seleccionado
        y la actualización de estados de la máquina de estados.
        """
        plan = cls._transition_if_not_deleted(plan_id, SpatialPlanStatus.PREPROCESSING)
        if plan is None:
            logger.error(f"SpatialPlan con ID {plan_id} no encontrado. Abortando procesamiento.")
            return None
        if plan.is_deleted:
            logger.info("SpatialPlan %s está marcado como borrado; se omite su procesamiento.", plan_id)
            return plan

        plan = cls._transition_if_not_deleted(plan_id, SpatialPlanStatus.EXTRACTING)
        if plan is None or plan.is_deleted:
            logger.info("SpatialPlan %s fue borrado antes de iniciar la extracción; se omite.", plan_id)
            return plan

        try:
            # Inyección de dependencias basada en el parámetro seleccionado
            adapter_class = PROVIDERS_MAP.get(provider_name, MockProceduralAdapter)
            provider = adapter_class()

            # 3. Extraer layout usando el adaptador
            proposal, metadata = provider.extract_layout(plan)
            target = plan.spatial_object
            if isinstance(target, Campus):
                normalized_proposal = CampusSpatialProposal.model_validate(
                    proposal.model_dump(mode='json')
                ).model_dump(mode='json')
                saved_plan = cls._save_proposal_if_not_deleted(plan_id, normalized_proposal, metadata)
                if saved_plan is None or saved_plan.is_deleted:
                    logger.info("SpatialPlan %s se borró durante la extracción; se descarta la propuesta.", plan_id)
                    return saved_plan
                logger.info('Propuesta de campus %s procesada con %s; requiere revisión.', plan_id, provider_name)
                return saved_plan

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
                normalized_proposal = FloorSpatialProposal.model_validate(
                    normalized_proposal
                ).model_dump(mode='json')
            else:
                # Mantener disponible la extracción genérica de campus/edificio; su aprobación
                # requiere flujos de versionado propios que quedan fuera de este bloque.
                normalized_proposal = proposal.model_dump(mode='json')
            saved_plan = cls._save_proposal_if_not_deleted(plan_id, normalized_proposal, metadata)
            if saved_plan is None or saved_plan.is_deleted:
                logger.info("SpatialPlan %s se borró durante la extracción; se descarta la propuesta.", plan_id)
                return saved_plan
            logger.info(f"Plano {plan_id} procesado exitosamente usando {provider_name}. Requiere revisión manual.")
            return saved_plan

        except Exception as e:
            failed_plan = cls._transition_if_not_deleted(
                plan_id, SpatialPlanStatus.FAILED, error_message=str(e),
            )
            if failed_plan is None or failed_plan.is_deleted:
                logger.info("SpatialPlan %s se borró durante un fallo de extracción; no se actualiza.", plan_id)
                return failed_plan
            logger.exception(f"Error procesando el plano {plan_id}")
            raise e
