from django.urls import path

from cumplimiento import vistas_reportes

from . import views

urlpatterns = [
    path('eventos', views.eventos),
    path('ordenes/<uuid:orden_id>/traza', views.traza_orden),
    path('cadena/verificacion', views.verificacion),
    path('usuarios/<uuid:usuario_id>/actividad', vistas_reportes.actividad_usuario),
    path('reportes', vistas_reportes.lista_reportes),
    path('reportes/<uuid:reporte_id>', vistas_reportes.reporte),
]
