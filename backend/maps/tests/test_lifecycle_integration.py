import io
from PIL import Image
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.gis.geos import Polygon
from rest_framework import status

from maps.models import SpatialPlan, SpatialPlanStatus, Space, Floor, Building, Campus
from maps.tests.base import (
    AuthenticatedAPITestCase,
    create_building_with_footprint,
    create_campus_with_version,
    create_floor_with_version,
)


class SpatialPlanLifecycleIntegrationTestCase(AuthenticatedAPITestCase):
    """Pruebas de integración End-to-End para el ciclo de vida completo de un SpatialPlan."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

        poly = Polygon(((0, 0), (0, 100), (100, 100), (100, 0), (0, 0)))

        cls.campus = create_campus_with_version(
            name="Campus Central Lifecycle",
            slug="campus-lifecycle",
            geometry=poly
        )
        cls.building = create_building_with_footprint(
            campus=cls.campus,
            name="Edificio Lifecycle",
            code="ED-LIFE",
            geometry=poly
        )
        cls.floor = create_floor_with_version(
            building=cls.building,
            level=1,
            name="Planta Baja",
            geometry=poly
        )

    def setUp(self):
        super().setUp()

        file_obj = io.BytesIO()
        image = Image.new('RGB', (100, 100), color='white')
        image.save(file_obj, 'PNG')
        file_obj.seek(0)

        self.plan_file = SimpleUploadedFile(
            "blueprint_test.png",
            file_obj.read(),
            content_type="image/png"
        )

        self.sample_proposal = {
            "schema_version": "1.0",
            "floor_boundary": {
                "type": "Polygon",
                "coordinates": [[[0, 0], [100, 0], [100, 100], [0, 100], [0, 0]]],
            },
            "spaces": [
                {
                    "external_id": "space-integration-1",
                    "name": "Aula 101 Integration",
                    "space_type": "ROOM",
                    "geometry": {"type": "Polygon", "coordinates": [[[1, 1], [5, 1], [5, 5], [1, 5], [1, 1]]]},
                }
            ],
            "portals": [],
            "navigation_edges": [],
        }

    def test_full_spatial_plan_lifecycle_approval(self):
        """Flujo feliz completo: Subida -> Celery Eager -> Estado -> Aprobación -> Persistencia GIS."""
        previous_version_id = self.floor.active_version_id
        previous_version_count = self.floor.versions.count()
        # STEP 1: Subida de plano (POST /api/plans/upload/)
        upload_url = reverse('plan-upload')
        upload_payload = {
            'image': self.plan_file,
            'model_type': 'floor',
            'target_id': self.floor.id,
            'ai_provider': 'mock'
        }

        upload_response = self.client.post(upload_url, upload_payload, format='multipart')
        self.assertEqual(upload_response.status_code, status.HTTP_202_ACCEPTED)

        plan_id = upload_response.data['plan_id']

        # STEP 2: Verificación de Estado (procesado dinámicamente por Celery)
        status_url = reverse('plan-status', kwargs={'pk': plan_id})
        status_response = self.client.get(status_url)

        self.assertEqual(status_response.status_code, status.HTTP_200_OK)
        self.assertEqual(status_response.data['status'], SpatialPlanStatus.REQUIRES_REVIEW)
        self.assertIsNotNone(status_response.data.get('intermediate_proposal'))
        self.floor.refresh_from_db()
        self.assertEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.versions.count(), previous_version_count)
        pending_spaces_response = self.client.get(reverse('space-list'), {'floor_id': self.floor.id})
        self.assertEqual(pending_spaces_response.status_code, status.HTTP_200_OK)
        self.assertNotIn('Sala de Pruebas', {space['name'] for space in pending_spaces_response.data})

        # STEP 3: Aprobación del plano (POST /api/plans//approve/)
        approve_url = reverse('plan-approve', kwargs={'pk': plan_id})
        approve_response = self.client.post(
            approve_url,
            {'edited_draft_data': self.sample_proposal},
            format='json'
        )
        self.assertEqual(approve_response.status_code, status.HTTP_200_OK)

        # STEP 4: Verificación GIS en Base de Datos
        plan = SpatialPlan.objects.get(id=plan_id)
        self.assertEqual(plan.status, SpatialPlanStatus.APPROVED)
        self.floor.refresh_from_db()
        self.assertNotEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.active_version.source_plan_id, plan.id)
        self.assertEqual(approve_response.data['floor_version_id'], self.floor.active_version_id)
        self.assertTrue(self.floor.versions.filter(pk=previous_version_id).exists())
        self.assertTrue(Space.objects.filter(
            floor_version=self.floor.active_version,
            name="Aula 101 Integration",
        ).exists())

    def test_full_spatial_plan_lifecycle_rejection(self):
        """Flujo alternativo: Subida -> Celery Eager -> Estado -> Rechazo -> Sin cambios en GIS."""
        existing_space = Space.objects.create(
            floor_version=self.floor.active_version,
            name='Espacio anterior activo',
            space_type='ROOM',
            geometry=Polygon(((10, 10), (20, 10), (20, 20), (10, 20), (10, 10))),
        )
        previous_version_id = self.floor.active_version_id
        previous_version_count = self.floor.versions.count()
        # STEP 1: Subida de plano
        upload_url = reverse('plan-upload')
        upload_payload = {
            'image': self.plan_file,
            'model_type': 'floor',
            'target_id': self.floor.id,
            'ai_provider': 'mock'
        }

        upload_response = self.client.post(upload_url, upload_payload, format='multipart')
        self.assertEqual(upload_response.status_code, status.HTTP_202_ACCEPTED)

        plan_id = upload_response.data['plan_id']

        # STEP 2: Rechazo manual del plano (POST /api/plans//reject/)
        reject_url = reverse('plan-reject', kwargs={'pk': plan_id})
        rejection_reason = "Plano borroso, imposible determinar límites"
        reject_response = self.client.post(
            reject_url,
            {'reason': rejection_reason},
            format='json'
        )
        self.assertEqual(reject_response.status_code, status.HTTP_200_OK)

        # STEP 3: Verificación de Estado y de la Base de Datos GIS
        plan = SpatialPlan.objects.get(id=plan_id)
        self.assertEqual(plan.status, SpatialPlanStatus.REJECTED)
        self.assertIn(rejection_reason, str(plan.error_log))
        self.floor.refresh_from_db()
        self.assertEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.versions.count(), previous_version_count)
        visible_spaces = self.client.get(reverse('space-list'), {'floor_id': self.floor.id}).data
        self.assertEqual({space['id'] for space in visible_spaces}, {existing_space.id})
        
        # Se conserva el modelo anterior y no se insertan espacios de la propuesta rechazada.
        self.assertEqual(Space.objects.filter(floor_version__floor=self.floor).count(), 1)
