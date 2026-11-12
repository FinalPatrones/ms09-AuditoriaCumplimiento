from django.urls import path

from . import views

urlpatterns = [
    path('usuarios/<uuid:usuario_id>/restriccion', views.restriccion),
    path('usuarios/<uuid:usuario_id>/restringir', views.restringir),
    path('usuarios/<uuid:usuario_id>/levantar-restriccion', views.levantar_restriccion),
]
