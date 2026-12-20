import os
import json
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.contrib.gis.geos import Point
from rest_framework import status

from maps.models import Building, BuildingFootprint, Campus, CampusVersion, Floor, FloorVersion, Space, NavigationEdge
from .base import AuthenticatedAPITestCase
from maps.patterns import (
    SpatialEntityFactory,
    ImportComposite,
    CampusImportStep,
    BuildingImportStep,
    FloorImportStep,
    SpaceImportStep,
    NavigationEdgeImportStep,
)

class GeoSpatialPipelineTestCase(AuthenticatedAPITestCase):
    """
    Suite de pruebas unitarias y de integración avanzada para la capa espacial, 
    patrones de diseño (Factory/Composite) y comandos de importación.
    """

    def setUp(self):
        """Configuración del entorno inicial y fixture JSON sintético."""
        self.test_json_path = 'campus_test_fixtures.json'
        self.sample_data = {
            "campus": {
                "name": "Campus de Pruebas QA",
                "geometry": "POLYGON ((0 0, 0 200, 200 200, 200 0, 0 0))"
            },
            "building": {
                "name": "Edificio Gamma",
                "code": "ED-GAMMA",
                "geometry": "POLYGON ((10 10, 10 100, 100 100, 100 10, 10 10))"
            },
            "floor": {
                "level": 1,
                "name": "Primera Planta",
                "geometry": "POLYGON ((10 10, 10 100, 100 100, 100 10, 10 10))"
            },
            "spaces": [
                {
                    "proposal_id": "TEST-001",
                    "name": "Aula Magna",
                    "space_type": "ROOM",
                    "geometry": "POLYGON ((20 20, 20 40, 40 40, 40 20, 20 20))"
                },
                {
                    "proposal_id": "TEST-002",
                    "name": "Laboratorio de I+D",
                    "space_type": "CORRIDOR",
                    "geometry": "POLYGON ((40 20, 40 40, 70 40, 70 20, 40 20))"
                }
            ],
            "edges": [
                {
                    "name": "Camino Conector",
                    "source_proposal_id": "TEST-001",
                    "target_proposal_id": "TEST-002",
                    "geometry": "LINESTRING (30 30, 55 30)"
                }
            ]
        }
        
        with open(self.test_json_path, 'w', encoding='utf-8') as f:
            json.dump(self.sample_data, f)

    def tearDown(self):
        """Limpieza del entorno tras ejecutar los tests."""
        if os.path.exists(self.test_json_path):
            os.remove(self.test_json_path)

    def test_procedural_extractor_command(self):
        """Verifica que el ProceduralExtractor procesa el JSON e inyecta los modelos correctamente."""
        call_command('import_campus', self.test_json_path)

        self.assertEqual(Campus.objects.count(), 1)
        self.assertEqual(Space.objects.count(), 2)
        self.assertEqual(NavigationEdge.objects.count(), 1)

        campus = Campus.objects.get(name="Campus de Pruebas QA")
        floor = Floor.objects.get(building__campus=campus)
        aula_magna = Space.objects.get(name="Aula Magna")
        edge = NavigationEdge.objects.get()
        self.assertEqual(floor.versions.count(), 1)
        self.assertEqual(floor.active_version.version_number, 1)
        self.assertEqual(floor.active_version.floor_id, floor.id)
        self.assertEqual(FloorVersion._meta.get_field('geometry').srid, 0)
        self.assertEqual(floor.active_version.geometry.geom_type, 'Polygon')
        self.assertEqual(floor.active_version.geometry.coords[0][0], (10.0, 10.0))
        self.assertEqual(aula_magna.floor_version_id, floor.active_version_id)
        self.assertEqual(edge.source_space, aula_magna)
        self.assertEqual(edge.target_space.name, "Laboratorio de I+D")
        self.assertEqual(edge.floor_version_id, floor.active_version_id)
        self.assertEqual(CampusVersion._meta.get_field('geometry').srid, 0)
        self.assertEqual(BuildingFootprint._meta.get_field('geometry').srid, 0)
        self.assertTrue(campus.geometry.covers(Point(0, 0)))
        self.assertTrue(campus.geometry.covers(Point(200, 200)))
        self.assertEqual(aula_magna.geometry.geom_type, 'Polygon')
        self.assertEqual(len(aula_magna.geometry.coords[0]), 5)
        self.assertEqual(aula_magna.space_type, "ROOM")

    def test_import_rejects_unsupported_space_type_atomically(self):
        self.sample_data['spaces'][1]['space_type'] = 'LABORATORY'
        with open(self.test_json_path, 'w', encoding='utf-8') as f:
            json.dump(self.sample_data, f)

        with self.assertRaises(CommandError):
            call_command('import_campus', self.test_json_path)

        self.assertEqual(Campus.objects.count(), 0)
        self.assertEqual(Building.objects.count(), 0)
        self.assertEqual(Floor.objects.count(), 0)
        self.assertEqual(FloorVersion.objects.count(), 0)
        self.assertEqual(Space.objects.count(), 0)
        self.assertEqual(NavigationEdge.objects.count(), 0)

    def test_imported_spaces_require_unique_proposal_ids(self):
        self.sample_data['spaces'][1]['proposal_id'] = self.sample_data['spaces'][0]['proposal_id']
        with open(self.test_json_path, 'w', encoding='utf-8') as f:
            json.dump(self.sample_data, f)

        with self.assertRaises(CommandError):
            call_command('import_campus', self.test_json_path)

        self.assertEqual(Campus.objects.count(), 0)
        self.assertEqual(Building.objects.count(), 0)
        self.assertEqual(Floor.objects.count(), 0)
        self.assertEqual(FloorVersion.objects.count(), 0)
        self.assertEqual(Space.objects.count(), 0)
        self.assertEqual(NavigationEdge.objects.count(), 0)

    def test_factory_creates_explicit_entity_handlers(self):
        """Verifica que el factory expone un mecanismo explícito para crear handlers por tipo de entidad."""
        factory = SpatialEntityFactory()

        self.assertIsInstance(factory.create_handler('campus'), CampusImportStep)
        self.assertIsInstance(factory.create_handler('building'), BuildingImportStep)
        self.assertIsInstance(factory.create_handler('floor'), FloorImportStep)
        self.assertIsInstance(factory.create_handler('spaces'), SpaceImportStep)
        self.assertIsInstance(factory.create_handler('edges'), NavigationEdgeImportStep)

        with self.assertRaises(ValueError):
            factory.create_handler('unknown')

    def test_composite_pipeline_executes_children_in_order(self):
        """Verifica que el composite ejecuta los pasos de importación de forma ordenada."""
        calls = []

        class RecordingStep:
            def __init__(self, name):
                self.name = name

            def process(self, payload, context):
                calls.append(self.name)
                context[self.name] = True

        pipeline = ImportComposite()
        pipeline.add(RecordingStep('campus'))
        pipeline.add(RecordingStep('building'))
        pipeline.process({}, {})

        self.assertEqual(calls, ['campus', 'building'])

    def test_api_geojson_output_format(self):
        """Verifica que la API expone geometría JSON local en píxeles."""
        call_command('import_campus', self.test_json_path)

        url = reverse('space-list')
        response = self.client.get(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        data = response.json()
        self.assertEqual({space['name'] for space in data}, {"Aula Magna", "Laboratorio de I+D"})
        aula = next(space for space in data if space['name'] == "Aula Magna")
        floor = Floor.objects.get(building__name="Edificio Gamma")
        self.assertEqual(aula['floor_version'], floor.active_version_id)
        self.assertEqual(aula['geometry']['type'], 'Polygon')
        self.assertEqual(aula['coordinate_system']['unit'], 'px')

    def test_extractor_rollback_on_corrupted_geometry(self):
        """
        [ACID / Transaccionalidad]
        Verifica que ante una geometría corrupta al final del JSON, 
        la BDD realice un ROLLBACK impidiendo datos parciales.
        """
        corrupted_json_path = 'campus_corrupted_test.json'
        corrupted_data = self.sample_data.copy()
        
        # Simulamos un fallo crítico de la IA inyectando un string de geometría totalmente roto
        corrupted_data['edges'][0]['geometry'] = "LINESTRING(NOT_A_VALID_COORDINATE_CORRUPTED)"

        with open(corrupted_json_path, 'w', encoding='utf-8') as f:
            json.dump(corrupted_data, f)

        try:
            # El cargador procedimental debe detectar el error de PostGIS y lanzar un CommandError
            with self.assertRaises(CommandError):
                call_command('import_campus', corrupted_json_path)
            
            # CONTROL DE CALIDAD: Aseguramos que la base de datos se mantiene virgen.
            # No debe haberse guardado absolutamente NADA del JSON, impidiendo datos corruptos parciales.
            self.assertEqual(Campus.objects.count(), 0)
            self.assertEqual(Building.objects.count(), 0)
            self.assertEqual(Floor.objects.count(), 0)
            self.assertEqual(FloorVersion.objects.count(), 0)
            self.assertEqual(Space.objects.count(), 0)
            self.assertEqual(NavigationEdge.objects.count(), 0)
            
        finally:
            if os.path.exists(corrupted_json_path):
                os.remove(corrupted_json_path)

    def test_edge_topological_coherence_with_spaces(self):
        """
        [Coherencia de Grafo IndoorGML]
        Verifica mediante PostGIS que las aristas de navegación 
        intersectan físicamente con sus celdas.
        """
        # Inyectamos el campus sintético estructurado
        call_command('import_campus', self.test_json_path)

        # Recuperamos la arista del grafo dual
        edge = NavigationEdge.objects.first()

        # PostGIS analiza espacialmente si la línea cruza o toca los polígonos de las habitaciones
        intersects_source = edge.geometry.intersects(edge.source_space.geometry)
        intersects_target = edge.geometry.intersects(edge.target_space.geometry)

        # Si la IA pintara una arista fuera de la habitación, este assert tumbaría el test
        self.assertTrue(intersects_source, "ERROR CRÍTICO: La arista de navegación no intersecta con el espacio de origen.")
        self.assertTrue(intersects_target, "ERROR CRÍTICO: La arista de navegación no intersecta con el espacio de destino.")


    def test_factory_ocp_compliance(self):
        """Prueba que la fábrica puede expandirse en tiempo de ejecución sin modificarse."""
        from maps.factories import SpatialEntityFactory, BaseCreator
        
        # 1. Registrar una entidad ficticia al vuelo
        registry = SpatialEntityFactory._registry
        previous_creator = registry.get('mock_zone')

        @SpatialEntityFactory.register('mock_zone')
        class MockZoneCreator(BaseCreator):
            @staticmethod
            def execute_creation(**kwargs):
                return "Entidad Extendida Exitosamente", True

        def restore_registry():
            if previous_creator is None:
                registry.pop('mock_zone', None)
            else:
                registry['mock_zone'] = previous_creator

        self.addCleanup(restore_registry)

        # 2. Invocar la creación sin haber tocado el core de la factoría
        result, created = SpatialEntityFactory.create('mock_zone')
        self.assertTrue(created)
        self.assertEqual(result, "Entidad Extendida Exitosamente")

    def test_wkt_sql_payload_is_rejected_without_database_changes(self):
        """
        [SEGURIDAD]
        Verifica que intentos de inyección SQL dentro de la cadena WKT
        sean rechazados por la capa GIS/ORM de forma totalmente segura.
        """
        injection_json_path = 'campus_injection_test.json'
        injection_data = self.sample_data.copy()
        
        # Inyección SQL maliciosa dentro de un formato WKT aparentemente válido
        injection_data['campus']['geometry'] = (
            "POLYGON ((10 10, 10 20, 20 20, 20 10, 10 10)); "
            "DROP TABLE maps_campus CASCADE; --"
        )

        with open(injection_json_path, 'w', encoding='utf-8') as f:
            json.dump(injection_data, f)

        try:
            with self.assertRaises(CommandError):
                call_command('import_campus', injection_json_path)
            
            # Comprobar que la base de datos no fue alterada ni la tabla eliminada
            self.assertEqual(Campus.objects.count(), 0)
            self.assertEqual(Building.objects.count(), 0)
            self.assertEqual(Floor.objects.count(), 0)
            self.assertEqual(FloorVersion.objects.count(), 0)
            self.assertEqual(Space.objects.count(), 0)
            self.assertEqual(NavigationEdge.objects.count(), 0)
        finally:
            if os.path.exists(injection_json_path):
                os.remove(injection_json_path)

    def test_pipeline_rejects_negative_pixel_coordinates(self):
        """Reject negative pixel coordinates in the local SRID 0 frame."""
        negative_pixel_json = 'campus_negative_pixel_test.json'
        invalid_data = json.loads(json.dumps(self.sample_data))
        invalid_data['spaces'][0]['geometry'] = "POLYGON ((-1 20, -1 30, 10 30, 10 20, -1 20))"

        with open(negative_pixel_json, 'w', encoding='utf-8') as f:
            json.dump(invalid_data, f)

        try:
            with self.assertRaises(CommandError):
                call_command('import_campus', negative_pixel_json)

            self.assertEqual(Campus.objects.count(), 0)
            self.assertEqual(Building.objects.count(), 0)
            self.assertEqual(Floor.objects.count(), 0)
            self.assertEqual(FloorVersion.objects.count(), 0)
            self.assertEqual(Space.objects.count(), 0)
            self.assertEqual(NavigationEdge.objects.count(), 0)
        finally:
            if os.path.exists(negative_pixel_json):
                os.remove(negative_pixel_json)
