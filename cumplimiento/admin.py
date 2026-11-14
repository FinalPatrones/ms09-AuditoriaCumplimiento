from django.contrib import admin

from .models import ActividadOperacion, Anomalia, EventoOutbox, ReglaAnomalia, Restriccion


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


@admin.register(Anomalia)
class AnomaliaAdmin(admin.ModelAdmin):
    list_display = ('regla', 'usuario_id', 'detectada_en', 'estado')
    list_filter = ('regla', 'estado')
    readonly_fields = [campo.name for campo in Anomalia._meta.fields]


@admin.register(ReglaAnomalia)
class ReglaAnomaliaAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'activa', 'actualizada_en')


@admin.register(ActividadOperacion)
class ActividadOperacionAdmin(admin.ModelAdmin):
    list_display = ('tipo', 'usuario_id', 'ticker', 'monto', 'ocurrido_en')
    list_filter = ('tipo',)
    readonly_fields = [campo.name for campo in ActividadOperacion._meta.fields]
