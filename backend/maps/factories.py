import json
from .geometry_utils import ensure_valid_pixel_geometry

class SpatialEntityFactory:
    """
    Fábrica estrictamente alineada con OCP. 
    Cerrada a modificación: no contiene condicionales para tipar entidades.
    Abierta a extensión: se pueden registrar nuevos creadores dinámicamente.
    """
    _registry = {}

    @classmethod
    def register(cls, entity_type: str):
        """Decorador para registrar nuevos creadores sin tocar esta clase."""
        def decorator(creator_class):
            cls._registry[entity_type.lower()] = creator_class
            return creator_class
        return decorator

    @classmethod
    def create(cls, entity_type: str, **kwargs):
        # Normalización geoespacial centralizada
        if 'geometry' in kwargs and kwargs['geometry'] is not None:
            geom_data = kwargs['geometry']
            if isinstance(geom_data, dict):
                geom_data = json.dumps(geom_data)
            kwargs['geometry'] = ensure_valid_pixel_geometry(geom_data)

        creator = cls._registry.get(entity_type.lower())
        if not creator:
            raise ValueError(f"El tipo de entidad '{entity_type}' no está registrado en la fábrica.")
        
        return creator.execute_creation(**kwargs)


# --- CREADORES REGISTRADOS (Estrategias Polymórficas) ---

class BaseCreator:
    @staticmethod
    def execute_creation(**kwargs):
        raise NotImplementedError

@SpatialEntityFactory.register('campus')
class CampusCreator(BaseCreator):
    @staticmethod
    def execute_creation(**kwargs):
        from maps.models import Campus, CampusVersion
        from django.utils.text import slugify
        if 'slug' not in kwargs and 'name' in kwargs:
            kwargs['slug'] = slugify(kwargs['name'])
        campus = Campus.objects.create(name=kwargs.get('name'), slug=kwargs.get('slug'))
        version = CampusVersion.objects.create(
            campus=campus, version_number=1, geometry=kwargs.get('geometry'),
        )
        campus.active_version = version
        campus.save(update_fields=['active_version'])
        return campus, True

@SpatialEntityFactory.register('building')
class BuildingCreator(BaseCreator):
    @staticmethod
    def execute_creation(**kwargs):
        from maps.models import Building, BuildingFootprint
        campus = kwargs.get('campus')
        campus_version = campus.active_version if campus is not None else None
        if campus_version is None:
            raise ValueError('Campus must have an active version before creating a building footprint.')
        building = Building.objects.create(
            code=kwargs.get('code'), name=kwargs.get('name'), campus=campus,
        )
        BuildingFootprint.objects.create(
            building=building, campus_version=campus_version, geometry=kwargs.get('geometry'),
        )
        return building, True

@SpatialEntityFactory.register('floor')
class FloorCreator(BaseCreator):
    @staticmethod
    def execute_creation(**kwargs):
        from maps.models import Floor, FloorVersion
        floor = Floor.objects.create(
            building=kwargs.get('building'),
            level=kwargs.get('level'),
            name=kwargs.get('name')
        )
        version = FloorVersion.objects.create(floor=floor, version_number=1, geometry=kwargs.get('geometry'))
        floor.active_version = version
        floor.save(update_fields=['active_version'])
        return floor, True

@SpatialEntityFactory.register('space')
class SpaceCreator(BaseCreator):
    @staticmethod
    def execute_creation(**kwargs):
        from maps.models import Space
        floor = kwargs.get('floor')
        version = kwargs.get('floor_version') or (floor.active_version if floor else None)
        space = Space.objects.create(
            floor_version=version,
            name=kwargs.get('name'), space_type=kwargs.get('space_type', 'ROOM'),
            geometry=kwargs.get('geometry')
        )
        return space, True

@SpatialEntityFactory.register('edge')
class EdgeCreator(BaseCreator):
    @staticmethod
    def execute_creation(**kwargs):
        from maps.models import NavigationEdge
        return NavigationEdge.objects.get_or_create(
            source_space=kwargs.get('source_space'),
            target_space=kwargs.get('target_space'),
            defaults={
                'floor_version': kwargs.get('floor_version') or kwargs['source_space'].floor_version,
                'name': kwargs.get('name', ''), 'geometry': kwargs.get('geometry'),
                'is_accessible': kwargs.get('is_accessible', True),
            }
        )
