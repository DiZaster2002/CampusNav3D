"""Carga datos repetibles para comprobar navegación y el versionado de plantas por API."""

import hashlib
import math
import struct
import zlib
from uuid import NAMESPACE_URL, uuid5

from django.contrib.contenttypes.models import ContentType
from django.contrib.gis.geos import Point, Polygon
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from maps.models import (
    Building,
    Campus,
    CampusVersion,
    BuildingFootprint,
    Floor,
    FloorVersion,
    Portal,
    SpatialPlan,
    SpatialPlanStatus,
    Space,
    VConn,
)
from maps.navigation_facade import NavigationFacade


ROOM_SHAPES = {
    'Aula A': ((50, 50), (200, 50), (200, 200), (50, 200), (50, 50)),
    'Aula B': ((200, 50), (350, 50), (350, 200), (200, 200), (200, 50)),
    'Aula C': ((125, 200), (275, 200), (275, 350), (125, 350), (125, 200)),
}
PORTAL_POINTS = (
    ('Aula A', 'Aula B', (200, 125)),
    ('Aula A', 'Aula C', (160, 200)),
    ('Aula B', 'Aula C', (240, 200)),
)

# Candidata ligeramente desplazada: sirve para distinguir la versión 2 de la 1.
CANDIDATE_SHAPES = {
    'Aula A': ((45, 45), (195, 45), (195, 195), (45, 195), (45, 45)),
    'Aula B': ((195, 45), (355, 45), (355, 195), (195, 195), (195, 45)),
    'Aula C': ((120, 195), (280, 195), (280, 355), (120, 355), (120, 195)),
}
CANDIDATE_PORTALS = (
    ('Aula A', 'Aula B', (195, 120)),
    ('Aula A', 'Aula C', (150, 195)),
    ('Aula B', 'Aula C', (240, 195)),
)


def polygon(points, srid=0):
    return Polygon(points, srid=srid)


def _png_chunk(chunk_type, data):
    checksum = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack('>I', len(data)) + chunk_type + data + struct.pack('>I', checksum)


def render_demo_plan(wall_xs, wall_ys, accent, width=400, height=400):
    """Produce un PNG válido con un esquema simple en el tamaño indicado."""
    background = (250, 250, 246)
    wall = (42, 48, 56)
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # PNG filter: fila sin filtro.
        for x in range(width):
            on_vertical_wall = any(abs(x - wall_x) <= 2 for wall_x in wall_xs)
            on_horizontal_wall = any(abs(y - wall_y) <= 2 for wall_y in wall_ys)
            color = accent if on_vertical_wall or on_horizontal_wall else background
            if x < 3 or y < 3 or x >= width - 3 or y >= height - 3:
                color = wall
            raw.extend(color)

    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return (
        b'\x89PNG\r\n\x1a\n'
        + _png_chunk(b'IHDR', header)
        + _png_chunk(b'IDAT', zlib.compress(bytes(raw)))
        + _png_chunk(b'IEND', b'')
    )


def candidate_proposal():
    spaces = []
    for external_id, (name, coordinates) in enumerate(CANDIDATE_SHAPES.items(), start=1):
        spaces.append({
            'external_id': f'candidate-space-{external_id}',
            'name': name,
            'space_type': 'ROOM',
            'geometry': {'type': 'Polygon', 'coordinates': [coordinates]},
            'confidence': 0.99,
        })

    external_ids = {name: f'candidate-space-{index}' for index, name in enumerate(CANDIDATE_SHAPES, start=1)}
    portals = []
    edges = []
    for index, (name_a, name_b, (x, y)) in enumerate(CANDIDATE_PORTALS, start=1):
        portals.append({
            'external_id': f'candidate-portal-{index}',
            'type': 'DOOR',
            'space_a': external_ids[name_a],
            'space_b': external_ids[name_b],
            'geometry': {'type': 'Point', 'coordinates': [x, y]},
        })
        if name_a == 'Aula A' and name_b == 'Aula B':
            line = [[190, 120], [200, 120]]
        elif name_a == 'Aula A':
            line = [[150, 190], [150, 200]]
        else:
            line = [[240, 190], [240, 200]]
        edges.append({
            'external_id': f'candidate-edge-{index}',
            'name': f'{name_a} - {name_b}',
            'source_space': external_ids[name_a],
            'target_space': external_ids[name_b],
            'geometry': {'type': 'LineString', 'coordinates': line},
            'is_accessible': True,
        })

    return {
        'schema_version': '1.0',
        'coordinate_space': {'type': 'pixel', 'origin': 'top_left', 'srid': 0},
        'floor_boundary': {
            'type': 'Polygon',
            'coordinates': [[[0, 0], [0, 400], [400, 400], [400, 0], [0, 0]]],
        },
        'spaces': spaces,
        'portals': portals,
        'navigation_edges': edges,
    }


class Command(BaseCommand):
    help = 'Carga una demo repetible con versiones activas e historiales de planta consultables por API.'

    @transaction.atomic
    def handle(self, *args, **options):
        counts = {
            'campuses': 0, 'buildings': 0, 'floors': 0,
            'spaces': 0, 'portals': 0, 'vconns': 0,
        }
        demo_image_v1 = render_demo_plan((50, 200, 350), (50, 200, 350), (47, 105, 166))
        demo_image_v2 = render_demo_plan((45, 195, 355), (45, 195, 355), (185, 90, 55))
        floor_content_type = ContentType.objects.get_for_model(Floor)
        campus_content_type = ContentType.objects.get_for_model(Campus)

        for campus_index in range(1, 4):
            campus_code = f'DEMO-C{campus_index}'
            campus, _ = Campus.objects.update_or_create(
                slug=campus_code.lower(),
                defaults={
                    'name': f'Campus Demostración {campus_index}',
                },
            )
            counts['campuses'] += 1
            campus_plan = self._get_or_create_plan(
                target=campus, content_type=campus_content_type,
                image_bytes=demo_image_v1, marker=f'{campus_code}-campus-version-1',
                status=SpatialPlanStatus.APPROVED, proposal=None,
            )
            campus_version, _ = CampusVersion.objects.get_or_create(
                campus=campus, version_number=1,
                defaults={
                    'geometry': polygon(((0, 0), (0, 400), (400, 400), (400, 0), (0, 0))),
                    'source_plan': campus_plan,
                },
            )
            if campus_version.source_plan_id is None:
                campus_version.source_plan = campus_plan
                campus_version.save(update_fields=['source_plan'])
            if campus.active_version_id is None:
                campus.active_version = campus_version
                campus.save(update_fields=['active_version'])

            for building_index in range(1, 3):
                building_code = f'{campus_code}-B{building_index}'
                x_offset = 30 + (building_index - 1) * 190
                building, _ = Building.objects.update_or_create(
                    code=building_code,
                    defaults={
                        'campus': campus,
                        'name': f'Edificio {building_index}',
                    },
                )
                BuildingFootprint.objects.get_or_create(
                    campus_version=campus_version, building=building,
                    defaults={'geometry': polygon((
                        (x_offset, 40), (x_offset, 360),
                        (x_offset + 160, 360), (x_offset + 160, 40), (x_offset, 40),
                    ))},
                )
                counts['buildings'] += 1
                rooms_by_floor = []

                for level in range(3):
                    floor, _ = Floor.objects.update_or_create(
                        building=building,
                        level=level,
                        defaults={'name': f'Planta {level}'},
                    )
                    version1_plan = self._get_or_create_plan(
                        target=floor,
                        content_type=floor_content_type,
                        image_bytes=demo_image_v1,
                        marker=f'{building_code}-L{level}-version-1',
                        status=SpatialPlanStatus.APPROVED,
                        proposal=None,
                    )
                    version1, _ = FloorVersion.objects.get_or_create(
                        floor=floor,
                        version_number=1,
                        defaults={
                            'geometry': polygon(((0, 0), (0, 400), (400, 400), (400, 0), (0, 0))),
                            'source_plan': version1_plan,
                        },
                    )
                    if version1.source_plan_id is None:
                        version1.source_plan = version1_plan
                        version1.save(update_fields=['source_plan'])
                    # No volver a apuntar la planta a la versión 1 si ya se aprobó una posterior.
                    if floor.active_version_id is None:
                        floor.active_version = version1
                        floor.save(update_fields=['active_version'])

                    rooms = {}
                    for room_name, coordinates in ROOM_SHAPES.items():
                        room, _ = Space.objects.get_or_create(
                            floor_version=version1,
                            name=room_name,
                            defaults={
                                'space_type': 'ROOM',
                                'geometry': polygon(coordinates),
                            },
                        )
                        rooms[room_name] = room
                        counts['spaces'] += 1
                    rooms_by_floor.append(rooms)

                    for room_a_name, room_b_name, xy in PORTAL_POINTS:
                        portal, _ = Portal.objects.get_or_create(
                            floor_version=version1,
                            space_a=rooms[room_a_name],
                            space_b=rooms[room_b_name],
                            defaults={
                                'type': Portal.PortalType.DOOR,
                                'geometry': Point(*xy, srid=0),
                                'validation_status': SpatialPlanStatus.APPROVED,
                            },
                        )
                        portal.full_clean()
                        counts['portals'] += 1

                    counts['floors'] += 1

                # Mantener VConn entre las versiones de base; al activar otra versión,
                # la pareja antigua queda fuera de las consultas de navegación activa.
                group_id = uuid5(NAMESPACE_URL, f'campusnav3d-demo-elevator-{building_code}')
                for lower_index in range(2):
                    lower_space = rooms_by_floor[lower_index]['Aula A']
                    upper_space = rooms_by_floor[lower_index + 1]['Aula A']
                    existing = VConn.objects.filter(
                        group_id=group_id,
                        space=lower_space,
                        vconn_next__space=upper_space,
                    ).select_related('vconn_next').first()
                    if existing:
                        counts['vconns'] += 2
                        continue

                    lower = VConn.objects.create(
                        group_id=group_id,
                        type=VConn.VConnType.LIFT,
                        space=lower_space,
                        floor_version=lower_space.floor_version,
                        geometry=Point(125, 125, srid=0),
                        validation_status=SpatialPlanStatus.APPROVED,
                    )
                    upper = VConn.objects.create(
                        group_id=group_id,
                        type=VConn.VConnType.LIFT,
                        space=upper_space,
                        floor_version=upper_space.floor_version,
                        geometry=Point(125, 125, srid=0),
                        vconn_next=lower,
                        validation_status=SpatialPlanStatus.APPROVED,
                    )
                    lower.vconn_next = upper
                    lower.save(update_fields=['vconn_next', 'updated_at'])
                    lower.full_clean()
                    upper.full_clean()
                    counts['vconns'] += 2

        approve_floor = Floor.objects.get(building__code='DEMO-C1-B1', level=0)
        reject_floor = Floor.objects.get(building__code='DEMO-C1-B1', level=1)
        proposal = candidate_proposal()
        approve_plan = self._get_or_create_review_plan(
            floor=approve_floor,
            content_type=floor_content_type,
            image_bytes=demo_image_v2,
            marker='demo-floor-version-approve',
            proposal=proposal,
        )
        reject_plan = self._get_or_create_review_plan(
            floor=reject_floor,
            content_type=floor_content_type,
            image_bytes=demo_image_v2,
            marker='demo-floor-version-reject',
            proposal=proposal,
        )
        demo_campus = Campus.objects.get(slug='demo-c1')
        campus_proposal = self._campus_candidate_proposal(demo_campus)
        campus_image_v2 = self._render_campus_candidate(campus_proposal)
        campus_review_plan = self._get_or_create_review_plan(
            floor=demo_campus,
            content_type=campus_content_type,
            image_bytes=campus_image_v2,
            marker='demo-campus-version-approve-fit',
            proposal=campus_proposal,
        )

        active_spaces = approve_floor.active_version.spaces
        sample_start = active_spaces.filter(name='Aula A').first()
        sample_target = active_spaces.filter(name='Aula B').first()
        route = None
        if sample_start and sample_target:
            route = NavigationFacade.get_route(
                sample_start.id,
                sample_target.id,
                preference='accessible',
                building_id=approve_floor.building_id,
                floor_id=approve_floor.id,
            )
            if route.get('error'):
                raise CommandError(f'La demo se creó sin una ruta entre espacios de planta: {route["error"]}')

        self.stdout.write(self.style.SUCCESS(
            'Demo disponible: {campuses} campus, {buildings} edificios, {floors} plantas, '
            '{spaces} espacios base, {portals} portales y {vconns} extremos VConn.'.format(**counts)
        ))
        self.stdout.write(
            f'Caso de aprobación: SpatialPlan {approve_plan.pk}, Floor {approve_floor.pk}, '
            f'versión activa {approve_floor.active_version.version_number} (ID {approve_floor.active_version_id}).'
        )
        self.stdout.write(
            f'Caso de rechazo: SpatialPlan {reject_plan.pk}, Floor {reject_floor.pk}, '
            f'versión activa {reject_floor.active_version.version_number} (ID {reject_floor.active_version_id}).'
        )
        self.stdout.write(
            'La repetición del comando conserva la versión activa y crea otra propuesta pendiente '
            'solo si la propuesta de demostración anterior ya fue aprobada/rechazada.'
        )
        self.stdout.write(
            f'Campus review: SpatialPlan {campus_review_plan.pk}, Campus {demo_campus.pk}, '
            f'active version {demo_campus.active_version.version_number} (ID {demo_campus.active_version_id}).'
        )
        if route:
            self.stdout.write(
                f'Ruta local de comprobación: {sample_start.name} → {sample_target.name}, '
                f'route_score={route["route_score"]} {route["route_score_unit"]}.'
            )
        else:
            self.stdout.write('Ruta local omitida: la versión activa fue editada y no contiene Aula A y Aula B.')

    @staticmethod
    def _get_or_create_plan(*, target, content_type, image_bytes, marker, status, proposal):
        image_hash = hashlib.sha256(image_bytes).hexdigest()
        plan = SpatialPlan.objects.filter(
            content_type=content_type,
            object_id=target.pk,
            file_hash=image_hash,
            ai_metadata__demo_key=marker,
            deleted_at__isnull=True,
        ).first()
        if plan:
            return plan
        return SpatialPlan.objects.create(
            content_type=content_type,
            object_id=target.pk,
            image=ContentFile(image_bytes, name=f'{marker}.png'),
            status=status,
            file_hash=image_hash,
            intermediate_proposal=proposal,
            ai_metadata={'provider_name': 'demo', 'demo_key': marker},
        )

    @staticmethod
    def _get_or_create_review_plan(*, floor, content_type, image_bytes, marker, proposal):
        common_filter = {
            'content_type': content_type,
            'object_id': floor.pk,
            'ai_metadata__demo_case': marker,
            'deleted_at__isnull': True,
        }
        pending = SpatialPlan.objects.filter(
            **common_filter,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
        ).order_by('-created_at').first()
        if pending:
            return pending

        run_number = SpatialPlan.objects.filter(**common_filter).count() + 1
        image_hash = hashlib.sha256(image_bytes).hexdigest()
        return SpatialPlan.objects.create(
            content_type=content_type,
            object_id=floor.pk,
            image=ContentFile(image_bytes, name=f'{marker}-run-{run_number}.png'),
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash=image_hash,
            intermediate_proposal=proposal,
            ai_metadata={'provider_name': 'demo', 'demo_case': marker, 'demo_run': run_number},
        )

    @staticmethod
    def _campus_candidate_proposal(campus):
        boundary_coordinates = list(campus.active_version.geometry[0])
        boundary = Polygon(boundary_coordinates, srid=0)
        footprints = []
        for footprint in campus.active_version.building_footprints.select_related('building'):
            coordinates = list(footprint.geometry[0])
            if footprint.building.code.endswith('-B1'):
                shifted_coordinates = [(x + 8, y + 8) for x, y in coordinates]
                shifted = Polygon(shifted_coordinates, srid=0)
                if boundary.covers(shifted):
                    coordinates = shifted_coordinates
            footprints.append({
                'building_id': footprint.building_id,
                'geometry': {'type': 'Polygon', 'coordinates': [coordinates]},
            })
        return {
            'schema_version': '1.0',
            'coordinate_space': {'type': 'pixel', 'origin': 'top_left', 'srid': 0},
            'campus_boundary': {'type': 'Polygon', 'coordinates': [boundary_coordinates]},
            'building_footprints': footprints,
        }

    @staticmethod
    def _render_campus_candidate(proposal):
        boundary_coordinates = proposal['campus_boundary']['coordinates'][0]
        width = max(1, math.ceil(max(point[0] for point in boundary_coordinates)))
        height = max(1, math.ceil(max(point[1] for point in boundary_coordinates)))
        wall_xs = set()
        wall_ys = set()
        for footprint in proposal['building_footprints']:
            coordinates = footprint['geometry']['coordinates'][0]
            wall_xs.update((min(point[0] for point in coordinates), max(point[0] for point in coordinates)))
            wall_ys.update((min(point[1] for point in coordinates), max(point[1] for point in coordinates)))
        return render_demo_plan(
            wall_xs, wall_ys, (185, 90, 55), width=width, height=height,
        )
