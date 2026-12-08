from uuid import NAMESPACE_URL, uuid5

from django.contrib.gis.geos import Point, Polygon
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from maps.models import Building, Campus, Floor, FloorVersion, Portal, Space, SpatialPlanStatus, VConn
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


def polygon(points, srid=0):
    return Polygon(points, srid=srid)


class Command(BaseCommand):
    help = 'Crea o actualiza un conjunto repetible de tres campus navegables para demostración.'

    @transaction.atomic
    def handle(self, *args, **options):
        counts = {'campuses': 0, 'buildings': 0, 'floors': 0, 'spaces': 0, 'portals': 0, 'vconns': 0}

        for campus_index in range(1, 4):
            campus_code = f'DEMO-C{campus_index}'
            campus, _ = Campus.objects.update_or_create(
                slug=campus_code.lower(),
                defaults={
                    'name': f'Campus Demostración {campus_index}',
                    'geometry': polygon(((0, 0), (0, 1000), (1000, 1000), (1000, 0), (0, 0))),
                },
            )
            counts['campuses'] += 1

            for building_index in range(1, 3):
                building_code = f'{campus_code}-B{building_index}'
                x_offset = 70 + (building_index - 1) * 450
                building, _ = Building.objects.update_or_create(
                    code=building_code,
                    defaults={
                        'campus': campus,
                        'name': f'Edificio {building_index}',
                        'geometry': polygon((
                            (x_offset, 80), (x_offset, 450),
                            (x_offset + 370, 450), (x_offset + 370, 80), (x_offset, 80),
                        )),
                    },
                )
                counts['buildings'] += 1
                floors = []
                rooms_by_floor = []

                for level in range(3):
                    floor, _ = Floor.objects.update_or_create(
                        building=building,
                        level=level,
                        defaults={
                            'name': f'Planta {level}',
                        },
                    )
                    version, _ = FloorVersion.objects.update_or_create(
                        floor=floor,
                        version_number=1,
                        defaults={'geometry': polygon(((0, 0), (0, 400), (400, 400), (400, 0), (0, 0)))},
                    )
                    if floor.active_version_id != version.id:
                        floor.active_version = version
                        floor.save(update_fields=['active_version'])
                    floors.append(floor)
                    counts['floors'] += 1

                    rooms = {}
                    for room_name, coordinates in ROOM_SHAPES.items():
                        room, _ = Space.objects.update_or_create(
                            floor_version=version,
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
                        room_a = rooms[room_a_name]
                        room_b = rooms[room_b_name]
                        portal, _ = Portal.objects.update_or_create(
                            floor_version=version,
                            space_a=room_a,
                            space_b=room_b,
                            defaults={
                                'type': Portal.PortalType.DOOR,
                                'geometry': Point(*xy, srid=0),
                                'validation_status': SpatialPlanStatus.APPROVED,
                            },
                        )
                        portal.full_clean()
                        counts['portals'] += 1

                # Dos tramos conectan las tres plantas; sus cuatro extremos forman parejas recíprocas.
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

        sample_building = Building.objects.get(code='DEMO-C1-B1')
        sample_start = Space.objects.get(floor_version__floor__building=sample_building, floor_version__floor__level=0, name='Aula C')
        sample_target = Space.objects.get(floor_version__floor__building=sample_building, floor_version__floor__level=2, name='Aula B')
        route = NavigationFacade.get_route(
            sample_start.id,
            sample_target.id,
            preference='accessible',
            building_id=sample_building.id,
        )
        if route.get('error'):
            raise CommandError(f'La demo se creó sin una ruta de extremo a extremo: {route["error"]}')

        self.stdout.write(self.style.SUCCESS(
            'Demo disponible: {campuses} campus, {buildings} edificios, {floors} plantas, '
            '{spaces} salas, {portals} Portals y {vconns} extremos VConn.'.format(**counts)
        ))
        self.stdout.write('Carga repetible: vuelve a ejecutar el comando para actualizar los mismos registros sin duplicarlos.')
        self.stdout.write(
            f'Ruta de comprobación accesible: {sample_start.name} → {sample_target.name}, '
            f'route_score={route["route_score"]} {route["route_score_unit"]}.'
        )
