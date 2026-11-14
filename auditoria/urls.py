from django.urls import path

from . import views

urlpatterns = [
    path('eventos', views.eventos),
    path('ordenes/<uuid:orden_id>/traza', views.traza_orden),
    path('cadena/verificacion', views.verificacion),
]
