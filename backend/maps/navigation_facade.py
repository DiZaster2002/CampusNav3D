from typing import Dict, Any, Optional
from .graph_builder import GraphBuilder
from .routing_strategies import RoutingStrategy, FastestPathStrategy, AccessiblePathStrategy
from .models import Space


class NavigationFacade:
    """
    Fachada principal del subsistema de enrutado e itinerarios interiores (Patrón Façade).
    Simplifica el consumo unificando la selección de estrategia, la extracción del grafo
    y el enriquecimiento con atributos de dominio GIS.
    """

    STRATEGY_MAP: Dict[str, type] = {
        'fastest': FastestPathStrategy,
        'accessible': AccessiblePathStrategy,
    }

    @classmethod
    def get_route(
        cls, 
        start_space_id: int, 
        target_space_id: int, 
        preference: str = 'fastest',
        building_id: Optional[int] = None,
        floor_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Calcula una ruta entre dos espacios y devuelve la secuencia enriquecida con metadatos.

        :param start_space_id: ID del espacio de origen (Space ID).
        :param target_space_id: ID del espacio de destino (Space ID).
        :param preference: Preferencia de enrutado ('fastest' o 'accessible').
        :param building_id: ID opcional para acotar el grafo por edificio.
        :param floor_id: ID opcional para acotar el grafo por planta.
        :return: Diccionario estructurado con el itinerario y detalles semánticos.
        """
        # 1. Seleccionar estrategia de enrutado
        strategy_class = cls.STRATEGY_MAP.get(preference.lower(), FastestPathStrategy)
        strategy: RoutingStrategy = strategy_class()

        # 2. Construir grafo filtrado
        only_accessible = (preference.lower() == 'accessible')
        graph = GraphBuilder.build_graph(
            building_id=building_id,
            floor_id=floor_id,
            only_accessible=only_accessible
        )

        # 3. Delegar cálculo del itinerario
        route_result = strategy.calculate_route(graph, start_space_id, target_space_id)

        # 4. Expandir el camino en pasos legibles, incluyendo las aristas Portal recorridas.
        path_node_ids = route_result.get("path", [])
        route_steps = []
        for index, node_id in enumerate(path_node_ids):
            if isinstance(node_id, tuple) and node_id[0] == 'vconn':
                attrs = graph.nodes[node_id]
                route_steps.append({
                    'type': 'vconn',
                    'id': node_id[1],
                    'group_id': attrs.get('group_id'),
                    'floor_id': attrs.get('floor_id'),
                    'coordinates': list(attrs.get('coordinates', ())),
                })
            elif isinstance(node_id, int):
                attrs = graph.nodes[node_id]
                route_steps.append({
                    'type': 'space',
                    'id': node_id,
                    'name': attrs.get('name'),
                    'floor_id': attrs.get('floor_id'),
                    'coordinates': list(attrs.get('coordinates', ())),
                })

            if index + 1 >= len(path_node_ids):
                continue
            next_node_id = path_node_ids[index + 1]
            edge = graph.get_edge_data(node_id, next_node_id, {})
            edge_type = edge.get('connection')
            if 'portal_id' in edge:
                route_steps.append({
                    'type': 'portal',
                    'id': edge['portal_id'],
                    'portal_type': edge.get('connection_type'),
                    'from_space_id': node_id,
                    'to_space_id': next_node_id,
                    'coordinates': list(edge.get('coordinates', ())),
                    'route_score': edge.get('weight', 0.0),
                    'route_score_unit': 'px',
                })
            elif 'edge_id' in edge:
                route_steps.append({
                    'type': 'navigation_edge',
                    'id': edge['edge_id'],
                    'from_space_id': node_id,
                    'to_space_id': next_node_id,
                    'route_score': edge.get('weight', 0.0),
                    'route_score_unit': 'px',
                })
            elif edge_type == 'vertical_access':
                vconn_node = next_node_id if isinstance(next_node_id, tuple) else node_id
                space_node = node_id if isinstance(node_id, int) else next_node_id
                route_steps.append({
                    'type': 'vconn_access',
                    'space_id': space_node,
                    'vconn_id': vconn_node[1],
                    'route_score': edge.get('weight', 0.0),
                    'route_score_unit': 'px',
                })
            elif edge_type == 'vertical_transition':
                route_steps.append({
                    'type': 'floor_transition',
                    'from_vconn_id': node_id[1],
                    'to_vconn_id': next_node_id[1],
                    'group_id': edge.get('group_id'),
                    'route_score': 0.0,
                    'route_score_unit': 'px',
                })

        route_result['route_steps'] = route_steps
        route_result['portal_ids'] = [step['id'] for step in route_steps if step['type'] == 'portal']

        # 5. Enriquecer los nodos de la ruta con información del modelo Space
        if path_node_ids:
            space_ids = [node_id for node_id in path_node_ids if isinstance(node_id, int)]
            spaces = Space.objects.filter(id__in=space_ids).select_related('floor_version__floor__building')
            space_map = {space.id: space for space in spaces}

            detailed_path = []
            for node_id in path_node_ids:
                if not isinstance(node_id, int):
                    vconn_id = node_id[1] if isinstance(node_id, tuple) and node_id[0] == 'vconn' else None
                    detailed_path.append({'type': 'vertical_connection', 'vconn_id': vconn_id})
                    continue
                space = space_map.get(node_id)
                if space:
                    centroid = space.geometry.centroid
                    detailed_path.append({
                        "id": space.id,
                        "name": space.name,
                        "space_type": space.space_type,
                        "building_code": space.floor.building.code,
                        "floor_level": space.floor.level,
                        "coordinates": [centroid.x, centroid.y]
                    })
            route_result["detailed_path"] = detailed_path
            route_result['route_score_unit'] = 'px'

        return route_result
