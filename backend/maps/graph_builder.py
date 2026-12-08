import networkx as nx
from typing import Optional
from django.db.models import F
from .models import Space, NavigationEdge, Portal, VConn


class GraphBuilder:
    """
    Servicio encargado de construir y abstraer la representación de la red 
    de navegación interior como un Grafo Dirigido de NetworkX (nx.DiGraph).
    """

    @staticmethod
    def build_graph(
        building_id: Optional[int] = None, 
        floor_id: Optional[int] = None, 
        only_accessible: bool = False
    ) -> nx.DiGraph:
        """
        Construye un grafo dirigido a partir de las entidades de la BD.
        
        :param building_id: ID opcional para filtrar el grafo por edificio.
        :param floor_id: ID opcional para filtrar el grafo por planta específica.
        :param only_accessible: Si es True, filtra únicamente aristas accesibles (PMR).
        :return: Objeto nx.DiGraph poblado con nodos (Space) y aristas (NavigationEdge).
        """
        graph = nx.DiGraph()

        # 1. Filtrado base de espacios (Nodos)
        spaces_queryset = Space.objects.select_related('floor_version__floor__building').filter(
            floor_version__floor__active_version_id=F('floor_version_id')
        )
        
        if floor_id:
            spaces_queryset = spaces_queryset.filter(floor_version__floor_id=floor_id)
        elif building_id:
            spaces_queryset = spaces_queryset.filter(floor_version__floor__building_id=building_id)

        # Mapeo rápido de IDs de espacios válidos en el contexto
        valid_space_ids = set(spaces_queryset.values_list('id', flat=True))

        # 2. Agregar Nodos al Grafo
        for space in spaces_queryset:
            centroid = space.geometry.centroid
            graph.add_node(
                space.id,
                name=space.name,
                space_type=space.space_type,
                floor_id=space.floor_id,
                building_id=space.floor.building_id,
                building_code=space.floor.building.code,
                coordinates=(centroid.x, centroid.y),
                node_type='space'
            )

        # 3. Filtrado base de conexiones (Aristas)
        edges_queryset = NavigationEdge.objects.select_related(
            'source_space', 'target_space'
        ).filter(
            source_space_id__in=valid_space_ids,
            target_space_id__in=valid_space_ids
        )

        if only_accessible:
            edges_queryset = edges_queryset.filter(is_accessible=True)

        # 4. Agregar Aristas al Grafo con pesos calculados
        for edge in edges_queryset:
            # Cálculo de la longitud geográfica/métrica del tramo en grados/metros
            # Si la geometría de la arista existe, usamos su longitud; de lo contrario, distancia entre centroides
            weight = edge.geometry.length if edge.geometry else 1.0

            graph.add_edge(
                edge.source_space_id,
                edge.target_space_id,
                edge_id=edge.id,
                name=edge.name,
                weight=weight,
                is_accessible=edge.is_accessible,
                geometry_wkt=edge.geometry.wkt if edge.geometry else None
            )

        # Un Portal representa un acceso físico entre dos espacios del mismo marco.
        portals = Portal.objects.select_related('space_a', 'space_b').filter(
            space_a_id__in=valid_space_ids,
            space_b_id__in=valid_space_ids,
            validation_status='APPROVED',
        )
        for portal in portals:
            weight = (portal.space_a.geometry.centroid.distance(portal.geometry) +
                      portal.geometry.distance(portal.space_b.geometry.centroid))
            for source_id, target_id in (
                (portal.space_a_id, portal.space_b_id),
                (portal.space_b_id, portal.space_a_id),
            ):
                graph.add_edge(
                    source_id, target_id, portal_id=portal.id, weight=weight,
                    is_accessible=True, connection_type=portal.type,
                    coordinates=(portal.geometry.x, portal.geometry.y),
                    geometry_wkt=portal.geometry.wkt,
                )

        # Cada VConn es un extremo local; el cambio entre plantas cuesta cero.
        if floor_id is None:
            vconns = VConn.objects.select_related('space__floor_version__floor', 'vconn_next').filter(
                validation_status='APPROVED',
                space__floor_version__floor__active_version_id=F('space__floor_version_id'),
                vconn_next__space__floor_version__floor__active_version_id=F('vconn_next__space__floor_version_id'),
                vconn_next__isnull=False,
                vconn_next__vconn_next_id=F('pk'),
                vconn_next__group_id=F('group_id'),
                vconn_next__type=F('type'),
            ).exclude(space__floor_version__floor_id=F('vconn_next__space__floor_version__floor_id'))
            if building_id:
                vconns = vconns.filter(space__floor_version__floor__building_id=building_id)
            for vconn in vconns:
                node = ('vconn', vconn.pk)
                graph.add_node(node, node_type='vconn', group_id=str(vconn.group_id),
                               floor_id=vconn.space.floor_id, coordinates=(vconn.geometry.x, vconn.geometry.y))
                accessible = vconn.type != VConn.VConnType.STAIRS
                if vconn.space_id in graph:
                    local_distance = vconn.space.geometry.centroid.distance(vconn.geometry)
                    graph.add_edge(vconn.space_id, node, weight=local_distance, is_accessible=accessible,
                                   connection='vertical_access', group_id=str(vconn.group_id))
                    graph.add_edge(node, vconn.space_id, weight=local_distance, is_accessible=accessible,
                                   connection='vertical_access', group_id=str(vconn.group_id))
                graph.add_edge(node, ('vconn', vconn.vconn_next_id), weight=0.0, is_accessible=accessible,
                               connection='vertical_transition', group_id=str(vconn.group_id))

        return graph
