from abc import ABC, abstractmethod

from django.utils.text import slugify

from .geometry_utils import ensure_valid_pixel_geometry
from .models import Building, BuildingFootprint, Campus, CampusVersion, Floor, FloorVersion, NavigationEdge, Space


class SpatialImportStep(ABC):
    """Contrato explícito para cada paso de importación espacial."""

    @abstractmethod
    def process(self, payload, context):
        """Procesa una porción del manifiesto y añade resultados al contexto."""


class CampusImportStep(SpatialImportStep):
    """Responsable exclusivo de crear un Campus desde el manifiesto."""

    def process(self, payload, context):
        campus_data = payload['campus']
        campus = Campus.objects.create(
            slug=slugify(campus_data['name']),
            name=campus_data['name'],
        )
        campus_version = CampusVersion.objects.create(
            campus=campus,
            version_number=1,
            geometry=ensure_valid_pixel_geometry(campus_data['geometry'], 'campus geometry'),
        )
        campus.active_version = campus_version
        campus.save(update_fields=['active_version'])
        context['campus'] = campus
        context['campus_version'] = campus_version
        return campus


class BuildingImportStep(SpatialImportStep):
    """Responsable exclusivo de crear un Building desde el manifiesto."""

    def process(self, payload, context):
        campus = context.get('campus')
        campus_version = context.get('campus_version')
        if campus is None or campus_version is None:
            raise ValueError('Campus and its active version are required before importing a building.')

        building_data = payload['building']
        building = Building.objects.create(
            code=building_data['code'],
            name=building_data['name'],
            campus=campus,
        )
        BuildingFootprint.objects.create(
            building=building,
            campus_version=campus_version,
            geometry=ensure_valid_pixel_geometry(building_data['geometry'], 'building geometry'),
        )
        context['building'] = building
        return building


class FloorImportStep(SpatialImportStep):
    """Responsable exclusivo de crear una Floor desde el manifiesto."""

    def process(self, payload, context):
        building = context.get('building')
        if building is None:
            raise ValueError('Building is required before importing a floor.')

        floor_data = payload['floor']
        floor = Floor.objects.create(
            building=building,
            level=floor_data['level'],
            name=floor_data['name'],
        )
        version = FloorVersion.objects.create(
            floor=floor,
            version_number=1,
            geometry=ensure_valid_pixel_geometry(floor_data['geometry'], 'floor geometry'),
        )
        floor.active_version = version
        floor.save(update_fields=['active_version'])
        context['floor'] = floor
        context['floor_version'] = version
        return floor


class SpaceImportStep(SpatialImportStep):
    """Responsable exclusivo de crear espacios desde el manifiesto."""

    def process(self, payload, context):
        floor = context.get('floor')
        floor_version = context.get('floor_version')
        if floor is None:
            raise ValueError('Floor is required before importing spaces.')

        spaces_map = {}
        allowed_space_types = {choice[0] for choice in Space.SPACE_TYPES}
        for space_data in payload.get('spaces', []):
            proposal_id = space_data['proposal_id']
            if not proposal_id:
                raise ValueError('Every imported space must have a non-empty proposal_id.')
            if proposal_id in spaces_map:
                raise ValueError(f'Duplicate proposal_id for imported space: {proposal_id}')
            space_type = space_data['space_type']
            if space_type not in allowed_space_types:
                raise ValueError(f'Unsupported space_type for imported space: {space_type}')

            space = Space.objects.create(
                floor_version=floor_version,
                name=space_data['name'],
                space_type=space_type,
                geometry=ensure_valid_pixel_geometry(space_data['geometry'], 'space geometry'),
            )
            spaces_map[proposal_id] = space

        context['spaces'] = spaces_map
        return spaces_map


class NavigationEdgeImportStep(SpatialImportStep):
    """Responsable exclusivo de crear o recuperar aristas de navegación."""

    def process(self, payload, context):
        spaces_map = context.get('spaces', {})
        if not spaces_map:
            raise ValueError('Spaces are required before importing navigation edges.')

        edges = []
        for edge_data in payload.get('edges', []):
            source = spaces_map.get(edge_data['source_proposal_id'])
            target = spaces_map.get(edge_data['target_proposal_id'])

            if not source or not target:
                continue

            edge, created = NavigationEdge.objects.get_or_create(
                source_space=source,
                target_space=target,
                defaults={
                    'floor_version': source.floor_version,
                    'name': edge_data['name'],
                    'geometry': ensure_valid_pixel_geometry(edge_data['geometry'], 'edge geometry'),
                    'is_accessible': True,
                },
            )
            edges.append((edge, created))

        context['edges'] = edges
        return edges


class ImportComposite(SpatialImportStep):
    """Componente compuesto que ejecuta varios pasos de importación en secuencia."""

    def __init__(self, steps=None):
        self._steps = []
        if steps:
            for step in steps:
                self.add(step)

    def add(self, step):
        self._steps.append(step)

    def process(self, payload, context):
        for step in self._steps:
            step.process(payload, context)
        return context


class SpatialEntityFactory:
    """Factory explícita para construir handlers de importación por tipo de entidad."""

    def __init__(self, handlers=None):
        self._handlers = handlers or {
            'campus': CampusImportStep(),
            'building': BuildingImportStep(),
            'floor': FloorImportStep(),
            'spaces': SpaceImportStep(),
            'edges': NavigationEdgeImportStep(),
        }

    def register_handler(self, entity_type, handler):
        self._handlers[entity_type] = handler

    def create_handler(self, entity_type):
        handler = self._handlers.get(entity_type)
        if handler is None:
            raise ValueError(f'No handler registered for entity type: {entity_type}')
        return handler
