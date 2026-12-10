from django.urls import reverse
from django.contrib.gis.geos import Polygon, LineString
from rest_framework import status

from maps.models import Campus, Building, Floor, FloorVersion, Space, NavigationEdge
from .base import AuthenticatedAPITestCase, create_floor_with_version


class MapsAPITestCase(AuthenticatedAPITestCase):
    """
    Suite de pruebas de integración para la API REST del módulo de mapas,
    cobertura de serializadores GeoJSON y endpoints de consulta CRUD/Read-Only.
    """

    @classmethod
    def setUpTestData(cls):
        """Creación de la jerarquía espacial base en PostGIS."""
        cls.campus = Campus.objects.create(
            name="Campus Sur API",
            slug="campus-sur-api",
            geometry=Polygon(((0, 0), (0, 100), (100, 100), (100, 0), (0, 0)))
        )
        cls.building = Building.objects.create(
            campus=cls.campus,
            name="Edificio Informática",
            code="ED-INF",
            geometry=Polygon(((10, 10), (10, 90), (90, 90), (90, 10), (10, 10)))
        )
        cls.second_building = Building.objects.create(
            campus=cls.campus, name="Edificio Anexo", code="ED-ANEX",
            geometry=Polygon(((10, 10), (10, 90), (90, 90), (90, 10), (10, 10)))
        )
        cls.other_campus = Campus.objects.create(
            name="Campus Norte API", slug="campus-norte-api",
            geometry=Polygon(((0, 0), (0, 100), (100, 100), (100, 0), (0, 0)))
        )
        cls.other_building = Building.objects.create(
            campus=cls.other_campus, name="Edificio Ciencias", code="ED-CIEN",
            geometry=Polygon(((10, 10), (10, 90), (90, 90), (90, 10), (10, 10)))
        )
        cls.floor = create_floor_with_version(
            building=cls.building,
            level=1,
            name="Primera Planta",
            geometry=Polygon(((10, 10), (10, 90), (90, 90), (90, 10), (10, 10))),
            version_number=2
        )
        cls.space_1 = Space.objects.create(
            floor_version=cls.floor.active_version,
            name="Laboratorio 1.1",
            space_type="LABORATORY",
            geometry=Polygon(((15, 15), (15, 30), (30, 30), (30, 15), (15, 15)))
        )
        cls.space_2 = Space.objects.create(
            floor_version=cls.floor.active_version,
            name="Aula 1.2",
            space_type="CLASSROOM",
            geometry=Polygon(((35, 15), (35, 30), (50, 30), (50, 15), (35, 15)))
        )
        cls.historical_version = FloorVersion.objects.create(
            floor=cls.floor, version_number=1,
            geometry=Polygon(((10, 10), (10, 90), (90, 90), (90, 10), (10, 10)))
        )
        cls.historical_space = Space.objects.create(
            floor_version=cls.historical_version, name="Espacio histórico", space_type="ROOM",
            geometry=Polygon(((55, 15), (55, 30), (70, 30), (70, 15), (55, 15)))
        )
        cls.other_floor = create_floor_with_version(
            building=cls.other_building, level=1, name="Primera Planta Norte",
            geometry=Polygon(((10, 10), (10, 90), (90, 90), (90, 10), (10, 10)))
        )
        cls.other_space = Space.objects.create(
            floor_version=cls.other_floor.active_version, name="Aula Norte", space_type="CLASSROOM",
            geometry=Polygon(((15, 15), (15, 30), (30, 30), (30, 15), (15, 15)))
        )
        cls.other_space_2 = Space.objects.create(
            floor_version=cls.other_floor.active_version, name="Laboratorio Norte", space_type="LABORATORY",
            geometry=Polygon(((35, 15), (35, 30), (50, 30), (50, 15), (35, 15)))
        )
        cls.second_floor = create_floor_with_version(
            building=cls.building, level=2, name="Segunda Planta",
            geometry=Polygon(((10, 10), (10, 90), (90, 90), (90, 10), (10, 10)))
        )
        cls.space_3 = Space.objects.create(
            floor_version=cls.second_floor.active_version, name="Sala de estudio", space_type="ROOM",
            geometry=Polygon(((15, 15), (15, 30), (30, 30), (30, 15), (15, 15)))
        )
        cls.space_4 = Space.objects.create(
            floor_version=cls.second_floor.active_version, name="Pasillo de planta", space_type="CORRIDOR",
            geometry=Polygon(((35, 15), (35, 30), (50, 30), (50, 15), (35, 15)))
        )
        cls.edge = NavigationEdge.objects.create(
            name="Pasillo Lab-Aula",
            source_space=cls.space_1,
            target_space=cls.space_2,
            floor_version=cls.floor.active_version,
            geometry=LineString((22.5, 22.5), (42.5, 22.5)),
            is_accessible=True
        )
        cls.edge_2 = NavigationEdge.objects.create(
            name="Puerta sala-pasillo", source_space=cls.space_3, target_space=cls.space_4,
            floor_version=cls.second_floor.active_version,
            geometry=LineString((22.5, 22.5), (42.5, 22.5)), is_accessible=True
        )
        cls.edge_3 = NavigationEdge.objects.create(
            name="Conexión aula-laboratorio norte", source_space=cls.other_space, target_space=cls.other_space_2,
            floor_version=cls.other_floor.active_version,
            geometry=LineString((15, 20), (30, 20)), is_accessible=False
        )

    # -------------------------------------------------------------------------
    # Pruebas de Campus, Building y Floor Endpoints
    # -------------------------------------------------------------------------

    def test_list_campuses(self):
        """Verifica la obtención del listado de campus registrados."""
        url = reverse('campus-list')
        response = self.client.get(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            {campus['id'] for campus in response.data},
            {self.campus.id, self.other_campus.id},
        )

    def test_get_campus_detail_success(self):
        """Verifica la recuperación de los detalles de un campus por su ID."""
        url = reverse('campus-detail', kwargs={'pk': self.campus.id})
        response = self.client.get(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Si la respuesta es GeoJSON, el nombre está dentro de 'properties'
        data = response.data
        self.assertEqual(data['id'], self.campus.id)
        name = data['properties']['name'] if 'properties' in data else data['name']
        self.assertEqual(name, "Campus Sur API")

    def test_get_campus_detail_not_found(self):
        """[CASO LÍMITE] Verifica respuesta HTTP 404 al consultar un Campus inexistente."""
        url = reverse('campus-detail', kwargs={'pk': 99999})
        response = self.client.get(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_buildings_filtered_by_campus(self):
        """Verifica el filtrado de edificios por ID de campus."""
        url = reverse('building-list')
        # Probar con campus_id o campus según la configuración de tu FilterSet
        response = self.client.get(url, {'campus': self.campus.id}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        data = response.json()
        features = data['features'] if isinstance(data, dict) and 'features' in data else data
        self.assertEqual(
            {building['id'] for building in features},
            {self.building.id, self.second_building.id},
        )
        self.assertEqual({building['code'] for building in features}, {"ED-INF", "ED-ANEX"})

    def test_list_buildings_filtered_by_campus_id_alias(self):
        response = self.client.get(reverse('building-list'), {'campus_id': self.other_campus.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([building['id'] for building in response.data], [self.other_building.id])

    def test_list_buildings_filter_without_matches(self):
        response = self.client.get(reverse('building-list'), {'campus': 99999})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, [])

    # -------------------------------------------------------------------------
    # Contrato espacial local: JSON de geometría con marco y unidad explícitos
    # -------------------------------------------------------------------------

    def test_spaces_geojson_format_structure(self):
        """Verifica que los espacios indiquen geometría local y su marco pixelar."""
        url = reverse('space-list')
        response = self.client.get(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(
            {space['id'] for space in data},
            {self.space_1.id, self.space_2.id, self.space_3.id, self.space_4.id, self.other_space.id, self.other_space_2.id},
        )
        space = next(item for item in data if item['id'] == self.space_1.id)
        self.assertEqual(space['geometry']['type'], 'Polygon')
        self.assertEqual(space['coordinate_system']['srid'], 0)
        self.assertEqual(space['coordinate_system']['unit'], 'px')
        self.assertEqual(space['coordinate_system']['origin'], 'top_left')

    def test_spaces_filtering_by_floor(self):
        """Verifica el filtro de recintos por ID de planta."""
        url = reverse('space-list')
        response = self.client.get(url, {'floor_id': self.floor.id}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual({space['id'] for space in data}, {self.space_1.id, self.space_2.id})

    def test_spaces_filtering_by_other_floor(self):
        response = self.client.get(reverse('space-list'), {'floor_id': self.second_floor.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual({space['id'] for space in response.data}, {self.space_3.id, self.space_4.id})

    def test_spaces_filter_without_matches(self):
        response = self.client.get(reverse('space-list'), {'floor_id': 99999})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, [])

    # -------------------------------------------------------------------------
    # Pruebas de NavigationEdge Endpoints
    # -------------------------------------------------------------------------

    def test_list_navigation_edges(self):
        """Verifica la consulta de aristas de navegación en formato GeoJSON/JSON."""
        url = reverse('navigationedge-list')
        response = self.client.get(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        records = {edge['id']: edge for edge in data}
        self.assertEqual(set(records), {self.edge.id, self.edge_2.id, self.edge_3.id})
        self.assertEqual(records[self.edge.id]['floor_version'], self.floor.active_version_id)
        self.assertEqual(records[self.edge.id]['source_space'], self.space_1.id)
        self.assertEqual(records[self.edge.id]['target_space'], self.space_2.id)
        self.assertEqual(records[self.edge_2.id]['floor_version'], self.second_floor.active_version_id)
        self.assertEqual(records[self.edge_2.id]['source_space'], self.space_3.id)
        self.assertEqual(records[self.edge_2.id]['target_space'], self.space_4.id)
        self.assertEqual(records[self.edge_3.id]['floor_version'], self.other_floor.active_version_id)
