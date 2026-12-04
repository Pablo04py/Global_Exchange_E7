"""Rutas de la aplicación operaciones (monedas, tasas, simulador e historial)."""

from django.urls import path
from . import views, views_caja, views_reportes

urlpatterns = [
    path('', views.lista_monedas, name='lista_monedas'),
    path('crear/', views.crear_moneda, name='crear_moneda'),
    path('<uuid:moneda_id>/editar/', views.editar_moneda, name='editar_moneda'),
    path('tasas/', views.lista_tasas, name='lista_tasas'),
    path('tasas/crear/', views.crear_tasa, name='crear_tasa'),
    path('tasas/crear/<uuid:moneda_id>/', views.crear_tasa, name='crear_tasa_con_moneda'),
    path('simulador/', views.simular, name='simulador'),
    path('historial/', views.historial_transacciones, name='historial_transacciones'),
    # Reportes de transacciones y ganancias (SCRUM-57); formato: pdf o excel
    path('historial/exportar/<str:formato>/', views_reportes.exportar_historial, name='exportar_historial'),
    path('reportes/transacciones/', views_reportes.reporte_transacciones, name='reporte_transacciones'),
    path(
        'reportes/transacciones/exportar/<str:formato>/',
        views_reportes.exportar_reporte_transacciones,
        name='exportar_reporte_transacciones',
    ),
    path('operar/', views.operar, name='operar'),
    path('operar/<uuid:transaccion_id>/', views.detalle_transaccion, name='detalle_transaccion'),
    path('operar/<uuid:transaccion_id>/pagar/stripe/',views.iniciar_pago_stripe,name='iniciar_pago_stripe'),
    path('pagos/stripe/webhook/', views.stripe_webhook, name='stripe_webhook'),
    path('operar/<uuid:transaccion_id>/pago/estado/', views.estado_pago_stripe, name='estado_pago_stripe'),
    path('operar/<uuid:transaccion_id>/pagar/sipap/', views.confirmar_pago_sipap, name='confirmar_pago_sipap'),
    path('operar/<uuid:transaccion_id>/pagar/efectivo/', views.confirmar_pago_efectivo, name='confirmar_pago_efectivo'),  # Caja (operaciones presenciales del cajero)
    path('caja/', views_caja.buscar_cliente_caja, name='caja_buscar_cliente'),
    path('caja/historial/', views_caja.historial_caja_dia, name='caja_historial_dia'),
    path('caja/ticket/<uuid:transaccion_id>/', views_caja.ticket_caja, name='caja_ticket'),
    path('caja/saldo/', views_caja.saldo_caja, name='caja_saldo'),
    path('caja/<uuid:cliente_id>/operar/', views_caja.operar_en_caja_view, name='caja_operar'),

]