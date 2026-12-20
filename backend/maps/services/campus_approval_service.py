import json

from django.contrib.gis.geos import GEOSGeometry
from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.utils import timezone
from pydantic import ValidationError as PydanticValidationError

from ..geometry_utils import ensure_valid_pixel_geometry
from ..models import Building, BuildingFootprint, Campus, CampusVersion, SpatialPlan, SpatialPlanStatus
from ..schemas import CampusSpatialProposal


class CampusApprovalService:
    """Persiste la propuesta de un campus y activa su versión solo al completar las huellas."""

    @classmethod
    def approve_plan(cls, plan_id: int, edited_draft_data: dict = None, reviewed_by=None,
                     review_notes: str = '') -> tuple[SpatialPlan, dict]:
        with transaction.atomic():
            plan, created_entities, persistence_error = cls._approve_in_transaction(
                plan_id, edited_draft_data, reviewed_by, review_notes,
            )
        if persistence_error is not None:
            raise persistence_error
        return plan, created_entities

    @staticmethod
    def _parse_polygon(value, field_name):
        try:
            geometry = GEOSGeometry(json.dumps(value)) if isinstance(value, dict) else value.clone()
            geometry.srid = 0
            geometry = ensure_valid_pixel_geometry(geometry, field_name)
        except Exception as exc:
            raise ValueError(f'Geometría no válida en {field_name}: {exc}') from exc
        if geometry.geom_type != 'Polygon':
            raise ValueError(f'{field_name} debe ser una geometría Polygon.')
        return geometry

    @classmethod
    def _approve_in_transaction(cls, plan_id, edited_draft_data, reviewed_by, review_notes):
        plan = get_object_or_404(SpatialPlan.objects.select_for_update(), pk=plan_id)
        if plan.is_deleted:
            raise ValueError('Un plano marcado como borrado no puede aprobarse.')
        if plan.status != SpatialPlanStatus.REQUIRES_REVIEW:
            raise ValueError(
                f'El plano no se encuentra en estado REQUIRES_REVIEW (estado actual: {plan.status}).'
            )

        try:
            raw_proposal = edited_draft_data if edited_draft_data is not None else plan.intermediate_proposal
            validated = CampusSpatialProposal.model_validate(raw_proposal)
            proposal = validated.model_dump(mode='python')
            normalized_proposal = validated.model_dump(mode='json')
        except PydanticValidationError as exc:
            raise ValueError(f'La propuesta de campus no cumple el contrato espacial: {exc}') from exc

        target = plan.spatial_object
        if not isinstance(target, Campus):
            raise ValueError('La aprobación de esta propuesta requiere un SpatialPlan asociado a un Campus.')
        campus = get_object_or_404(Campus.objects.select_for_update(), pk=target.pk)

        boundary = cls._parse_polygon(proposal['campus_boundary'], 'campus_boundary')
        prepared_footprints = []
        seen_building_ids = set()
        for item in proposal['building_footprints']:
            building_id = item['building_id']
            if building_id in seen_building_ids:
                raise ValueError(f'El edificio {building_id} aparece más de una vez en la propuesta.')
            seen_building_ids.add(building_id)
            building = Building.objects.filter(pk=building_id, campus=campus).first()
            if building is None:
                raise ValueError(f'El edificio {building_id} no pertenece al campus {campus.pk}.')
            geometry = cls._parse_polygon(item['geometry'], f'building footprint {building_id}')
            if not boundary.covers(geometry):
                raise ValueError(f'La huella del edificio {building_id} queda fuera del campus.')
            prepared_footprints.append((building, geometry))

        last_number = CampusVersion.objects.filter(campus=campus).aggregate(
            last_number=Max('version_number'),
        )['last_number'] or 0
        version = CampusVersion.objects.create(
            campus=campus,
            version_number=last_number + 1,
            geometry=boundary,
            source_plan=plan,
        )

        created_footprints = []
        for building, geometry in prepared_footprints:
            try:
                with transaction.atomic():
                    footprint = BuildingFootprint.objects.create(
                        campus_version=version,
                        building=building,
                        geometry=geometry,
                    )
            except Exception as exc:
                return plan, {
                    'campus_id': campus.pk,
                    'campus_version_id': version.pk,
                    'building_footprint_ids': [item.pk for item in created_footprints],
                }, exc
            created_footprints.append(footprint)

        try:
            with transaction.atomic():
                plan.status = SpatialPlanStatus.APPROVED
                plan.reviewed_by = reviewed_by
                plan.reviewed_at = timezone.now()
                plan.review_notes = review_notes
                if edited_draft_data is not None:
                    plan.intermediate_proposal = normalized_proposal
                plan.save(update_fields=[
                    'status', 'reviewed_by', 'reviewed_at', 'review_notes',
                    'intermediate_proposal', 'updated_at',
                ])
                campus.active_version = version
                campus.save(update_fields=['active_version'])
        except Exception as exc:
            return plan, {
                'campus_id': campus.pk,
                'campus_version_id': version.pk,
                'building_footprint_ids': [item.pk for item in created_footprints],
            }, exc

        return plan, {
            'campus_id': campus.pk,
            'campus_version_id': version.pk,
            'building_footprint_ids': [item.pk for item in created_footprints],
        }, None
