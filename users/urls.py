from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import AuthViewSet, BillViewSet, TransportOrderViewSet, TruckPaymentViewSet

router = DefaultRouter()
router.register(r"auth", AuthViewSet, basename="auth")
router.register(r"orders", TransportOrderViewSet, basename="orders")
router.register(r"bills", BillViewSet, basename="bills")
router.register(r"truck-payments", TruckPaymentViewSet, basename="truck-payments")

urlpatterns = [
    path("", include(router.urls)),
]