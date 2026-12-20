from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework.authtoken.views import obtain_auth_token
from .views import (
    CampusViewSet,
    BuildingViewSet,
    FloorViewSet,
    FloorVersionListView,
    FloorVersionDetailView,
    CampusVersionListView,
    CampusVersionDetailView,
    SpaceViewSet,
    NavigationEdgeViewSet,
    PortalViewSet,
    VConnViewSet,
    SpatialPlanUploadView,
    SpatialPlanStatusView,
    SpatialPlanApproveView,
    SpatialPlanRejectView,
    SpatialPlanListView,
    SpatialPlanRetrieveView,
    RouteAPIView
)

router = DefaultRouter()
router.register(r'campuses', CampusViewSet)
router.register(r'buildings', BuildingViewSet)
router.register(r'floors', FloorViewSet)
router.register(r'spaces', SpaceViewSet)
router.register(r'edges', NavigationEdgeViewSet)
router.register(r'portals', PortalViewSet)
router.register(r'vconns', VConnViewSet)

urlpatterns = [
    path('', include(router.urls)),
    path('login/', obtain_auth_token, name='api-token-auth'),
    path('plans/', SpatialPlanListView.as_view(), name='spatialplan-list'),
    path('plans/<int:pk>/', SpatialPlanRetrieveView.as_view(), name='spatialplan-detail'),
    path('plans/upload/', SpatialPlanUploadView.as_view(), name='plan-upload'),
    path('plans/<int:pk>/status/', SpatialPlanStatusView.as_view(), name='plan-status'),
    path('plans/<int:pk>/approve/', SpatialPlanApproveView.as_view(), name='plan-approve'), 
    path('plans/<int:pk>/reject/', SpatialPlanRejectView.as_view(), name='plan-reject'),  
    path('route/', RouteAPIView.as_view(), name='navigation-route'),
    path('floors/<int:floor_pk>/versions/', FloorVersionListView.as_view(), name='floor-version-list'),
    path('floors/<int:floor_pk>/versions/<int:version_pk>/', FloorVersionDetailView.as_view(), name='floor-version-detail'),
    path('campuses/<int:campus_pk>/versions/', CampusVersionListView.as_view(), name='campus-version-list'),
    path('campuses/<int:campus_pk>/versions/<int:version_pk>/', CampusVersionDetailView.as_view(), name='campus-version-detail'),
]
