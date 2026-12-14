from rest_framework import viewsets, status, generics
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.decorators import action
from django.db import transaction
from django.db.models import F
from uuid import UUID, uuid4

from .models import Campus, Building, Floor, Space, NavigationEdge, Portal, VConn, SpatialPlan
from .serializers import (
    CampusSerializer,
    BuildingSerializer,
    FloorSerializer,
    SpaceSerializer,
    NavigationEdgeSerializer,
    PortalSerializer,
    VConnSerializer,
    SpatialPlanUploadSerializer,
    SpatialPlanStatusSerializer,
    SpatialPlanApproveSerializer,
    SpatialPlanListSerializer,
    RouteQuerySerializer
)
from .services import PlanService, ApprovalService
from .navigation_facade import NavigationFacade
from .geometry_utils import CustomGeometryField


######## VIEWSETS GEOJSON ########
class CampusViewSet(viewsets.ModelViewSet):
    queryset = Campus.objects.all()
    serializer_class = CampusSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]


class BuildingViewSet(viewsets.ModelViewSet):
    queryset = Building.objects.all()
    serializer_class = BuildingSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()
        campus_id = self.request.query_params.get('campus_id') or self.request.query_params.get('campus')
        if campus_id is not None:
            queryset = queryset.filter(campus_id=campus_id)
        return queryset


class FloorViewSet(viewsets.ModelViewSet):
    queryset = Floor.objects.all()
    serializer_class = FloorSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]


class SpaceViewSet(viewsets.ModelViewSet):
    queryset = Space.objects.all()
    serializer_class = SpaceSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        # La API de navegación representa el modelo aprobado actualmente activo.
        queryset = super().get_queryset().filter(
            floor_version__floor__active_version_id=F('floor_version_id')
        )
        floor_id = self.request.query_params.get('floor_id')
        if floor_id is not None:
            queryset = queryset.filter(floor_version__floor_id=floor_id)
        return queryset


class NavigationEdgeViewSet(viewsets.ModelViewSet):
    queryset = NavigationEdge.objects.all()
    serializer_class = NavigationEdgeSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]


class PortalViewSet(viewsets.ModelViewSet):
    queryset = Portal.objects.select_related('floor_version__floor', 'space_a', 'space_b')
    serializer_class = PortalSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]


class VConnViewSet(viewsets.ModelViewSet):
    queryset = VConn.objects.select_related('space', 'vconn_next')
    serializer_class = VConnSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def create(self, request, *args, **kwargs):
        return Response({'detail': 'Cree los dos extremos mediante /vconns/create-pair/ para preservar la reciprocidad.'},
                        status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'], url_path='create-pair')
    def create_pair(self, request):
        """Atomically create two mutually-referencing endpoints in separate floor frames."""
        try:
            kind = request.data['type']
            if kind not in VConn.VConnType.values:
                raise ValueError('Tipo de VConn no válido.')
            endpoints = request.data['endpoints']
            if len(endpoints) != 2:
                raise ValueError('Se requieren exactamente dos extremos por pareja.')
            spaces = [Space.objects.get(pk=item['space']) for item in endpoints]
            if spaces[0].floor_id == spaces[1].floor_id:
                raise ValueError('Los extremos deben pertenecer a plantas distintas.')
            points = [CustomGeometryField().run_validation(item['geometry']) for item in endpoints]
            if any(not point.intersects(space.geometry) for point, space in zip(points, spaces)):
                raise ValueError('Cada punto VConn debe estar dentro de su espacio asociado.')
            if spaces[0].floor.building_id != spaces[1].floor.building_id:
                raise ValueError('Una conexión vertical debe permanecer dentro del mismo edificio.')
            group_id = UUID(str(request.data['group_id'])) if request.data.get('group_id') else uuid4()
            group_records = VConn.objects.filter(group_id=group_id)
            if group_records.exists():
                if group_records.exclude(type=kind).exists() or group_records.exclude(space__floor_version__floor__building_id=spaces[0].floor.building_id).exists():
                    raise ValueError('El group_id existente pertenece a otro tipo o edificio.')
                floor_ids = {spaces[0].floor_id, spaces[1].floor_id}
                if group_records.filter(space__floor_version__floor_id__in=floor_ids).exists():
                    raise ValueError('Este grupo ya tiene una pareja conectada a una de esas plantas.')
            with transaction.atomic():
                first = VConn.objects.create(group_id=group_id, type=kind, space=spaces[0], geometry=points[0],
                                             floor_version=spaces[0].floor_version,
                                             validation_status=request.data.get('validation_status', 'REQUIRES_REVIEW'))
                second = VConn.objects.create(group_id=group_id, type=kind, space=spaces[1], geometry=points[1],
                                              floor_version=spaces[1].floor_version,
                                              vconn_next=first,
                                              validation_status=request.data.get('validation_status', 'REQUIRES_REVIEW'))
                first.vconn_next = second
                first.save(update_fields=['vconn_next', 'updated_at'])
            return Response(VConnSerializer([first, second], many=True).data, status=status.HTTP_201_CREATED)
        except (KeyError, ValueError, TypeError, Space.DoesNotExist) as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    def update(self, request, *args, **kwargs):
        return Response({'detail': 'Los extremos VConn son inmutables; elimine la pareja y vuelva a crearla.'},
                        status=status.HTTP_405_METHOD_NOT_ALLOWED)

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        endpoint = self.get_object()
        if not endpoint.vconn_next_id:
            return Response({'detail': 'No se puede eliminar una VConn sin pareja recíproca.'},
                            status=status.HTTP_409_CONFLICT)
        counterpart = endpoint.vconn_next
        with transaction.atomic():
            VConn.objects.filter(pk__in=[endpoint.pk, counterpart.pk]).update(vconn_next=None)
            VConn.objects.filter(pk__in=[endpoint.pk, counterpart.pk]).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


##### VIEWSETS / APIVIEWS PIPELINE ########
class SpatialPlanUploadView(generics.CreateAPIView):
    """
    POST /api/plans/upload/
    Recibe la imagen del plano y encola de forma explícita la tarea en Celery.
    Responde HTTP 202 Accepted de inmediato.
    """
    queryset = SpatialPlan.objects.all()
    serializer_class = SpatialPlanUploadSerializer
    parser_classes = (MultiPartParser, FormParser)
    permission_classes = [IsAuthenticatedOrReadOnly]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        spatial_plan = PlanService.upload_and_enqueue_plan(serializer)

        return Response(
            {
                "message": "Plano subido con éxito. Procesamiento iniciado en segundo plano.",
                "plan_id": spatial_plan.id,
                "status": spatial_plan.status,
                "status_url": f"/api/plans/{spatial_plan.id}/status/"
            },
            status=status.HTTP_202_ACCEPTED
        )


class SpatialPlanApproveView(APIView):
    """
    POST /api/plans//approve/
    Convierte el draft_data (o la versión editada) en objetos GIS reales (Space)
    y marca el plano como APPROVED.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        serializer = SpatialPlanApproveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        edited_draft_data = serializer.validated_data.get('edited_draft_data')
        review_notes = serializer.validated_data.get('review_notes', '')

        try:
            plan, created_entities = ApprovalService.approve_plan(
                plan_id=pk,
                edited_draft_data=edited_draft_data,
                reviewed_by=request.user,
                review_notes=review_notes,
            )
            return Response({
                "message": "Plano aprobado y entidades GIS creadas exitosamente.",
                "plan_id": plan.id,
                "status": plan.status,
                "floor_version_id": created_entities['floor_version_id'],
                "created_spaces_count": len(created_entities['space_ids']),
                "space_ids": created_entities['space_ids'],
                "created_portals_count": len(created_entities['portal_ids']),
                "portal_ids": created_entities['portal_ids'],
                "created_navigation_edges_count": len(created_entities['navigation_edge_ids']),
                "navigation_edge_ids": created_entities['navigation_edge_ids'],
            }, status=status.HTTP_200_OK)

        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class SpatialPlanRejectView(APIView):
    """
    POST /api/plans//reject/
    Marca un plano como REJECTED indicando el motivo.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        reason = request.data.get('reason', 'Sin motivo especificado')

        try:
            plan = PlanService.reject_plan(plan_id=pk, reason=reason, reviewed_by=request.user)
            return Response({
                "message": "Plano rechazado.",
                "plan_id": plan.id,
                "status": plan.status,
                "reason": reason
            }, status=status.HTTP_200_OK)

        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class SpatialPlanListView(generics.ListAPIView):
    """
    GET /api/plans/
    Devuelve la lista completa de planos registrados y sus estados actuales.
    """
    queryset = SpatialPlan.objects.filter(deleted_at__isnull=True).order_by('-created_at')
    serializer_class = SpatialPlanListSerializer
    permission_classes = [IsAuthenticated]


class SpatialPlanRetrieveView(generics.RetrieveAPIView):
    """GET /api/plans/<id>/ devuelve el resumen de un plano."""
    queryset = SpatialPlan.objects.all()
    serializer_class = SpatialPlanListSerializer
    permission_classes = [IsAuthenticated]

    def delete(self, request, *args, **kwargs):
        plan = self.get_object()
        plan.mark_as_deleted(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class SpatialPlanStatusView(generics.RetrieveAPIView):
    """
    GET /api/plans//status/
    Endpoint ligero para que el Frontend haga Polling sobre el progreso.
    """
    queryset = SpatialPlan.objects.all()
    serializer_class = SpatialPlanStatusSerializer
    lookup_field = 'pk'
    permission_classes = [IsAuthenticated]


class RouteAPIView(APIView):
    """
    Endpoint REST para el cálculo de itinerarios interiores.
    
    GET /api/route/?start_space_id=1&target_space_id=5&preference=accessible
    """
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get(self, request, *args, **kwargs):
        serializer = RouteQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        validated_data = serializer.validated_data

        try:
            route_data = NavigationFacade.get_route(
                start_space_id=validated_data['start_space_id'],
                target_space_id=validated_data['target_space_id'],
                preference=validated_data.get('preference', 'fastest'),
                building_id=validated_data.get('building_id'),
                floor_id=validated_data.get('floor_id')
            )

            if "error" in route_data and not route_data["path"]:
                return Response(route_data, status=status.HTTP_404_NOT_FOUND)

            return Response(route_data, status=status.HTTP_200_OK)

        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"detail": "Error interno durante el cálculo de la ruta.", "error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
