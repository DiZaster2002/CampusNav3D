import io
import os
from PIL import Image
from unittest.mock import patch

from django.test import TestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.contenttypes.models import ContentType
from django.contrib.gis.geos import Polygon
from django.urls import reverse

from rest_framework import status

from maps.models import Campus, Building, Floor, NavigationEdge, Portal, SpatialPlan, SpatialPlanStatus, Space
from .base import (
    AuthenticatedAPITestCase,
    create_building_with_footprint,
    create_campus_with_version,
    create_floor_with_version,
)
from maps.tasks import process_spatial_plan_task
from maps.services import ApprovalService


class SpatialPlanUploadTests(AuthenticatedAPITestCase):
    """Pruebas de integración para el endpoint de carga de planos (POST /api/plans/upload/)."""

    def setUp(self):
        """Creación de la estructura de datos previa para cada test."""
        self.campus = create_campus_with_version(
            name="Campus Central",
            slug="campus-central",
            geometry=Polygon(((0, 0), (0, 10), (10, 10), (10, 0), (0, 0)))
        )
        self.building = create_building_with_footprint(
            name="Edificio A",
            code="ED-A",
            campus=self.campus,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor = create_floor_with_version(
            name="Planta Baja",
            level=0,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1))),
        )
        self.upload_url = reverse('plan-upload')

    def _generate_dummy_image(self, name="test_plan.png", color="red"):
        """Función auxiliar para generar una imagen válida en memoria."""
        file_obj = io.BytesIO()
        img = Image.new('RGB', (100, 100), color=color)
        img.save(file_obj, 'PNG')
        file_obj.seek(0)
        return SimpleUploadedFile(name, file_obj.read(), content_type='image/png')

    def test_upload_spatial_plan_success(self):
        """1.1 Verifica la subida exitosa de un plano y el disparo asíncrono sincrónico (Eager)."""
        image = self._generate_dummy_image("floor_plan.png", color="blue")
        data = {
            'image': image,
            'model_type': 'floor',
            'target_id': self.floor.id,
            'ai_provider': 'mock'
        }

        response = self.client.post(self.upload_url, data, format='multipart')

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertIn('plan_id', response.data)

        plan_id = response.data['plan_id']
        plan = SpatialPlan.objects.get(id=plan_id)

        # Verificación de asociación polimórfica (GenericForeignKey)
        floor_content_type = ContentType.objects.get_for_model(Floor)
        self.assertEqual(plan.content_type, floor_content_type)
        self.assertEqual(plan.object_id, self.floor.id)
        self.assertIsNotNone(plan.file_hash)

        # Dado que CELERY_TASK_ALWAYS_EAGER=True, la tarea se ejecuta de inmediato:
        # Pasa de UPLOADED -> PREPROCESSING -> EXTRACTING -> REQUIRES_REVIEW
        self.assertEqual(plan.status, SpatialPlanStatus.REQUIRES_REVIEW)
        self.assertIsNotNone(plan.intermediate_proposal)

    def test_upload_invalid_target_or_model(self):
        """1.2 Verifica error HTTP 400 al enviar modelo no reconocido o target_id inexistente."""
        # Caso A: Modelo objetivo no válido
        image1 = self._generate_dummy_image("test.png")

        data_bad_model = {
            'image': image1,
            'model_type': 'modelo_inexistente',
            'target_id': self.floor.id
        }
        res_bad_model = self.client.post(self.upload_url, data_bad_model, format='multipart')
        self.assertEqual(res_bad_model.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('model_type', res_bad_model.data)

        # Caso B: ID objetivo que no existe en la base de datos
        image2 = self._generate_dummy_image("test.png")

        data_bad_target = {
            'image': image2,
            'model_type': 'floor',
            'target_id': 99999
        }
        res_bad_target = self.client.post(self.upload_url, data_bad_target, format='multipart')
        self.assertEqual(res_bad_target.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('target_id', res_bad_target.data)

    def test_upload_multiple_plans_for_same_entity(self):
        """Una entidad puede tener varios intentos de procesamiento conservados."""
        image1 = self._generate_dummy_image("plan1.png", color="green")
        data1 = {
            'image': image1,
            'model_type': 'floor',
            'target_id': self.floor.id
        }
        res1 = self.client.post(self.upload_url, data1, format='multipart')
        self.assertEqual(res1.status_code, status.HTTP_202_ACCEPTED)

        # Se vuelve a procesar la misma planta con una imagen diferente.
        image2 = self._generate_dummy_image("plan2.png", color="yellow")
        data2 = {
            'image': image2,
            'model_type': 'floor',
            'target_id': self.floor.id
        }
        res2 = self.client.post(self.upload_url, data2, format='multipart')
        self.assertEqual(res2.status_code, status.HTTP_202_ACCEPTED)
        first_plan = SpatialPlan.objects.get(pk=res1.data['plan_id'])
        second_plan = SpatialPlan.objects.get(pk=res2.data['plan_id'])
        self.assertNotEqual(first_plan.pk, second_plan.pk)
        self.assertEqual(first_plan.content_type, second_plan.content_type)
        self.assertEqual(first_plan.object_id, second_plan.object_id)

    def test_upload_duplicate_file_hash_is_allowed_and_auditable(self):
        """La misma imagen puede procesarse más de una vez y conserva el mismo hash."""
        # Creamos una segunda planta para aislar la prueba de duplicación de entidad
        floor2 = create_floor_with_version(
            name="Planta Alta",
            level=1,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )

        file_obj = io.BytesIO()
        img = Image.new('RGB', (100, 100), color='cyan')
        img.save(file_obj, 'PNG')
        image_bytes = file_obj.getvalue()

        file1 = SimpleUploadedFile("imagen1.png", image_bytes, content_type="image/png")
        data1 = {
            'image': file1,
            'model_type': 'floor',
            'target_id': self.floor.id
        }
        res1 = self.client.post(self.upload_url, data1, format='multipart')
        self.assertEqual(res1.status_code, status.HTTP_202_ACCEPTED)

        # Se procesan exactamente los mismos bytes en otra ejecución.
        file2 = SimpleUploadedFile("imagen1_renombrada.png", image_bytes, content_type="image/png")
        data2 = {
            'image': file2,
            'model_type': 'floor',
            'target_id': floor2.id
        }
        res2 = self.client.post(self.upload_url, data2, format='multipart')
        self.assertEqual(res2.status_code, status.HTTP_202_ACCEPTED)
        first_plan = SpatialPlan.objects.get(pk=res1.data['plan_id'])
        second_plan = SpatialPlan.objects.get(pk=res2.data['plan_id'])
        self.assertNotEqual(first_plan.pk, second_plan.pk)
        self.assertEqual(first_plan.file_hash, second_plan.file_hash)
        self.assertEqual(SpatialPlan.objects.filter(file_hash=first_plan.file_hash).count(), 2)

#    def test_reject_script_disguised_as_image(self):
#        """
#        [SEGURIDAD] 
#        Rechaza archivos con extensiones o contenidos ejecutables (e.g. .py, .sh).
#        """
#        malicious_file = SimpleUploadedFile(
#           name="script.py", 
#           content=b"import os; os.system('echo hacked')", 
#           content_type="text/x-python"
#       )
#       data = {'image': malicious_file, 'model_type': 'floor', 'target_id': self.floor.id}
#       
#       response = self.client.post(self.upload_url, data, format='multipart')
#       self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
#       self.assertIn('image', response.data) 

class SpatialPlanFileValidationTests(AuthenticatedAPITestCase):
    """Pruebas avanzadas de seguridad e ingesta de archivos."""

    def setUp(self):
        self.campus = create_campus_with_version(
            name="Campus Validación",
            slug="campus-validacion",
            geometry=Polygon(((0, 0), (0, 10), (10, 10), (10, 0), (0, 0)))
        )
        self.floor = create_floor_with_version(
            name="Planta Pruebas",
            level=0,
            building=create_building_with_footprint(
                name="Edificio V",
                code="ED-V",
                campus=self.campus,
                geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
            ),
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.upload_url = reverse('plan-upload')

    def test_upload_file_exceeds_max_size_rejected(self):
        """Verifica que un archivo que supere el tamaño máximo sea rechazado con HTTP 400."""
        # Generamos una imagen PNG real con ruido aleatorio (~18MB) para que PIL la acepte como válida
        file_obj = io.BytesIO()
        img = Image.frombytes('RGB', (2500, 2500), os.urandom(2500 * 2500 * 3))
        img.save(file_obj, 'PNG')
        
        large_file = SimpleUploadedFile("plano_gigante.png", file_obj.getvalue(), content_type="image/png")

        data = {
            'image': large_file,
            'model_type': 'floor',
            'target_id': self.floor.id,
        }

        response = self.client.post(self.upload_url, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("image", response.data)
        self.assertIn("supera el tamaño máximo", str(response.data["image"][0]))

    def test_upload_disallowed_extension_rejected(self):
        """Verifica el rechazo de extensiones no autorizadas (.exe, .py, .sh)."""
        disallowed_files = ["script.py", "malware.exe", "shell.sh"]

        for filename in disallowed_files:
            file_obj = SimpleUploadedFile(filename, b"print('hack')", content_type="text/plain")
            data = {
                'image': file_obj,
                'model_type': 'floor',
                'target_id': self.floor.id,
            }

            response = self.client.post(self.upload_url, data, format='multipart')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn("image", response.data)

    def test_reject_script_disguised_as_image(self):
        """[SEGURIDAD] Rechaza archivos con firmas de código ejecutable (e.g. PHP o Script camuflado)."""
        # Generamos una imagen PNG válida y anexamos el script al final de los bytes
        file_obj = io.BytesIO()
        img = Image.new('RGB', (50, 50), color='red')
        img.save(file_obj, 'PNG')
        
        malicious_content = file_obj.getvalue() + b"<?php echo system($_GET['cmd']); ?>"
        fake_image = SimpleUploadedFile("plano_falso.png", malicious_content, content_type="image/png")

        data = {
            'image': fake_image,
            'model_type': 'floor',
            'target_id': self.floor.id,
        }

        response = self.client.post(self.upload_url, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("firmas o código ejecutable", str(response.data["image"][0]))

    def test_file_pointer_restored_after_validation(self):
        """Verifica que el puntero de lectura se restaure correctamente tras validar e inspeccionar el archivo."""
        # Generamos un buffer de imagen PNG válido con Pillow
        file_obj = io.BytesIO()
        img = Image.new('RGB', (100, 100), color='green')
        img.save(file_obj, 'PNG')
        valid_content = file_obj.getvalue()

        uploaded_file = SimpleUploadedFile("plano_test.png", valid_content, content_type="image/png")

        data = {
            'image': uploaded_file,
            'model_type': 'floor',
            'target_id': self.floor.id,
        }

        response = self.client.post(self.upload_url, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)

        plan = SpatialPlan.objects.get(id=response.data['plan_id'])
        self.assertEqual(plan.image.size, len(valid_content))

class SpatialPlanTaskTests(TestCase):
    """Pruebas de integración para la tarea asíncrona de Celery (process_spatial_plan_task)."""

    def setUp(self):
        """Creación del objeto SpatialPlan base en estado UPLOADED."""
        self.campus = create_campus_with_version(
            name="Campus Norte",
            slug="campus-norte",
            geometry=Polygon(((0, 0), (0, 10), (10, 10), (10, 0), (0, 0)))
        )
        self.building = create_building_with_footprint(
            name="Edificio B",
            code="ED-B",
            campus=self.campus,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor = create_floor_with_version(
            name="Planta 1",
            level=1,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        
        floor_content_type = ContentType.objects.get_for_model(Floor)
        self.plan = SpatialPlan.objects.create(
            content_type=floor_content_type,
            object_id=self.floor.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash="dummy_hash_for_task_testing_123"
        )

    def test_process_spatial_plan_task_success(self):
        """2.1 Verifica el ciclo completo de procesamiento con MockProceduralAdapter."""
        # Ejecutamos la tarea pasándole el ID del plano
        process_spatial_plan_task(self.plan.id, provider_name='mock')

        # Recargamos la instancia desde PostgreSQL
        self.plan.refresh_from_db()

        # Verificamos que avanzó hasta REQUIRES_REVIEW
        self.assertEqual(self.plan.status, SpatialPlanStatus.REQUIRES_REVIEW)

        # Verificamos que intermediate_proposal contiene la estructura de espacios
        self.assertIsNotNone(self.plan.intermediate_proposal)
        self.assertIn('spaces', self.plan.intermediate_proposal)
        self.assertGreater(len(self.plan.intermediate_proposal['spaces']), 0)
        self.assertIn('floor_boundary', self.plan.intermediate_proposal)
        self.assertGreater(len(self.plan.intermediate_proposal['portals']), 0)
        self.assertEqual(self.plan.intermediate_proposal['spaces'][0]['name'], 'Sala de Pruebas')
        self.assertEqual(self.plan.intermediate_proposal['floor_boundary']['type'], 'Polygon')

        # Verificamos que se asignaron metadatos de IA
        self.assertIsNotNone(self.plan.ai_metadata)

    def test_process_spatial_plan_task_not_found(self):
        """2.2 Verifica el comportamiento si el plan_id no existe en la base de datos."""
        invalid_id = 99999
        
        # Debe capturar DoesNotExist internamente y retornar sin lanzar una excepción sin controlar
        try:
            process_spatial_plan_task(invalid_id, provider_name='mock')
        except Exception as e:
            self.fail(f"La tarea lanzó una excepción inesperada para un ID inexistente: {e}")

    @patch('maps.providers.mock.MockProceduralAdapter.extract_layout')
    def test_process_spatial_plan_task_failure_transitions_to_failed(self, mock_extract):
        """2.3 Verifica que ante un fallo en el adaptador, el plano pase a estado FAILED."""
        # Simulamos un error en la extracción del adaptador
        mock_extract.side_effect = Exception("Error simulado de extracción por IA")

        # Invocamos la tarea sin reintentos automáticos en el test para evaluar la transición
        with patch.object(process_spatial_plan_task, 'retry', side_effect=Exception("Task Retry Triggered")):
            with self.assertRaises(Exception):
                process_spatial_plan_task(self.plan.id, provider_name='mock')

        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, SpatialPlanStatus.FAILED)
        self.assertIn("Error simulado de extracción por IA", str(self.plan.error_log))

class SpatialPlanQueryTests(AuthenticatedAPITestCase):
    """Pruebas de integración para endpoints de consulta (GET /api/plans/ y GET /api/plans/<id>/status/)."""

    def setUp(self):
        """Configuración del entorno de prueba con entidades base y planos en diferentes estados."""
        self.campus = create_campus_with_version(
            name="Campus Sur",
            slug="campus-sur",
            geometry=Polygon(((0, 0), (0, 10), (10, 10), (10, 0), (0, 0)))
        )
        self.building = create_building_with_footprint(
            name="Edificio C",
            code="ED-C",
            campus=self.campus,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor1 = create_floor_with_version(
            name="Planta 1",
            level=1,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor2 = create_floor_with_version(
            name="Planta 2",
            level=2,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )

        self.floor_ct = ContentType.objects.get_for_model(Floor)

        # Plano 1: En estado REQUIRES_REVIEW con propuesta de IA
        self.plan_requires_review = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor1.id,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash="hash_query_test_1",
            intermediate_proposal={
                "spaces": [
                    {
                        "name": "Aula 101",
                        "type": "CLASSROOM",
                        "coordinates": [[0.0, 0.0], [0.0, 5.0], [5.0, 5.0], [5.0, 0.0], [0.0, 0.0]]
                    }
                ]
            },
            ai_metadata={"provider": "mock", "confidence": 0.95}
        )

        # Plano 2: En estado APPROVED
        self.plan_approved = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor2.id,
            status=SpatialPlanStatus.APPROVED,
            file_hash="hash_query_test_2"
        )

    def test_get_plan_status_success(self):
        """3.1 Verifica la obtención exitosa del estado y propuesta JSON de un plano."""
        url = reverse('plan-status', kwargs={'pk': self.plan_requires_review.id})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], SpatialPlanStatus.REQUIRES_REVIEW)
        self.assertIn('intermediate_proposal', response.data)
        self.assertEqual(
            response.data['intermediate_proposal']['spaces'][0]['name'],
            "Aula 101"
        )
        self.assertIn('ai_metadata', response.data)

    def test_get_plan_status_not_found(self):
        """3.2 Verifica devuelvan HTTP 404 al consultar un ID de plano inexistente."""
        invalid_url = reverse('plan-status', kwargs={'pk': 99999})
        response = self.client.get(invalid_url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_spatial_plans(self):
        """3.3 Verifica que el endpoint de listado GET /api/plans/ retorne todos los planos registrados."""
        list_url = reverse('spatialplan-list')
        response = self.client.get(list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Debe incluir los 2 planos creados en el setUp
        self.assertEqual(len(response.data), 2)

        # Verificamos que contenga las claves principales esperadas
        first_item = response.data[0]
        self.assertIn('id', first_item)
        self.assertIn('status', first_item)
        self.assertIn('file_hash', first_item)
        self.assertIn('created_at', first_item)

    def test_soft_deleted_plan_is_hidden_from_list_but_available_for_audit(self):
        detail_url = reverse('spatialplan-detail', kwargs={'pk': self.plan_requires_review.id})
        delete_response = self.client.delete(detail_url)
        self.assertEqual(delete_response.status_code, status.HTTP_204_NO_CONTENT)

        self.plan_requires_review.refresh_from_db()
        self.assertIsNotNone(self.plan_requires_review.deleted_at)
        self.assertEqual(self.plan_requires_review.deleted_by_id, self.user.id)

        list_response = self.client.get(reverse('spatialplan-list'))
        listed_ids = {row['id'] for row in list_response.data}
        self.assertNotIn(self.plan_requires_review.id, listed_ids)

        detail_response = self.client.get(detail_url)
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(detail_response.data['deleted_at'])

        status_response = self.client.get(reverse('plan-status', kwargs={'pk': self.plan_requires_review.id}))
        self.assertEqual(status_response.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(status_response.data['deleted_at'])

    def test_get_spatial_plan_by_id(self):
        url = reverse('spatialplan-detail', kwargs={'pk': self.plan_requires_review.id})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.plan_requires_review.id)
        self.assertEqual(response.data['status'], SpatialPlanStatus.REQUIRES_REVIEW)
        self.assertEqual(response.data['file_hash'], 'hash_query_test_1')

    def test_get_spatial_plan_by_id_not_found(self):
        url = reverse('spatialplan-detail', kwargs={'pk': 99999})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

class SpatialPlanApproveTests(AuthenticatedAPITestCase):
    """Pruebas de integración para la aprobación de planos y persistencia GIS (POST /api/plans/<id>/approve/)."""

    def setUp(self):
        """Creación de la estructura base y un plano listo para revisión."""
        self.campus = create_campus_with_version(
            name="Campus Este",
            slug="campus-este",
            geometry=Polygon(((0, 0), (0, 10), (10, 10), (10, 0), (0, 0)))
        )
        self.building = create_building_with_footprint(
            name="Edificio D",
            code="ED-D",
            campus=self.campus,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor = create_floor_with_version(
            name="Planta 1",
            level=1,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor_ct = ContentType.objects.get_for_model(Floor)

        # Propuesta válida generada previamente
        self.valid_proposal = {
            "schema_version": "1.0",
            "coordinate_space": {"type": "pixel", "origin": "top_left", "srid": 0},
            "floor_boundary": {
                "type": "Polygon",
                "coordinates": [[[1, 1], [9, 1], [9, 9], [1, 9], [1, 1]]],
            },
            "spaces": [
                {
                    "external_id": "space-1",
                    "name": "Aula 201",
                    "space_type": "ROOM",
                    "geometry": {"type": "Polygon", "coordinates": [[[1, 1], [4, 1], [4, 4], [1, 4], [1, 1]]]},
                },
                {
                    "external_id": "space-2",
                    "name": "Pasillo Central",
                    "space_type": "CORRIDOR",
                    "geometry": {"type": "Polygon", "coordinates": [[[4, 1], [6, 1], [6, 4], [4, 4], [4, 1]]]},
                }
            ],
            "portals": [
                {
                    "external_id": "door-aula-pasillo",
                    "name": "Puerta Aula-Pasillo",
                    "type": "DOOR",
                    "geometry": {"type": "Point", "coordinates": [4.0, 2.5]},
                    "space_a": "space-1",
                    "space_b": "space-2",
                }
            ],
            "navigation_edges": [
                {
                    "external_id": "edge-aula-pasillo",
                    "name": "Aula-Pasillo",
                    "source_space": "space-1",
                    "target_space": "space-2",
                    "geometry": {"type": "LineString", "coordinates": [[3.5, 2.5], [4.0, 2.5], [4.5, 2.5]]},
                    "is_accessible": True,
                }
            ]
        }
        self.plan_review = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor.id,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash="hash_approve_test_123",
            intermediate_proposal=self.valid_proposal
        )

    def test_approve_plan_using_ai_proposal(self):
        """4.1 Verifica la aprobación usando la propuesta de IA por defecto y creación de objetos Space en PostGIS."""
        previous_version_id = self.floor.active_version_id
        url = reverse('plan-approve', kwargs={'pk': self.plan_review.id})
        response = self.client.post(url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        self.plan_review.refresh_from_db()
        self.assertEqual(self.plan_review.status, SpatialPlanStatus.APPROVED)
        self.floor.refresh_from_db()
        self.assertNotEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.active_version.version_number, 2)
        self.assertEqual(self.floor.active_version.source_plan_id, self.plan_review.id)
        self.assertTrue(self.floor.versions.filter(pk=previous_version_id).exists())
        self.assertEqual(self.plan_review.reviewed_by_id, self.user.id)
        self.assertIsNotNone(self.plan_review.reviewed_at)
        self.assertEqual(response.data['floor_version_id'], self.floor.active_version_id)

        # Verificar que se crearon los 2 recintos asociados a la planta en PostGIS
        spaces = Space.objects.filter(floor_version=self.floor.active_version)
        self.assertEqual(spaces.count(), 2)

        space_names = list(spaces.values_list('name', flat=True))
        self.assertIn("Aula 201", space_names)
        self.assertIn("Pasillo Central", space_names)
        self.assertEqual(Portal.objects.filter(floor_version=self.floor.active_version).count(), 1)
        self.assertEqual(NavigationEdge.objects.filter(floor_version=self.floor.active_version).count(), 1)

    def test_approve_plan_with_edited_draft_data(self):
        """4.2 Verifica que los datos editados por el usuario prevalecen sobre la propuesta original."""
        previous_version_id = self.floor.active_version_id
        url = reverse('plan-approve', kwargs={'pk': self.plan_review.id})
        
        edited_payload = {
            "review_notes": "Geometría revisada por el operador.",
            "edited_draft_data": {
                "schema_version": "1.0",
                "floor_boundary": {
                    "type": "Polygon",
                    "coordinates": [[[2, 2], [8, 2], [8, 8], [2, 8], [2, 2]]],
                },
                "spaces": [
                    {
                        "external_id": "space-edited",
                        "name": "Laboratorio de Robótica (Editado)",
                        "space_type": "ROOM",
                        "geometry": {"type": "Polygon", "coordinates": [[[3, 3], [5, 3], [5, 5], [3, 5], [3, 3]]]},
                    }
                ],
                "portals": [],
                "navigation_edges": [],
            }
        }

        response = self.client.post(url, edited_payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.plan_review.refresh_from_db()
        self.assertEqual(self.plan_review.status, SpatialPlanStatus.APPROVED)
        self.floor.refresh_from_db()
        self.assertNotEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.active_version.version_number, 2)
        self.assertEqual(self.floor.active_version.source_plan_id, self.plan_review.id)
        self.assertTrue(self.floor.active_version.geometry.equals(Polygon(((2, 2), (8, 2), (8, 8), (2, 8), (2, 2)))))
        self.assertTrue(self.floor.versions.filter(pk=previous_version_id).exists())
        self.assertEqual(self.plan_review.reviewed_by_id, self.user.id)
        self.assertEqual(self.plan_review.review_notes, "Geometría revisada por el operador.")
        self.assertIsNotNone(self.plan_review.reviewed_at)

        # Solo debe existir 1 recinto con el nombre editado
        spaces = Space.objects.filter(floor_version=self.floor.active_version)
        self.assertEqual(spaces.count(), 1)
        self.assertEqual(spaces.first().name, "Laboratorio de Robótica (Editado)")
        self.assertEqual(Portal.objects.filter(floor_version=self.floor.active_version).count(), 0)
        self.assertEqual(NavigationEdge.objects.filter(floor_version=self.floor.active_version).count(), 0)

    def test_approve_plan_invalid_status(self):
        """4.3 Verifica error HTTP 400 al intentar aprobar planos en estado UPLOADED o APPROVED."""
        # Creamos una planta auxiliar para no violar el UNIQUE constraint
        floor_uploaded = create_floor_with_version(
            name="Planta Auxiliar Uploaded",
            level=2,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )

        plan_uploaded = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=floor_uploaded.id,
            status=SpatialPlanStatus.UPLOADED,
            file_hash="hash_uploaded_test"
        )

        url = reverse('plan-approve', kwargs={'pk': plan_uploaded.id})
        response = self.client.post(url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("detail", response.data)

    def test_approve_plan_empty_spaces_rejection(self):
        """4.4 Verifica que se rechace la aprobación de propuestas que contengan cero recintos."""
        # Creamos una planta auxiliar para no violar el UNIQUE constraint
        floor_empty = create_floor_with_version(
            name="Planta Auxiliar Vacía",
            level=3,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )

        plan_empty = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=floor_empty.id,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash="hash_empty_spaces",
            intermediate_proposal={"spaces": []}
        )

        url = reverse('plan-approve', kwargs={'pk': plan_empty.id})
        response = self.client.post(url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_approve_plan_rejects_space_outside_new_boundary_without_activation(self):
        previous_version_id = self.floor.active_version_id
        previous_version_count = self.floor.versions.count()
        edited_proposal = {
            "schema_version": "1.0",
            "floor_boundary": {
                "type": "Polygon",
                "coordinates": [[[2, 2], [8, 2], [8, 8], [2, 8], [2, 2]]],
            },
            "spaces": [{
                "external_id": "outside-space",
                "name": "Espacio fuera",
                "space_type": "ROOM",
                "geometry": {"type": "Polygon", "coordinates": [[[1, 1], [4, 1], [4, 4], [1, 4], [1, 1]]]},
            }],
        }

        response = self.client.post(
            reverse('plan-approve', kwargs={'pk': self.plan_review.id}),
            {'edited_draft_data': edited_proposal},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.plan_review.refresh_from_db()
        self.floor.refresh_from_db()
        self.assertEqual(self.plan_review.status, SpatialPlanStatus.REQUIRES_REVIEW)
        self.assertEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.versions.count(), previous_version_count)

    @patch('maps.models.Space.objects.create')
    def test_approve_plan_keeps_failed_space_insert_inactive(self, mock_space_create):
        """Si falla la creación de un espacio, conserva la versión candidata sin activarla."""
        # Forzamos que la primera creación de Space lance una excepción
        mock_space_create.side_effect = Exception("Fallo simulado en PostGIS/Database")
        previous_version_id = self.floor.active_version_id
        previous_version_count = self.floor.versions.count()

        with self.assertRaisesRegex(Exception, "Fallo simulado en PostGIS/Database"):
            ApprovalService.approve_plan(self.plan_review.id, reviewed_by=self.user)

        # La candidata queda como historial; no se activa ni se aprueba el plan.
        self.plan_review.refresh_from_db()
        self.assertEqual(self.plan_review.status, SpatialPlanStatus.REQUIRES_REVIEW)
        self.assertIsNone(self.plan_review.reviewed_at)
        self.floor.refresh_from_db()
        self.assertEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.versions.count(), previous_version_count + 1)
        self.assertEqual(Space.objects.filter(floor_version=self.floor.active_version).count(), 0)
        candidate = self.floor.versions.exclude(pk=previous_version_id).get()
        self.assertEqual(candidate.source_plan_id, self.plan_review.id)
        self.assertEqual(Space.objects.filter(floor_version=candidate).count(), 0)

    @patch('maps.models.Portal.objects.create', side_effect=Exception('Fallo al persistir portal'))
    def test_approve_plan_keeps_spaces_as_inactive_history_when_portal_creation_fails(self, mock_portal_create):
        previous_version_id = self.floor.active_version_id
        previous_version_count = self.floor.versions.count()
        with self.assertRaisesRegex(Exception, 'Fallo al persistir portal'):
            ApprovalService.approve_plan(self.plan_review.id, reviewed_by=self.user)

        self.plan_review.refresh_from_db()
        self.floor.refresh_from_db()
        self.assertEqual(self.plan_review.status, SpatialPlanStatus.REQUIRES_REVIEW)
        self.assertIsNone(self.plan_review.reviewed_at)
        self.assertEqual(self.floor.active_version_id, previous_version_id)
        self.assertEqual(self.floor.versions.count(), previous_version_count + 1)
        candidate = self.floor.versions.exclude(pk=previous_version_id).get()
        self.assertEqual(candidate.source_plan_id, self.plan_review.id)
        self.assertEqual(Space.objects.filter(floor_version=candidate).count(), 2)
        self.assertEqual(Portal.objects.filter(floor_version=candidate).count(), 0)
        self.assertEqual(NavigationEdge.objects.filter(floor_version=candidate).count(), 0)

class SpatialPlanRejectTests(AuthenticatedAPITestCase):
    """Pruebas de integración para el rechazo manual de planos (POST /api/plans/<id>/reject/)."""

    def setUp(self):
        """Creación de la estructura base y plantas aisladas para evitar violar restricciones UNIQUE."""
        self.campus = create_campus_with_version(
            name="Campus Oeste",
            slug="campus-oeste",
            geometry=Polygon(((0, 0), (0, 10), (10, 10), (10, 0), (0, 0)))
        )
        self.building = create_building_with_footprint(
            name="Edificio E",
            code="ED-E",
            campus=self.campus,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor1 = create_floor_with_version(
            name="Planta 1",
            level=1,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor2 = create_floor_with_version(
            name="Planta 2",
            level=2,
            building=self.building,
            geometry=Polygon(((1, 1), (1, 9), (9, 9), (9, 1), (1, 1)))
        )
        self.floor_ct = ContentType.objects.get_for_model(Floor)

        # Plano 1: Estado REQUIRES_REVIEW listo para ser rechazado
        self.plan_review = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor1.id,
            status=SpatialPlanStatus.REQUIRES_REVIEW,
            file_hash="hash_reject_test_1"
        )

    def test_reject_plan_success(self):
        """5.1 Verifica que un plano en REQUIRES_REVIEW pueda ser rechazado guardando la razón en error_log."""
        active_version_id = self.floor1.active_version_id
        version_count = self.floor1.versions.count()
        Space.objects.create(
            floor_version=self.floor1.active_version,
            name='Espacio ya aprobado',
            space_type='ROOM',
            geometry=Polygon(((2, 2), (4, 2), (4, 4), (2, 4), (2, 2))),
        )
        url = reverse('plan-reject', kwargs={'pk': self.plan_review.id})
        reason = "Ilegible: Las paredes de la zona este no están claras"
        
        response = self.client.post(url, {'reason': reason}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        self.plan_review.refresh_from_db()
        self.assertEqual(self.plan_review.status, SpatialPlanStatus.REJECTED)
        self.assertIn(reason, str(self.plan_review.error_log))
        self.assertEqual(self.plan_review.reviewed_by_id, self.user.id)
        self.assertEqual(self.plan_review.review_notes, reason)
        self.assertIsNotNone(self.plan_review.reviewed_at)
        self.floor1.refresh_from_db()
        self.assertEqual(self.floor1.active_version_id, active_version_id)
        self.assertEqual(self.floor1.versions.count(), version_count)
        self.assertEqual(Space.objects.filter(floor_version_id=active_version_id).count(), 1)

    def test_reject_plan_invalid_status(self):
        """5.2 Verifica error HTTP 400 al intentar rechazar un plano que ya está en estado APPROVED."""
        plan_approved = SpatialPlan.objects.create(
            content_type=self.floor_ct,
            object_id=self.floor2.id,
            status=SpatialPlanStatus.APPROVED,
            file_hash="hash_reject_test_2"
        )

        url = reverse('plan-reject', kwargs={'pk': plan_approved.id})
        response = self.client.post(url, {'reason': "Ya no me gusta"}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        plan_approved.refresh_from_db()
        # El estado debe mantenerse intacto
        self.assertEqual(plan_approved.status, SpatialPlanStatus.APPROVED)
