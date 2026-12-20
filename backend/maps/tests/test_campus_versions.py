from django.contrib.contenttypes.models import ContentType
from django.contrib.gis.geos import Polygon
from django.urls import reverse
from rest_framework import status

from maps.models import (
    BuildingFootprint, Campus, CampusVersion, Floor, SpatialPlan, SpatialPlanStatus, Space,
)
from .base import (
    AuthenticatedAPITestCase,
    create_building_with_footprint,
    create_campus_with_version,
    create_floor_with_version,
)


def polygon(points):
    return Polygon(points, srid=0)


class CampusVersionAPITests(AuthenticatedAPITestCase):
    def setUp(self):
        self.campus = create_campus_with_version(
            name='Campus versionado', slug='campus-versionado',
            geometry=polygon(((0, 0), (0, 100), (100, 100), (100, 0), (0, 0))),
        )
        self.building = create_building_with_footprint(
            campus=self.campus, name='Edificio A', code='CV-A',
            geometry=polygon(((10, 10), (10, 40), (40, 40), (40, 10), (10, 10))),
        )
        self.floor = create_floor_with_version(
            building=self.building, name='Planta baja', level=0,
            geometry=polygon(((0, 0), (0, 50), (50, 50), (50, 0), (0, 0))),
        )
        self.space = Space.objects.create(
            floor_version=self.floor.active_version, name='Sala estable',
            geometry=polygon(((5, 5), (5, 20), (20, 20), (20, 5), (5, 5))),
        )

    def make_campus_plan(self, proposal, suffix='one'):
        content_type = ContentType.objects.get_for_model(Campus)
        return SpatialPlan.objects.create(
            content_type=content_type,
            object_id=self.campus.pk,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash=f'campus-version-{suffix}',
            intermediate_proposal=proposal,
        )

    def proposal(self, building_id=None, geometry=None):
        return {
            'schema_version': '1.0',
            'coordinate_space': {'type': 'pixel', 'origin': 'top_left', 'srid': 0},
            'campus_boundary': {
                'type': 'Polygon',
                'coordinates': [[[0, 0], [0, 100], [100, 100], [100, 0], [0, 0]]],
            },
            'building_footprints': [{
                'building_id': building_id or self.building.pk,
                'geometry': geometry or {
                    'type': 'Polygon',
                    'coordinates': [[[20, 20], [20, 50], [50, 50], [50, 20], [20, 20]]],
                },
            }],
        }

    def test_approval_activates_complete_campus_version_and_keeps_floor_data(self):
        previous_version = self.campus.active_version
        floor_version_id = self.floor.active_version_id
        plan = self.make_campus_plan(self.proposal())

        response = self.client.post(reverse('plan-approve', kwargs={'pk': plan.pk}), {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.campus.refresh_from_db()
        self.floor.refresh_from_db()
        self.assertEqual(self.campus.active_version.version_number, 2)
        self.assertEqual(self.campus.active_version.source_plan_id, plan.pk)
        self.assertTrue(CampusVersion.objects.filter(pk=previous_version.pk).exists())
        self.assertEqual(self.floor.active_version_id, floor_version_id)
        self.assertTrue(Space.objects.filter(pk=self.space.pk, floor_version=self.floor.active_version).exists())
        self.assertTrue(BuildingFootprint.objects.filter(
            campus_version=self.campus.active_version, building=self.building,
        ).exists())

    def test_rejected_campus_proposal_does_not_change_active_version(self):
        plan = self.make_campus_plan(self.proposal(), suffix='reject')
        previous_version_id = self.campus.active_version_id

        response = self.client.post(
            reverse('plan-reject', kwargs={'pk': plan.pk}),
            {'reason': 'No coincide con el plano'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.campus.refresh_from_db()
        self.assertEqual(self.campus.active_version_id, previous_version_id)
        self.assertEqual(self.campus.versions.count(), 1)

    def test_building_api_reads_active_and_explicit_historical_footprints(self):
        old_version = self.campus.active_version
        plan = self.make_campus_plan(self.proposal(), suffix='history')
        response = self.client.post(reverse('plan-approve', kwargs={'pk': plan.pk}), {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        new_version = CampusVersion.objects.get(source_plan=plan)

        current = self.client.get(reverse('building-list'), {'campus_id': self.campus.pk})
        historical = self.client.get(reverse('building-list'), {
            'campus_id': self.campus.pk, 'campus_version_id': old_version.pk,
        })

        self.assertEqual(current.status_code, status.HTTP_200_OK)
        self.assertEqual(historical.status_code, status.HTTP_200_OK)
        self.assertEqual(current.data[0]['campus_version_id'], new_version.pk)
        self.assertEqual(historical.data[0]['campus_version_id'], old_version.pk)

    def test_foreign_building_in_proposal_is_rejected_without_activation(self):
        other_campus = create_campus_with_version(
            name='Otro campus', slug='otro-campus',
            geometry=polygon(((0, 0), (0, 100), (100, 100), (100, 0), (0, 0))),
        )
        other_building = create_building_with_footprint(
            campus=other_campus, name='Edificio ajeno', code='CV-X',
            geometry=polygon(((10, 10), (10, 30), (30, 30), (30, 10), (10, 10))),
        )
        plan = self.make_campus_plan(self.proposal(building_id=other_building.pk), suffix='foreign')
        previous_version_id = self.campus.active_version_id

        response = self.client.post(reverse('plan-approve', kwargs={'pk': plan.pk}), {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.campus.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(self.campus.active_version_id, previous_version_id)
        self.assertEqual(self.campus.versions.count(), 1)
        self.assertEqual(plan.status, SpatialPlanStatus.REQUIRES_REVIEW)

    def test_campus_version_history_is_readable(self):
        response = self.client.get(reverse('campus-version-list', kwargs={'campus_pk': self.campus.pk}))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['building_footprints'][0]['building_id'], self.building.pk)
