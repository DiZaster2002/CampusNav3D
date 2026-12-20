from unittest.mock import patch, MagicMock
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.contrib.contenttypes.models import ContentType
from django.contrib.gis.geos import Polygon

from maps.models import Campus, Building, Floor, SpatialPlan, SpatialPlanStatus, Space
from maps.services import PlanService, ApprovalService, IngestionService
from .base import create_building_with_footprint, create_campus_with_version, create_floor_with_version


class ServiceLayerTestCase(TestCase):
    """Pruebas unitarias aisladas para la capa de servicios del dominio (services/)."""

    def setUp(self):
        self.campus = create_campus_with_version(
            name="Campus Service Test",
            slug="campus-service-test",
            geometry=Polygon(((0, 0), (0, 10), (10, 10), (10, 0), (0, 0)))
        )
        self.building = create_building_with_footprint(
            name="Edificio S",
            code="ED-S",
            campus=self.campus,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor = create_floor_with_version(
            name="Planta 1 Service",
            level=1,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor_ct = ContentType.objects.get_for_model(Floor)

        self.valid_proposal = {
            "schema_version": "1.0",
            "floor_boundary": {
                "type": "Polygon",
                "coordinates": [[[1, 1], [9, 1], [9, 9], [1, 9], [1, 1]]],
            },
            "spaces": [
                {
                    "external_id": "space-service-1",
                    "name": "Despacho S1",
                    "space_type": "ROOM",
                    "geometry": {"type": "Polygon", "coordinates": [[[1, 1], [3, 1], [3, 3], [1, 3], [1, 1]]]},
                }
            ],
            "portals": [],
            "navigation_edges": [],
        }

    # -------------------------------------------------------------------------
    # PlanService Tests
    # -------------------------------------------------------------------------

    @patch('maps.tasks.process_spatial_plan_task.delay')
    def test_plan_service_upload_and_enqueue(self, mock_task_delay):
        """Verifica la persistencia de un plano y el encolado de la tarea asíncrona."""
        mock_serializer = MagicMock()
        mock_serializer.validated_data = {
            'ai_provider': 'mock',
            'content_type': self.floor_ct,
            'target_id': self.floor.id
        }
        
        created_plan = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash="hash_service_test_1"
        )
        mock_serializer.save.return_value = created_plan

        result = PlanService.upload_and_enqueue_plan(mock_serializer)

        self.assertEqual(result, created_plan)
        mock_task_delay.assert_called_once_with(created_plan.id, provider_name='mock')

    def test_plan_service_reject_plan_invalid_status_raises_error(self):
        """Verifica que intentar rechazar un plano fuera de REQUIRES_REVIEW lance ValueError."""
        plan_uploaded = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash="hash_service_reject_invalid"
        )

        with self.assertRaises(ValueError):
            PlanService.reject_plan(plan_uploaded.id, reason="Razon cualquiera")

    def test_soft_delete_is_idempotent_and_preserves_first_audit_actor(self):
        plan = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash='hash_soft_delete_idempotent',
        )
        first_user = get_user_model().objects.create_user(username='delete-first')
        second_user = get_user_model().objects.create_user(username='delete-second')

        PlanService.soft_delete_plan(plan.pk, first_user)
        plan.refresh_from_db()
        first_deleted_at = plan.deleted_at
        PlanService.soft_delete_plan(plan.pk, second_user)
        plan.refresh_from_db()

        self.assertEqual(plan.deleted_at, first_deleted_at)
        self.assertEqual(plan.deleted_by_id, first_user.pk)
        self.assertEqual(plan.status, SpatialPlanStatus.UPLOADED)

    # -------------------------------------------------------------------------
    # ApprovalService Tests
    # -------------------------------------------------------------------------

    def test_approval_service_approve_plan_success(self):
        """Verifica la aprobación directa a través del servicio y creación de entidades Space."""
        plan_review = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash="hash_approval_service_1",
            intermediate_proposal=self.valid_proposal
        )
        previous_version_id = self.floor.active_version_id

        approved_plan, created_entities = ApprovalService.approve_plan(plan_review.id)

        self.assertEqual(approved_plan.status, SpatialPlanStatus.APPROVED)
        self.assertEqual(len(created_entities['space_ids']), 1)
        self.assertEqual(created_entities['portal_ids'], [])
        self.assertEqual(created_entities['navigation_edge_ids'], [])
        self.floor.refresh_from_db()
        self.assertNotEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.active_version.version_number, 2)
        self.assertEqual(self.floor.active_version.source_plan_id, plan_review.id)
        self.assertEqual(self.floor.versions.count(), 2)
        self.assertTrue(self.floor.versions.filter(pk=previous_version_id).exists())
        active_spaces = Space.objects.filter(floor_version=self.floor.active_version)
        self.assertEqual(active_spaces.count(), 1)
        self.assertEqual(active_spaces.first().name, "Despacho S1")

    def test_approval_service_approve_empty_proposal_raises_error(self):
        """Verifica que aprobar una propuesta vacía lance ValueError en la capa de servicio."""
        plan_empty = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash="hash_approval_empty",
            intermediate_proposal={"spaces": []}
        )

        with self.assertRaises(ValueError):
            ApprovalService.approve_plan(plan_empty.id)

    def test_approval_service_can_create_first_version_from_complete_proposal(self):
        floor_without_version = Floor.objects.create(
            building=self.building,
            name='Planta sin versión',
            level=2,
        )
        plan = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=floor_without_version.id,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash='hash_first_floor_version',
            intermediate_proposal=self.valid_proposal,
        )

        _, created_entities = ApprovalService.approve_plan(plan.id)

        floor_without_version.refresh_from_db()
        self.assertEqual(floor_without_version.active_version.version_number, 1)
        self.assertEqual(floor_without_version.active_version.source_plan_id, plan.id)
        self.assertEqual(created_entities['floor_version_id'], floor_without_version.active_version_id)

    # -------------------------------------------------------------------------
    # IngestionService Tests
    # -------------------------------------------------------------------------

    def test_ingestion_service_process_plan_success(self):
        """Verifica el procesamiento directo de ingesta en el servicio."""
        plan = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash="hash_ingestion_service_1"
        )

        processed_plan = IngestionService.process_plan(plan.id, provider_name='mock')

        self.assertEqual(processed_plan.status, SpatialPlanStatus.REQUIRES_REVIEW)
        self.assertIsNotNone(processed_plan.intermediate_proposal)
        self.assertIsNotNone(processed_plan.ai_metadata)

    def test_ingestion_service_non_existent_plan_returns_none(self):
        """Verifica que pasar un ID inexistente retorne None sin romper la aplicación."""
        result = IngestionService.process_plan(99999)
        self.assertIsNone(result)

    def test_ingestion_service_skips_plan_deleted_before_processing(self):
        plan = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash='hash_ingestion_deleted_before_start',
        )
        PlanService.soft_delete_plan(plan.pk)
        provider = MagicMock()

        with patch('maps.services.ingestion_service.PROVIDERS_MAP', {'test': lambda: provider}):
            result = IngestionService.process_plan(plan.pk, provider_name='test')

        self.assertTrue(result.is_deleted)
        self.assertEqual(result.status, SpatialPlanStatus.UPLOADED)
        provider.extract_layout.assert_not_called()

    def test_ingestion_discards_result_if_plan_is_deleted_during_extraction(self):
        plan = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash='hash_ingestion_deleted_during_extraction',
        )
        proposal = MagicMock()
        proposal.model_dump.return_value = {
            'floor_boundary': {
                'type': 'Polygon',
                'coordinates': [[[1, 1], [9, 1], [9, 9], [1, 9], [1, 1]]],
            },
            'spaces': [{
                'external_id': 'race-space',
                'name': 'Room',
                'space_type': 'ROOM',
                'coordinates': [
                    {'x': 2, 'y': 2}, {'x': 4, 'y': 2},
                    {'x': 4, 'y': 4}, {'x': 2, 'y': 4},
                ],
            }],
            'doors_and_connections': [],
            'navigation_edges': [],
        }
        provider = MagicMock()

        def delete_plan_during_extraction(spatial_plan):
            PlanService.soft_delete_plan(spatial_plan.pk)
            return proposal, {'provider_name': 'test'}

        provider.extract_layout.side_effect = delete_plan_during_extraction
        with patch('maps.services.ingestion_service.PROVIDERS_MAP', {'test': lambda: provider}):
            result = IngestionService.process_plan(plan.pk, provider_name='test')

        plan.refresh_from_db()
        self.assertTrue(result.is_deleted)
        self.assertEqual(plan.status, SpatialPlanStatus.EXTRACTING)
        self.assertIsNone(plan.intermediate_proposal)
        self.assertEqual(plan.ai_metadata, {})

    @patch('maps.providers.mock.MockProceduralAdapter.extract_layout')
    def test_ingestion_service_failure_transitions_to_failed(self, mock_extract):
        """Verifica que si la extracción falla, la máquina de estados pase a FAILED."""
        plan = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash="hash_ingestion_fail"
        )
        mock_extract.side_effect = Exception("Fallo forzado en adaptador IA")

        with self.assertRaises(Exception):
            IngestionService.process_plan(plan.id)

        plan.refresh_from_db()
        self.assertEqual(plan.status, SpatialPlanStatus.FAILED)
        self.assertIn("Fallo forzado en adaptador IA", str(plan.error_log))
