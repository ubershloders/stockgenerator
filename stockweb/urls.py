from django.urls import path

from . import views

urlpatterns = [
    path("", views.index),
    path("healthz", views.healthz),
    path("api/health", views.api_health),
    path("api/batches", views.api_create_batch),
    path("api/batches/<uuid:batch_id>", views.api_batch),
    path("api/batches/<uuid:batch_id>/cancel", views.api_cancel),
    path("batches/<uuid:batch_id>/items/<int:item_id>/image", views.item_image),
    path("batches/<uuid:batch_id>/<str:kind>.csv", views.csv_download),
]
