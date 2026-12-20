from rest_framework import viewsets, status, generics
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.decorators import action
from django.db import transaction
from django.db.models import F, Prefetch
from django.shortcuts import get_object_or_404
from uuid import UUID, uuid4

from .models import (
    Campus, CampusVersion, Building, BuildingFootprint, Floor, FloorVersion,
    Space, NavigationEdge, Portal, VConn, SpatialPlan,
)
from .serializers import (
    CampusSerializer,
    CampusVersionSerializer,
    BuildingSerializer,
    FloorSerializer,
    FloorVersionSerializer,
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
from .services import PlanService, ApprovalService, CampusApprovalService
from .navigation_facade import NavigationFacade
from .geometry_utils import CustomGeometryField


######## VIEWSETS GEOJSON ########
class CampusViewSet(viewsets.ModelViewSet):
    queryset = Campus.objects.select_related('active_version__source_plan').prefetch_related(
        Prefetch('active_version__building_footprints', queryset=BuildingFootprint.objects.select_related('building'))
    )
    serializer_class = CampusSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]


class BuildingViewSet(viewsets.ModelViewSet):
    queryset = Building.objects.select_related('campus', 'campus__active_version')
    serializer_class = BuildingSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()
        campus_id = self.request.query_params.get('campus_id') or self.request.query_params.get('campus')
        version_id = self.request.query_params.get('campus_version_id')
        if version_id is not None:
            try:
                version_id = int(version_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError({'campus_version_id': 'Debe ser un identificador numérico.'}) from exc
            version = CampusVersion.objects.filter(pk=version_id).first()
            if version is None:
                raise NotFound('No existe la versión de campus solicitada.')
            if campus_id is not None and str(campus_id) != str(version.campus_id):
                raise ValidationError({'campus_version_id': 'La versión no pertenece al campus indicado.'})
            return queryset.filter(
                campus_id=version.campus_id,
                footprints__campus_version_id=version_id,
            ).distinct().prefetch_related(Prefetch(
                'footprints',
                queryset=BuildingFootprint.objects.filter(campus_version_id=version_id),
                to_attr='api_footprints',
            ))

        queryset = queryset.filter(
            footprints__campus_version_id=F('campus__active_version_id'),
        ).distinct()
        if campus_id is not None:
            queryset = queryset.filter(campus_id=campus_id)
        active_version_ids = CampusVersion.objects.filter(active_for_campuses__isnull=False).values('pk')
        return queryset.prefetch_related(Prefetch(
            'footprints',
            queryset=BuildingFootprint.objects.filter(campus_version_id__in=active_version_ids),
            to_attr='api_footprints',
        ))


class FloorViewSet(viewsets.ModelViewSet):
    queryset = Floor.objects.select_related('active_version__source_plan')
    serializer_class = FloorSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]


class FloorVersionListView(generics.ListAPIView):
    """GET /floors/{floor_id}/versions/ devuelve el historial de una planta."""
    serializer_class = FloorVersionSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        if not Floor.objects.filter(pk=self.kwargs['floor_pk']).exists():
            raise NotFound('No existe la planta solicitada.')
        return FloorVersion.objects.filter(floor_id=self.kwargs['floor_pk']).select_related('floor', 'source_plan')


class FloorVersionDetailView(generics.RetrieveAPIView):
    """GET /floors/{floor_id}/versions/{version_id}/ consulta una versión histórica o activa."""
    serializer_class = FloorVersionSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]
    lookup_url_kwarg = 'version_pk'

    def get_queryset(self):
        return FloorVersion.objects.filter(floor_id=self.kwargs['floor_pk']).select_related('floor', 'source_plan')


class CampusVersionListView(generics.ListAPIView):
    """GET /campuses/{campus_id}/versions/ devuelve el historial y sus huellas."""
    serializer_class = CampusVersionSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        if not Campus.objects.filter(pk=self.kwargs['campus_pk']).exists():
            raise NotFound('No existe el campus solicitado.')
        return CampusVersion.objects.filter(campus_id=self.kwargs['campus_pk']).select_related(
            'campus', 'source_plan',
        ).prefetch_related('building_footprints__building')


class CampusVersionDetailView(generics.RetrieveAPIView):
    """GET /campuses/{campus_id}/versions/{version_id}/ consulta una versión concreta."""
    serializer_class = CampusVersionSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]
    lookup_url_kwarg = 'version_pk'

    def get_queryset(self):
        return CampusVersion.objects.filter(campus_id=self.kwargs['campus_pk']).select_related(
            'campus', 'source_plan',
        ).prefetch_related('building_footprints__building')


class FloorVersionQueryMixin:
    """Por defecto limita la respuesta a versiones activas; acepta un ID histórico explícito para lectura."""
    def filter_floor_versions(self, queryset):
        version_id = self.request.query_params.get('floor_version_id')
        floor_id = self.request.query_params.get('floor_id')
        if version_id is not None:
            try:
                version_id = int(version_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError({'floor_version_id': 'Debe ser un identificador numérico.'}) from exc
            version = FloorVersion.objects.filter(pk=version_id).first()
            if version is None:
                raise NotFound('No existe la versión de planta solicitada.')
            if floor_id is not None and str(version.floor_id) != str(floor_id):
                raise ValidationError({'floor_version_id': 'La versión no pertenece a la planta indicada.'})
            return queryset.filter(floor_version_id=version_id)

        queryset = queryset.filter(floor_version__floor__active_version_id=F('floor_version_id'))
        if floor_id is not None:
            queryset = queryset.filter(floor_version__floor_id=floor_id)
        return queryset

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            version_id = request.query_params.get('floor_version_id')
            if version_id is not None:
                try:
                    version_id = int(version_id)
                except (TypeError, ValueError) as exc:
                    raise ValidationError({'floor_version_id': 'Debe ser un identificador numérico.'}) from exc
                version = FloorVersion.objects.filter(pk=version_id).first()
                if version is None:
                    raise NotFound('No existe la versión de planta solicitada.')
                if version.floor.active_version_id != version.pk:
                    raise ValidationError({'floor_version_id': 'Las versiones históricas solo se pueden consultar.'})


class SpaceViewSet(FloorVersionQueryMixin, viewsets.ModelViewSet):
    queryset = Space.objects.all()
    serializer_class = SpaceSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        return self.filter_floor_versions(super().get_queryset())


class NavigationEdgeViewSet(FloorVersionQueryMixin, viewsets.ModelViewSet):
    queryset = NavigationEdge.objects.select_related('floor_version__floor', 'source_space', 'target_space')
    serializer_class = NavigationEdgeSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        return self.filter_floor_versions(super().get_queryset())


class PortalViewSet(FloorVersionQueryMixin, viewsets.ModelViewSet):
    queryset = Portal.objects.select_related('floor_version__floor', 'space_a', 'space_b')
    serializer_class = PortalSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        return self.filter_floor_versions(super().get_queryset())


class VConnViewSet(FloorVersionQueryMixin, viewsets.ModelViewSet):
    queryset = VConn.objects.select_related('space', 'vconn_next')
    serializer_class = VConnSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()
        version_id = self.request.query_params.get('floor_version_id')
        if version_id is None:
            queryset = queryset.filter(
                floor_version__floor__active_version_id=F('floor_version_id'),
                vconn_next__floor_version__floor__active_version_id=F('vconn_next__floor_version_id'),
                vconn_next__isnull=False,
            )
        return self.filter_floor_versions(queryset)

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
            if any(space.floor.active_version_id != space.floor_version_id for space in spaces):
                raise ValueError('Solo se pueden crear conexiones en versiones activas.')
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
        spatial_plan = get_object_or_404(SpatialPlan.objects.select_related('content_type'), pk=pk)
        target_type = spatial_plan.content_type.model
        serializer = SpatialPlanApproveSerializer(
            data=request.data,
            context={'target_type': target_type},
        )
        serializer.is_valid(raise_exception=True)

        edited_draft_data = serializer.validated_data.get('edited_draft_data')
        review_notes = serializer.validated_data.get('review_notes', '')

        try:
            service = CampusApprovalService if target_type == 'campus' else ApprovalService
            plan, created_entities = service.approve_plan(
                plan_id=pk, edited_draft_data=edited_draft_data,
                reviewed_by=request.user, review_notes=review_notes,
            )
            if target_type == 'campus':
                return Response({
                    'message': 'Plano de campus aprobado y huellas de edificios creadas.',
                    'plan_id': plan.id,
                    'status': plan.status,
                    'campus_id': created_entities['campus_id'],
                    'campus_version_id': created_entities['campus_version_id'],
                    'created_building_footprints_count': len(created_entities['building_footprint_ids']),
                    'building_footprint_ids': created_entities['building_footprint_ids'],
                }, status=status.HTTP_200_OK)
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
        PlanService.soft_delete_plan(plan.pk, request.user)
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
