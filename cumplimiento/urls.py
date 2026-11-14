from django.urls import path

from . import views, vistas_anomalias

urlpatterns = [
    path('usuarios/<uuid:usuario_id>/restriccion', views.restriccion),
    path('usuarios/<uuid:usuario_id>/restringir', views.restringir),
    path('usuarios/<uuid:usuario_id>/levantar-restriccion', views.levantar_restriccion),
    path('alertas', vistas_anomalias.alertas),
    path('alertas/<uuid:anomalia_id>', vistas_anomalias.alerta),
]
