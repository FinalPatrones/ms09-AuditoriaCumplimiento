from django.urls import path

from . import views, vistas_anomalias, vistas_casos

urlpatterns = [
    path('usuarios/<uuid:usuario_id>/restriccion', views.restriccion),
    path('usuarios/<uuid:usuario_id>/restringir', views.restringir),
    path('usuarios/<uuid:usuario_id>/levantar-restriccion', views.levantar_restriccion),
    path('alertas', vistas_anomalias.alertas),
    path('alertas/<uuid:anomalia_id>', vistas_anomalias.alerta),
    path('casos-fraude', vistas_casos.lista_casos),
    path('casos-fraude/<uuid:caso_id>', vistas_casos.caso),
    path('casos-fraude/<uuid:caso_id>/acciones', vistas_casos.acciones),
    path('usuarios/<uuid:usuario_id>/fraude', vistas_casos.fraude_usuario),
]
