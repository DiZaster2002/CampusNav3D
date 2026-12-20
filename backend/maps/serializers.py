import os
from rest_framework import serializers
from django.contrib.contenttypes.models import ContentType
from django.conf import settings
from pydantic import ValidationError as PydanticValidationError
from .models import (
    Campus, CampusVersion, Building, BuildingFootprint, Floor, FloorVersion,
    Space, NavigationEdge, Portal, VConn, SpatialPlan,
)
from .geometry_utils import CustomGeometryField
from .schemas import CampusSpatialProposal, FloorSpatialProposal

# Extensiones y tipos MIME autorizados para planos espaciales
ALLOWED_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.pdf', '.dxf', '.geojson', '.json']
ALLOWED_MIME_TYPES = [
    'image/png',
    'image/jpeg',
    'application/pdf',
    'application/json',
    'application/geo+json',
    'image/vnd.dxf',
    'application/dxf',
    'text/plain',
]

# Límite por defecto de 10 MB si no está definido en settings
MAX_FILE_SIZE = getattr(settings, 'FILE_UPLOAD_MAX_MEMORY_SIZE', 10 * 1024 * 1024)


########## SERIALIZADORES ESPACIALES LOCALES (PIXEL) ##########
class LocalFrameSerializer(serializers.ModelSerializer):
    coordinate_system = serializers.SerializerMethodField()

    def get_coordinate_system(self, obj):
        if isinstance(obj, Campus):
            frame = f'campus:{obj.pk}'
        elif isinstance(obj, Building):
            frame = f'campus:{obj.campus_id}'
        elif isinstance(obj, Floor):
            frame = f'floor:{obj.pk}'
        elif isinstance(obj, Space):
            frame = f'floor:{obj.floor_id}'
        elif isinstance(obj, NavigationEdge):
            frame = f'floor:{obj.source_space.floor_id}'
        elif isinstance(obj, Portal):
            frame = f'floor:{obj.floor_id}'
        else:
            frame = f'floor:{obj.space.floor_id}'
        return {'srid': 0, 'unit': 'px', 'origin': 'top_left', 'x_axis': 'right', 'y_axis': 'down', 'frame_id': frame}


class CampusSerializer(LocalFrameSerializer):
    """Serializa Campus con coordenadas locales en píxeles."""
    geometry = serializers.SerializerMethodField()
    active_version = serializers.SerializerMethodField()

    def get_geometry(self, obj):
        return CustomGeometryField().to_representation(obj.geometry)

    def get_active_version(self, obj):
        if not obj.active_version_id:
            return None
        return CampusVersionSerializer(obj.active_version, context=self.context).data

    class Meta:
        model = Campus
        fields = ('id', 'name', 'institution', 'slug', 'created_at', 'updated_at', 'active_version', 'geometry', 'coordinate_system')
        read_only_fields = ('created_at', 'updated_at', 'active_version')


class BuildingSerializer(LocalFrameSerializer):
    """Serializa Building en el contrato espacial local."""
    geometry = serializers.SerializerMethodField()
    campus_version_id = serializers.SerializerMethodField()

    @staticmethod
    def _get_footprint(obj):
        prefetched = getattr(obj, 'api_footprints', None)
        if prefetched is not None:
            return prefetched[0] if prefetched else None
        version_id = obj.campus.active_version_id
        requested_version_id = getattr(obj, '_requested_campus_version_id', version_id)
        if requested_version_id is None:
            return None
        return obj.footprints.filter(campus_version_id=requested_version_id).first()

    def get_geometry(self, obj):
        footprint = self._get_footprint(obj)
        return CustomGeometryField().to_representation(footprint.geometry) if footprint else None

    def get_campus_version_id(self, obj):
        footprint = self._get_footprint(obj)
        return footprint.campus_version_id if footprint else None

    class Meta:
        model = Building
        fields = ('id', 'name', 'code', 'campus', 'created_at', 'updated_at', 'metadata', 'campus_version_id', 'geometry', 'coordinate_system')
        read_only_fields = ('created_at', 'updated_at', 'campus_version_id', 'geometry')


class BuildingFootprintSerializer(serializers.ModelSerializer):
    building_id = serializers.IntegerField(read_only=True)
    building_name = serializers.CharField(source='building.name', read_only=True)
    building_code = serializers.CharField(source='building.code', read_only=True)
    geometry = CustomGeometryField(read_only=True)

    class Meta:
        model = BuildingFootprint
        fields = ('id', 'building_id', 'building_name', 'building_code', 'geometry')
        read_only_fields = fields


class CampusVersionSerializer(serializers.ModelSerializer):
    geometry = CustomGeometryField(read_only=True)
    source_plan = serializers.SerializerMethodField()
    building_footprints = BuildingFootprintSerializer(many=True, read_only=True)
    coordinate_system = serializers.SerializerMethodField()

    class Meta:
        model = CampusVersion
        fields = ('id', 'campus', 'version_number', 'geometry', 'source_plan', 'building_footprints', 'coordinate_system', 'created_at')
        read_only_fields = fields

    def get_source_plan(self, obj):
        plan = obj.source_plan
        if not plan:
            return None
        image_url = plan.image.url if plan.image else None
        request = self.context.get('request')
        if image_url and request:
            image_url = request.build_absolute_uri(image_url)
        return {'id': plan.pk, 'status': plan.status, 'image': image_url}

    def get_coordinate_system(self, obj):
        return {'srid': 0, 'unit': 'px', 'origin': 'top_left', 'x_axis': 'right', 'y_axis': 'down',
                'frame_id': f'campus:{obj.campus_id}'}


class FloorSerializer(LocalFrameSerializer):
    """Serializa Floor en el contrato espacial local."""
    geometry = serializers.SerializerMethodField()
    active_version = serializers.SerializerMethodField()

    def get_geometry(self, obj):
        return CustomGeometryField().to_representation(obj.active_version.geometry) if obj.active_version_id else None

    def get_active_version(self, obj):
        if not obj.active_version_id:
            return None
        return FloorVersionSerializer(obj.active_version, context=self.context).data

    class Meta:
        model = Floor
        fields = ('id', 'level', 'name', 'building', 'created_at', 'updated_at', 'active_version', 'geometry', 'coordinate_system')
        read_only_fields = ('created_at', 'updated_at')


class FloorVersionSerializer(serializers.ModelSerializer):
    """Versión de planta con la imagen que sirvió de base para su geometría."""
    geometry = CustomGeometryField(read_only=True)
    source_plan = serializers.SerializerMethodField()
    coordinate_system = serializers.SerializerMethodField()

    class Meta:
        model = FloorVersion
        fields = ('id', 'floor', 'version_number', 'geometry', 'source_plan', 'coordinate_system', 'created_at')
        read_only_fields = fields

    def get_source_plan(self, obj):
        plan = obj.source_plan
        if not plan:
            return None
        image_url = plan.image.url if plan.image else None
        request = self.context.get('request')
        if image_url and request:
            image_url = request.build_absolute_uri(image_url)
        return {'id': plan.pk, 'status': plan.status, 'image': image_url}

    def get_coordinate_system(self, obj):
        return {'srid': 0, 'unit': 'px', 'origin': 'top_left', 'x_axis': 'right', 'y_axis': 'down',
                'frame_id': f'floor:{obj.floor_id}'}


class SpaceSerializer(LocalFrameSerializer):
    """Serializa las celdas IndoorGML en el contrato espacial local."""
    geometry = CustomGeometryField()
    floor = serializers.IntegerField(source='floor_version.floor_id', read_only=True)
    floor_version = serializers.PrimaryKeyRelatedField(queryset=FloorVersion.objects.all())

    class Meta:
        model = Space
        fields = ('id', 'name', 'space_type', 'floor', 'floor_version', 'metadata', 'created_at', 'updated_at', 'geometry', 'coordinate_system')
        read_only_fields = ('created_at', 'updated_at')

    def validate(self, attrs):
        version = attrs.get('floor_version', getattr(self.instance, 'floor_version', None))
        geometry = attrs.get('geometry', getattr(self.instance, 'geometry', None))
        if version and version.floor.active_version_id != version.pk:
            raise serializers.ValidationError({'floor_version': 'No se pueden crear o modificar espacios de una versión histórica.'})
        if version and geometry and not version.geometry.covers(geometry):
            raise serializers.ValidationError({'geometry': 'El espacio debe quedar dentro de la frontera de su versión de planta.'})
        return attrs

class NavigationEdgeSerializer(LocalFrameSerializer):
    """Serializa las conexiones del grafo en el contrato espacial local."""
    geometry = CustomGeometryField()
    floor_version = serializers.PrimaryKeyRelatedField(queryset=FloorVersion.objects.all())
    class Meta:
        model = NavigationEdge
        fields = ('id', 'name', 'source_space', 'target_space', 'floor_version', 'is_accessible', 'geometry', 'coordinate_system')

    def validate(self, attrs):
        source = attrs.get('source_space', getattr(self.instance, 'source_space', None))
        target = attrs.get('target_space', getattr(self.instance, 'target_space', None))
        version = attrs.get('floor_version', getattr(self.instance, 'floor_version', None))
        geometry = attrs.get('geometry', getattr(self.instance, 'geometry', None))
        if version and version.floor.active_version_id != version.pk:
            raise serializers.ValidationError({'floor_version': 'No se pueden crear o modificar aristas de una versión histórica.'})
        if source and target and source.floor_version_id != target.floor_version_id:
            raise serializers.ValidationError('NavigationEdge solo conecta espacios de la misma versión; use VConn entre plantas.')
        if version and source and source.floor_version_id != version.pk:
            raise serializers.ValidationError({'floor_version': 'La arista y sus espacios deben pertenecer a la misma versión.'})
        if version and geometry and not version.geometry.covers(geometry):
            raise serializers.ValidationError({'geometry': 'La arista debe quedar dentro de la frontera de su versión de planta.'})
        return attrs


class PortalSerializer(LocalFrameSerializer):
    geometry = CustomGeometryField()
    class Meta:
        model = Portal
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')

    def validate(self, attrs):
        instance = self.instance
        version = attrs.get('floor_version', getattr(instance, 'floor_version', None))
        a = attrs.get('space_a', getattr(instance, 'space_a', None))
        b = attrs.get('space_b', getattr(instance, 'space_b', None))
        if version and a and b and (a.floor_version_id != version.pk or b.floor_version_id != version.pk or a.pk == b.pk):
            raise serializers.ValidationError('Portal requiere dos espacios distintos de su misma versión de planta.')
        point = attrs.get('geometry', getattr(instance, 'geometry', None))
        if version and version.floor.active_version_id != version.pk:
            raise serializers.ValidationError({'floor_version': 'No se pueden crear o modificar portales de una versión histórica.'})
        if point and a and b and (not point.intersects(a.geometry) or not point.intersects(b.geometry)):
            raise serializers.ValidationError({'geometry': 'El punto debe tocar ambos espacios conectados.'})
        if point and version and not version.geometry.covers(point):
            raise serializers.ValidationError({'geometry': 'El portal debe quedar dentro de la frontera de su versión de planta.'})
        return attrs


class VConnSerializer(LocalFrameSerializer):
    geometry = CustomGeometryField()
    class Meta:
        model = VConn
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')

    def validate(self, attrs):
        current = self.instance
        next_vconn = attrs.get('vconn_next', getattr(current, 'vconn_next', None))
        space = attrs.get('space', getattr(current, 'space', None))
        version = attrs.get('floor_version', getattr(current, 'floor_version', None))
        group_id = attrs.get('group_id', getattr(current, 'group_id', None))
        kind = attrs.get('type', getattr(current, 'type', None))
        if version and version.floor.active_version_id != version.pk:
            raise serializers.ValidationError({'floor_version': 'No se pueden crear o modificar conexiones de una versión histórica.'})
        if next_vconn and space:
            if current and next_vconn.vconn_next_id != current.pk:
                raise serializers.ValidationError({'vconn_next': 'La referencia debe ser recíproca.'})
            if next_vconn.space.floor_id == space.floor_id or next_vconn.group_id != group_id or next_vconn.type != kind:
                raise serializers.ValidationError('El par debe compartir grupo/tipo y conectar plantas distintas.')
        if space and version and space.floor_version_id != version.pk:
            raise serializers.ValidationError({'floor_version': 'VConn y su espacio deben pertenecer a la misma versión.'})
        point = attrs.get('geometry', getattr(current, 'geometry', None))
        if point and space and not point.intersects(space.geometry):
            raise serializers.ValidationError({'geometry': 'El punto debe estar dentro de su espacio asociado.'})
        if point and version and not version.geometry.covers(point):
            raise serializers.ValidationError({'geometry': 'El punto debe quedar dentro de la frontera de su versión de planta.'})
        return attrs


########### SERIALIZADORES PIPELINE ##########
class SpatialPlanUploadSerializer(serializers.ModelSerializer):
    """Serializador para la carga inicial de un plano espacial."""
    
    # Permitir al cliente especificar el tipo de entidad objetivo (campus, building, floor)
    model_type = serializers.CharField(write_only=True, help_text="Nombre del modelo objetivo (ej: 'campus', 'building', 'floor')")
    target_id = serializers.IntegerField(write_only=True, help_text="ID del objeto objetivo")
    ai_provider = serializers.CharField(write_only=True, default='mock', required=False)

    class Meta:
        model = SpatialPlan
        fields = ['id', 'image', 'model_type', 'target_id', 'ai_provider', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate_image(self, value):
        """
        Validaciones de seguridad a nivel de campo: tamaño, extensión,
        tipo MIME e inspección de contenido (scripts o ejecutables).
        """
        # 1. Validación de Tamaño Máximo
        if value.size > MAX_FILE_SIZE:
            max_mb = MAX_FILE_SIZE / (1024 * 1024)
            raise serializers.ValidationError(
                f"El archivo supera el tamaño máximo permitido de {max_mb:.1f} MB."
            )

        # 2. Validación de Extensión
        ext = os.path.splitext(value.name)[1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise serializers.ValidationError(
                f"Extensión '{ext}' no permitida. Formatos aceptados: {', '.join(ALLOWED_EXTENSIONS)}"
            )

        # 3. Validación de Tipo MIME (si el cliente lo proporciona)
        content_type = getattr(value, 'content_type', '').lower()
        if content_type and content_type not in ALLOWED_MIME_TYPES:
            raise serializers.ValidationError(
                f"Tipo de contenido '{content_type}' no válido para un plano espacial."
            )

        # 4. Inspección de Cabecera contra Scripts Disfrazados (RCE Prevention)
        file_head = value.read(1024)
        value.seek(0)  # Restaurar siempre el puntero de lectura para usos posteriores

        danger_patterns = [
            b'<?php', b'<script', b'#!/bin/', b'#!/usr/bin',
            b'eval(', b'system(', b'passthru(', b'exec('
        ]
        
        head_lower = file_head.lower()
        if any(pattern in head_lower for pattern in danger_patterns):
            raise serializers.ValidationError(
                "El archivo contiene firmas o código ejecutable no permitido."
            )

        return value

    def validate(self, attrs):
        model_name = attrs.get('model_type').lower()
        target_id = attrs.get('target_id')

        try:
            content_type = ContentType.objects.get(app_label='maps', model=model_name)
        except ContentType.DoesNotExist:
            raise serializers.ValidationError({"model_type": f"El modelo '{model_name}' no es válido en la app maps."})

        # Verificar que el objeto destino realmente exista
        model_class = content_type.model_class()
        if not model_class.objects.filter(id=target_id).exists():
            raise serializers.ValidationError({"target_id": f"No existe un {model_name} con ID {target_id}."})

        attrs['content_type'] = content_type
        return attrs

    def create(self, validated_data):
        # Limpiar campos extra que no pertenecen directamente al modelo SpatialPlan
        validated_data.pop('model_type')
        validated_data.pop('target_id')
        validated_data.pop('ai_provider', None)
        
        return SpatialPlan.objects.create(**validated_data)

class SpatialPlanApproveSerializer(serializers.Serializer):
    """Serializador para aprobar una propuesta espacial completa y revisada."""
    edited_draft_data = serializers.JSONField(
        required=False,
        help_text="Instantánea completa editada: frontera, espacios, portales y aristas. Las VConn se crean manualmente."
    )
    review_notes = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_edited_draft_data(self, value):
        try:
            if self.context.get('target_type') == 'campus':
                return CampusSpatialProposal.model_validate(value).model_dump(mode='json')
            return FloorSpatialProposal.model_validate(value).model_dump(mode='json')
        except PydanticValidationError as exc:
            raise serializers.ValidationError(str(exc)) from exc

class SpatialPlanTargetFieldsSerializer(serializers.ModelSerializer):
    """Expone el objeto genérico asociado al plano y, si es Floor, sus datos identificativos."""
    target_type = serializers.CharField(source='content_type.model', read_only=True)
    target_id = serializers.IntegerField(source='object_id', read_only=True)
    floor_id = serializers.SerializerMethodField()
    floor_name = serializers.SerializerMethodField()
    campus_id = serializers.SerializerMethodField()
    campus_name = serializers.SerializerMethodField()

    @staticmethod
    def _get_floor(obj):
        target = obj.spatial_object
        return target if isinstance(target, Floor) else None

    def get_floor_id(self, obj):
        floor = self._get_floor(obj)
        return floor.pk if floor else None

    def get_floor_name(self, obj):
        floor = self._get_floor(obj)
        return floor.name if floor else None

    @staticmethod
    def _get_campus(obj):
        target = obj.spatial_object
        return target if isinstance(target, Campus) else None

    def get_campus_id(self, obj):
        campus = self._get_campus(obj)
        return campus.pk if campus else None

    def get_campus_name(self, obj):
        campus = self._get_campus(obj)
        return campus.name if campus else None


class SpatialPlanListSerializer(SpatialPlanTargetFieldsSerializer):
    """Serializador resumido para listar todos los planos registrados."""
    class Meta:
        model = SpatialPlan
        fields = [
            'id', 'target_type', 'target_id', 'floor_id', 'floor_name', 'campus_id', 'campus_name',
            'status', 'file_hash', 'error_log', 'reviewed_by', 'reviewed_at',
            'review_notes', 'deleted_at', 'deleted_by', 'created_at', 'updated_at',
        ]


class SpatialPlanStatusSerializer(SpatialPlanTargetFieldsSerializer):
    """Serializador de lectura para el polling de estado y resultados."""
    
    class Meta:
        model = SpatialPlan
        fields = [
            'id', 
            'target_type',
            'target_id',
            'floor_id',
            'floor_name',
            'campus_id',
            'campus_name',
            'status', 
            'image',
            'file_hash', 
            'intermediate_proposal', 
            'ai_metadata', 
            'error_log', 
            'reviewed_by',
            'reviewed_at',
            'review_notes',
            'deleted_at',
            'deleted_by',
            'created_at',
            'updated_at'
        ]

class RouteQuerySerializer(serializers.Serializer):
    """
    Validador de parámetros de consulta GET para peticiones de navegación.
    """
    start_space_id = serializers.IntegerField(required=True, min_value=1)
    target_space_id = serializers.IntegerField(required=True, min_value=1)
    preference = serializers.ChoiceField(
        choices=['fastest', 'accessible'], 
        default='fastest', 
        required=False
    )
    building_id = serializers.IntegerField(required=False, allow_null=True)
    floor_id = serializers.IntegerField(required=False, allow_null=True)
