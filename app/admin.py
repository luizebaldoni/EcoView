from django.contrib import admin

from .models import (
	AccessLog, BriseSensorReading, CalendarioRegra, CartaoRFID, FechamentoSemanal,
	GradeHorario, Justificativa, PerfilUsuario, PavimentosSensorReading,
	RegistroPonto, SensorReading,
)


admin.site.register(PerfilUsuario)
admin.site.register(CartaoRFID)
admin.site.register(AccessLog)
admin.site.register(RegistroPonto)
admin.site.register(SensorReading)
admin.site.register(BriseSensorReading)
admin.site.register(PavimentosSensorReading)
admin.site.register(CalendarioRegra)
admin.site.register(GradeHorario)
admin.site.register(Justificativa)


@admin.register(FechamentoSemanal)
class FechamentoSemanalAdmin(admin.ModelAdmin):
	list_display = ('usuario', 'semana_inicio', 'semana_fim', 'trabalhado_segundos', 'meta_segundos', 'saldo_segundos')
	list_filter = ('semana_inicio',)
	search_fields = ('usuario__username', 'usuario__first_name', 'usuario__last_name')
	readonly_fields = ('usuario', 'semana_inicio', 'semana_fim', 'trabalhado_segundos', 'meta_segundos', 'saldo_segundos', 'criado_em')

	def has_add_permission(self, request):
		return False

	def has_change_permission(self, request, obj=None):
		return False

	def has_delete_permission(self, request, obj=None):
		return False
