import json

from django.contrib.gis.geos import GEOSGeometry
from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.utils import timezone
from pydantic import ValidationError as PydanticValidationError

from ..geometry_utils import ensure_valid_pixel_geometry
from ..schemas import FloorSpatialProposal
from ..models import (
    Floor,
    FloorVersion,
    NavigationEdge,
    Portal,
    Space,
    SpatialPlan,
    SpatialPlanStatus,
)


class ApprovalService:
    """Persiste la propuesta espacial revisada y activa su versión de planta."""

    @classmethod
    def approve_plan(cls, plan_id: int, edited_draft_data: dict = None, reviewed_by=None,
                     review_notes: str = "") -> tuple[SpatialPlan, dict]:
        """Guarda una versión candidata y la activa solo si se completa toda la aprobación."""
        with transaction.atomic():
            plan, created_entities, persistence_error = cls._approve_plan_in_transaction(
                plan_id=plan_id,
                edited_draft_data=edited_draft_data,
                reviewed_by=reviewed_by,
                review_notes=review_notes,
            )

        # La excepción se propaga después del commit para conservar la versión parcial
        # y las entidades guardadas, pero la planta continúa apuntando a su versión activa previa.
        if persistence_error is not None:
            raise persistence_error
        return plan, created_entities

    @staticmethod
    def _parse_geometry(value, expected_type, field_name):
        try:
            if isinstance(value, GEOSGeometry):
                geometry = value.clone()
            elif isinstance(value, dict):
                geometry = GEOSGeometry(json.dumps(value))
                # GeoJSON se interpreta a menudo como EPSG:4326; aquí son píxeles locales.
                geometry.srid = 0
            else:
                raise ValueError(f'{field_name} debe ser una geometría GeoJSON.')
            geometry = ensure_valid_pixel_geometry(geometry, field_name)
        except Exception as exc:
            raise ValueError(f'Geometría no válida en {field_name}: {exc}') from exc

        if geometry.geom_type != expected_type:
            raise ValueError(f'{field_name} debe ser una geometría {expected_type}.')
        return geometry

    @classmethod
    def _approve_plan_in_transaction(cls, plan_id: int, edited_draft_data: dict = None, reviewed_by=None,
                                    review_notes: str = "") -> tuple[SpatialPlan, dict, Exception | None]:
        """Crea una candidata y devuelve cualquier fallo de persistencia sin revertir lo ya guardado."""
        plan = get_object_or_404(SpatialPlan.objects.select_for_update(), pk=plan_id)

        if plan.is_deleted:
            raise ValueError('Un plano marcado como borrado no puede aprobarse.')
        if plan.status != SpatialPlanStatus.REQUIRES_REVIEW:
            raise ValueError(f"El plano no se encuentra en estado REQUIRES_REVIEW (estado actual: {plan.status}).")

        proposal_data = edited_draft_data if edited_draft_data is not None else plan.intermediate_proposal
        try:
            validated_proposal = FloorSpatialProposal.model_validate(proposal_data)
            proposal = validated_proposal.model_dump(mode='python')
            normalized_proposal = validated_proposal.model_dump(mode='json')
        except PydanticValidationError as exc:
            raise ValueError(f'La propuesta de planta no cumple el contrato espacial: {exc}') from exc

        target = plan.spatial_object
        if not isinstance(target, Floor):
            raise ValueError('La aprobación espacial requiere un SpatialPlan asociado a una Floor.')
        floor = get_object_or_404(Floor.objects.select_for_update(), pk=target.pk)
        spaces_data = proposal['spaces']
        portals_data = proposal.get('portals', [])
        edges_data = proposal.get('navigation_edges', [])

        boundary = cls._parse_geometry(proposal['floor_boundary'], 'Polygon', 'floor_boundary')

        prepared_spaces = []
        space_indexes = {}
        valid_space_types = {choice[0] for choice in Space.SPACE_TYPES}
        for index, item in enumerate(spaces_data):
            if not isinstance(item, dict):
                raise ValueError(f'El espacio {index} debe ser un objeto.')
            external_id = item['external_id']
            if not isinstance(external_id, str) or not external_id.strip():
                raise ValueError('El external_id de cada espacio debe ser texto no vacío.')
            if external_id in space_indexes:
                raise ValueError(f'Identificador de espacio repetido: {external_id}.')
            name = item.get('name') or 'Espacio Detectado'
            if len(name) > 100:
                raise ValueError(f'El nombre del espacio {external_id} supera 100 caracteres.')
            space_type = item['space_type']
            if space_type not in valid_space_types:
                raise ValueError(f'Tipo de espacio no válido en {external_id}: {space_type}.')
            metadata = item.get('metadata') or {}
            if not isinstance(metadata, dict):
                raise ValueError(f'Los metadatos del espacio {external_id} deben ser un objeto.')
            geometry = cls._parse_geometry(item['geometry'], 'Polygon', f'space {external_id}')
            if not boundary.covers(geometry):
                raise ValueError(f'El espacio {external_id} queda fuera de la frontera de la planta.')
            space_indexes[external_id] = index
            prepared_spaces.append({
                'external_id': external_id,
                'name': name,
                'space_type': space_type,
                'geometry': geometry,
                'metadata': metadata,
                'confidence': item.get('confidence'),
            })

        prepared_portals = []
        for index, item in enumerate(portals_data):
            if not isinstance(item, dict):
                raise ValueError(f'El portal {index} debe ser un objeto.')
            space_a_id = item.get('space_a')
            space_b_id = item.get('space_b')
            if not isinstance(space_a_id, str) or not isinstance(space_b_id, str):
                raise ValueError('Los identificadores de los dos espacios de un portal deben ser texto.')
            if space_a_id not in space_indexes or space_b_id not in space_indexes:
                raise ValueError(f'El portal {item.get("external_id", index)} debe referenciar dos espacios de la propuesta.')
            if space_a_id == space_b_id:
                raise ValueError('Un portal debe conectar dos espacios distintos.')
            portal_type = item.get('type', Portal.PortalType.DOOR)
            if portal_type not in Portal.PortalType.values:
                raise ValueError(f'Tipo de portal no válido: {portal_type}.')
            portal_name = item.get('name', '')
            if len(portal_name) > 100:
                raise ValueError('El nombre de un portal supera 100 caracteres.')
            metadata = item.get('metadata') or {}
            if not isinstance(metadata, dict):
                raise ValueError('Los metadatos del portal deben ser un objeto.')
            geometry = cls._parse_geometry(item.get('geometry'), 'Point', f'portal {item.get("external_id", index)}')
            if not boundary.covers(geometry):
                raise ValueError('El portal queda fuera de la frontera de la planta.')
            space_a = prepared_spaces[space_indexes[space_a_id]]
            space_b = prepared_spaces[space_indexes[space_b_id]]
            if not geometry.intersects(space_a['geometry']) or not geometry.intersects(space_b['geometry']):
                raise ValueError('El portal debe intersectar las geometrías de sus dos espacios.')
            prepared_portals.append({
                'name': portal_name,
                'type': portal_type,
                'geometry': geometry,
                'space_a_id': space_a_id,
                'space_b_id': space_b_id,
                'metadata': metadata,
                'external_id': item.get('external_id'),
                'confidence': item.get('confidence'),
            })

        prepared_edges = []
        for index, item in enumerate(edges_data):
            if not isinstance(item, dict):
                raise ValueError(f'La arista {index} debe ser un objeto.')
            source_id = item.get('source_space')
            target_id = item.get('target_space')
            if not isinstance(source_id, str) or not isinstance(target_id, str):
                raise ValueError('Los identificadores de origen y destino de una arista deben ser texto.')
            if source_id not in space_indexes or target_id not in space_indexes:
                raise ValueError(f'La arista {item.get("external_id", index)} debe referenciar dos espacios de la propuesta.')
            if source_id == target_id:
                raise ValueError('Una arista de navegación debe conectar dos espacios distintos.')
            name = item.get('name', '')
            if len(name) > 100:
                raise ValueError('El nombre de una arista de navegación supera 100 caracteres.')
            if not isinstance(item.get('is_accessible', True), bool):
                raise ValueError('is_accessible debe ser un valor booleano.')
            geometry = cls._parse_geometry(item.get('geometry'), 'LineString', f'navigation edge {item.get("external_id", index)}')
            if not boundary.covers(geometry):
                raise ValueError('La arista queda fuera de la frontera de la planta.')
            source_space = prepared_spaces[space_indexes[source_id]]
            target_space = prepared_spaces[space_indexes[target_id]]
            if not geometry.intersects(source_space['geometry']) or not geometry.intersects(target_space['geometry']):
                raise ValueError('La arista debe tocar las geometrías de sus espacios de origen y destino.')
            prepared_edges.append({
                'name': name,
                'geometry': geometry,
                'source_space_id': source_id,
                'target_space_id': target_id,
                'is_accessible': item.get('is_accessible', True),
            })

        last_number = FloorVersion.objects.filter(floor=floor).aggregate(
            last_number=Max('version_number')
        )['last_number'] or 0
        new_version = FloorVersion.objects.create(
            floor=floor,
            version_number=last_number + 1,
            geometry=boundary,
            source_plan=plan,
        )

        created_spaces = {}
        for item in prepared_spaces:
            metadata = dict(item['metadata'])
            metadata['external_id'] = item['external_id']
            if item['confidence'] is not None:
                metadata['confidence'] = item['confidence']
            try:
                with transaction.atomic():
                    space = Space.objects.create(
                        floor_version=new_version,
                        name=item['name'],
                        space_type=item['space_type'],
                        geometry=item['geometry'],
                        metadata=metadata,
                    )
            except Exception as exc:
                return plan, cls._created_entities(new_version, created_spaces, [], []), exc
            created_spaces[item['external_id']] = space

        created_portals = []
        for item in prepared_portals:
            metadata = dict(item['metadata'])
            if item['external_id'] is not None:
                metadata['external_id'] = item['external_id']
            if item['name']:
                metadata['name'] = item['name']
            if item['confidence'] is not None:
                metadata['confidence'] = item['confidence']
            try:
                with transaction.atomic():
                    portal = Portal.objects.create(
                        floor_version=new_version,
                        type=item['type'],
                        geometry=item['geometry'],
                        space_a=created_spaces[item['space_a_id']],
                        space_b=created_spaces[item['space_b_id']],
                        metadata=metadata,
                        validation_status=SpatialPlanStatus.APPROVED,
                    )
            except Exception as exc:
                return plan, cls._created_entities(new_version, created_spaces, created_portals, []), exc
            created_portals.append(portal)

        created_edges = []
        for item in prepared_edges:
            try:
                with transaction.atomic():
                    edge = NavigationEdge.objects.create(
                        floor_version=new_version,
                        name=item['name'],
                        geometry=item['geometry'],
                        source_space=created_spaces[item['source_space_id']],
                        target_space=created_spaces[item['target_space_id']],
                        is_accessible=item['is_accessible'],
                    )
            except Exception as exc:
                return plan, cls._created_entities(new_version, created_spaces, created_portals, created_edges), exc
            created_edges.append(edge)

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

                # La activación es la última escritura del bloque de aprobación.
                floor.active_version = new_version
                floor.save(update_fields=['active_version'])
        except Exception as exc:
            return plan, cls._created_entities(new_version, created_spaces, created_portals, created_edges), exc

        return plan, cls._created_entities(new_version, created_spaces, created_portals, created_edges), None

    @staticmethod
    def _created_entities(new_version, created_spaces, created_portals, created_edges):
        return {
            'floor_version_id': new_version.pk,
            'space_ids': [space.pk for space in created_spaces.values()],
            'portal_ids': [portal.pk for portal in created_portals],
            'navigation_edge_ids': [edge.pk for edge in created_edges],
        }
