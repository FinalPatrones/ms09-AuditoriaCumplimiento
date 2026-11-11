from django.urls import path

from . import views

urlpatterns = [
    path('eventos', views.eventos),
    path('cadena/verificacion', views.verificacion),
]
