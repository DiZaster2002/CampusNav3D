from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.contrib.gis.geos import Polygon
from django.utils import timezone

from ..models import SpatialPlan, SpatialPlanStatus, Space, Floor, FloorVersion
from ..geometry_utils import ensure_valid_pixel_geometry


class ApprovalService:
    """Servicio especializado en la conversión de propuestas JSON a entidades GIS en PostGIS."""

    @classmethod
    @transaction.atomic
    def approve_plan(cls, plan_id: int, edited_draft_data: dict = None, reviewed_by=None,
                     review_notes: str = "") -> tuple[SpatialPlan, list[int]]:
        """
        Valida la propuesta, crea una FloorVersion con sus espacios y la activa
        junto con la aprobación del plan dentro de una transacción atómica.
        """
        plan = get_object_or_404(SpatialPlan, pk=plan_id)

        if plan.is_deleted:
            raise ValueError('Un plano marcado como borrado no puede aprobarse.')

        if plan.status != SpatialPlanStatus.REQUIRES_REVIEW:
            raise ValueError(f"El plano no se encuentra en estado REQUIRES_REVIEW (estado actual: {plan.status}).")

        intermediate_proposal = edited_draft_data or plan.intermediate_proposal

        if not intermediate_proposal:
            raise ValueError("No existen datos de borrador (intermediate_proposal) asociados a este plano.")

        spaces_data = intermediate_proposal.get('spaces', [])

        if not spaces_data or len(spaces_data) == 0:
            raise ValueError("No se puede aprobar un plano sin geometría. La propuesta no contiene ningún espacio/recinto válido.")

        target_obj = plan.spatial_object
        if not isinstance(target_obj, Floor):
            raise ValueError('La aprobación de espacios requiere un SpatialPlan asociado a una Floor.')

        previous_version = target_obj.active_version
        if previous_version is None:
            raise ValueError('La planta necesita una versión activa para establecer la frontera de la nueva versión.')

        last_number = FloorVersion.objects.filter(floor=target_obj).aggregate(
            last_number=Max('version_number')
        )['last_number'] or 0
        new_version = FloorVersion.objects.create(
            floor=target_obj,
            version_number=last_number + 1,
            geometry=previous_version.geometry.clone(),
            source_plan=plan,
        )

        created_spaces = []

        for space_info in spaces_data:
            coords = list(space_info.get('coordinates', []))
            if len(coords) >= 3:
                # Garantizar polígono cerrado para PostGIS
                if coords[0] != coords[-1]:
                    coords.append(coords[0])

                try:
                    poly = ensure_valid_pixel_geometry(Polygon(coords), 'space geometry')
                    space = Space.objects.create(
                        floor_version=new_version,
                        name=space_info.get('name', 'Espacio Detectado'),
                        space_type=space_info.get('type', 'ROOM'),
                        geometry=poly
                    )
                    created_spaces.append(space.id)

                except Exception as e:
                    raise ValueError(f"Error al crear el espacio '{space_info.get('name')}': {str(e)}")

        plan.status = SpatialPlanStatus.APPROVED
        plan.reviewed_by = reviewed_by
        plan.reviewed_at = timezone.now()
        plan.review_notes = review_notes
        if edited_draft_data:
            plan.intermediate_proposal = edited_draft_data
        plan.save(update_fields=[
            'status', 'reviewed_by', 'reviewed_at', 'review_notes',
            'intermediate_proposal', 'updated_at',
        ])

        target_obj.active_version = new_version
        target_obj.save(update_fields=['active_version'])

        return plan, created_spaces
