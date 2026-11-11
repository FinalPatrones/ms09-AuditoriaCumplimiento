"""Rutas de ms09. inf01 publica /api/auditoria/* → /auditoria/* (con JWT)."""
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path


def salud(request):
    return JsonResponse({'servicio': 'ms09', 'estado': 'ok'})


urlpatterns = [
    path('salud', salud),
    path('auditoria/', include('auditoria.urls')),
    path('admin/', admin.site.urls),
]
