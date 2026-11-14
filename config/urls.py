"""Rutas de ms09. inf01 publica /api/auditoria/* → /auditoria/* y
/api/cumplimiento/* → /cumplimiento/* (con JWT)."""
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path

from cumplimiento import vistas_anomalias


def salud(request):
    return JsonResponse({'servicio': 'ms09', 'estado': 'ok'})


urlpatterns = [
    path('salud', salud),
    path('auditoria/', include('auditoria.urls')),
    path('cumplimiento/', include('cumplimiento.urls')),
    # Antes del admin de Django: inf01 publica /api/admin/reglas-anomalia → /admin/reglas-anomalia.
    path('admin/reglas-anomalia', vistas_anomalias.lista_reglas),
    path('admin/reglas-anomalia/<str:codigo>', vistas_anomalias.detalle_regla),
    path('admin/', admin.site.urls),
]
