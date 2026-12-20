from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase


def create_floor_with_version(*, building, name, level, geometry, version_number=1):
    """Create a Floor fixture with its active geometry stored in FloorVersion."""
    from maps.models import Floor, FloorVersion

    floor = Floor.objects.create(building=building, name=name, level=level)
    version = FloorVersion.objects.create(
        floor=floor,
        version_number=version_number,
        geometry=geometry,
    )
    floor.active_version = version
    floor.save(update_fields=['active_version'])
    return floor


def create_campus_with_version(*, name, slug, geometry, version_number=1):
    """Create a Campus with a versioned active boundary."""
    from maps.models import Campus, CampusVersion

    campus = Campus.objects.create(name=name, slug=slug)
    version = CampusVersion.objects.create(
        campus=campus, version_number=version_number, geometry=geometry,
    )
    campus.active_version = version
    campus.save(update_fields=['active_version'])
    return campus


def create_building_with_footprint(*, campus, name, code, geometry, campus_version=None):
    """Create a stable Building and its footprint in one campus version."""
    from maps.models import Building, BuildingFootprint

    building = Building.objects.create(campus=campus, name=name, code=code)
    version = campus_version or campus.active_version
    if version is not None:
        BuildingFootprint.objects.create(
            campus_version=version, building=building, geometry=geometry,
        )
    return building


class AuthenticatedAPITestCase(APITestCase):
    """Base test case that authenticates requests for API integration tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = get_user_model().objects.create_user(
            username='api-test-user',
            password='test-pass-123',
        )

    def _pre_setup(self):
        # Django reconstruye self.client justo aquí, en cada test, SIEMPRE —
        # a diferencia de setUp(), esto no depende de que las subclases
        # llamen a super().setUp(). Autenticar en este hook hace que sea
        # imposible saltarse la autenticación por un setUp() mal escrito.
        super()._pre_setup()
        self.client.force_authenticate(user=self.user)
