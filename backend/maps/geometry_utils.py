import json
from django.contrib.gis.geos import GEOSGeometry, GEOSException
from rest_framework import serializers
from rest_framework_gis.fields import GeometryField


def ensure_valid_pixel_geometry(value, field_name='geometry'):
    """Parse geometry in the local pixel frame (SRID 0), without CRS transforms."""
    if isinstance(value, GEOSGeometry):
        geometry = value
    elif isinstance(value, (str, dict)):
        try:
            geometry = GEOSGeometry(value if isinstance(value, str) else __import__('json').dumps(value))
        except Exception as exc:
            raise ValueError(f'Invalid {field_name} geometry: {exc}') from exc
    else:
        raise ValueError(f'Unsupported {field_name} type: {type(value).__name__}')
    if geometry.srid not in (None, 0):
        raise ValueError(f'{field_name} must use local pixel coordinates (SRID 0).')
    geometry.srid = 0
    for coord in _iter_coordinates(geometry):
        if len(coord) != 2 or coord[0] < 0 or coord[1] < 0:
            raise ValueError(f'{field_name} must contain non-negative 2D pixel coordinates: {coord}')
    if not geometry.valid:
        raise ValueError(f'{field_name} is not a valid geometry.')
    return geometry


class CustomGeometryField(GeometryField):
    """Geometry JSON field for local pixel coordinates (not RFC 7946 GeoJSON)."""
    def to_internal_value(self, value):
        try:
            if isinstance(value, dict):
                geom = GEOSGeometry(json.dumps(value))
                # GeoJSON parsers commonly assume EPSG:4326; these coordinates are explicitly local.
                geom.srid = 0
            else:
                geom = GEOSGeometry(value)
            return ensure_valid_pixel_geometry(geom)
        except (serializers.ValidationError, GEOSException, ValueError) as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def to_representation(self, value):
        if value is None:
            return None
        return json.loads(value.geojson)


def _iter_coordinates(geometry):
    geom_type = geometry.geom_type
    coords = getattr(geometry, 'coords', None)
    if geom_type == 'Point':
        if coords:
            yield coords
    elif geom_type in {'LineString', 'LinearRing'}:
        yield from coords
    elif geom_type == 'Polygon':
        for ring in coords:
            yield from ring
    elif geom_type == 'MultiPoint':
        yield from coords
    elif geom_type == 'MultiLineString':
        for line in coords:
            yield from line
    elif geom_type == 'MultiPolygon':
        for polygon in coords:
            for ring in polygon:
                yield from ring
    elif geom_type == 'GeometryCollection':
        for part in geometry:
            yield from _iter_coordinates(part)
    else:
        raise ValueError(f'Unsupported geometry type: {geom_type}')
