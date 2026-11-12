from django.contrib import admin

from .models import EventoOutbox, Restriccion


@admin.register(Restriccion)
class RestriccionAdmin(admin.ModelAdmin):
    list_display = ('usuario_id', 'origen', 'horas', 'restringida_en', 'vence_en', 'levantada_en')
    list_filter = ('origen',)
    readonly_fields = [campo.name for campo in Restriccion._meta.fields]


@admin.register(EventoOutbox)
class EventoOutboxAdmin(admin.ModelAdmin):
    list_display = ('tipo', 'event_id', 'creado_en', 'publicado_en')
    list_filter = ('tipo',)
    readonly_fields = ('event_id', 'tipo', 'payload', 'creado_en', 'publicado_en')
