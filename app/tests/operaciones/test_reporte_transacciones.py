"""Pruebas del reporte de transacciones y ganancias de la casa (SCRUM-57).

Cubren los criterios de aceptación del lado administrativo: acceso solo para
el Administrador General y el Analista Cambiario, transacciones de todos los
clientes, filtros por fecha, moneda, tipo y estado, ganancia global y por
moneda, descargas en PDF y Excel que respetan los filtros, aviso cuando no
hay registros y la entrada en el menú.
"""

from decimal import Decimal
from io import BytesIO

from django.test import TestCase
from openpyxl import load_workbook
from django.urls import reverse

from main.views import get_menu_sections
from operaciones.models import Transaccion

from .datos_historial import fecha_local
from .datos_reportes import (
    GANANCIA_CAMBIO_PARTE_EUR,
    GANANCIA_CAMBIO_USD_EUR,
    GANANCIA_COMPRA_USD,
    GANANCIA_VENTA_USD,
    TIPO_EXCEL,
    ReportesDatosMixin,
    leer_excel,
)

URL = reverse('reporte_transacciones')
URL_PDF = reverse('exportar_reporte_transacciones', args=['pdf'])
URL_EXCEL = reverse('exportar_reporte_transacciones', args=['excel'])
SIN_RESULTADOS = 'No hay transacciones que coincidan con los filtros'


class BaseReporteTestCase(ReportesDatosMixin, TestCase):
    """Datos comunes: transacciones de dos clientes, con distintos tipos, monedas, estados y fechas."""

    def setUp(self):
        """Crea las transacciones de ejemplo.

        - `cliente_a`: venta de USD pagada (01/09), compra de USD pagada (15/09)
          y cambio USD → EUR pagado (20/09).
        - `cliente_b`: venta de USD pendiente (15/09) y compra de USD cancelada (15/09).

        Ganancia global (solo pagadas): 19.900 + 20.000 + 28.564 = 68.464 Gs.
        """
        super().setUp()
        self.venta_a = self.venta_usd(fecha=fecha_local(2026, 9, 1))
        self.compra_a = self.compra_usd(fecha=fecha_local(2026, 9, 15))
        self.cambio_a = self.cambio_usd_eur(fecha=fecha_local(2026, 9, 20))
        self.pendiente_b = self.venta_usd(
            cliente=self.cliente_b, estado=Transaccion.Estado.PENDIENTE, fecha=fecha_local(2026, 9, 15),
        )
        self.cancelada_b = self.compra_usd(
            cliente=self.cliente_b, estado=Transaccion.Estado.CANCELADA, fecha=fecha_local(2026, 9, 15),
        )
        self.ganancia_total = GANANCIA_VENTA_USD + GANANCIA_COMPRA_USD + GANANCIA_CAMBIO_USD_EUR

    def ver_reporte(self, usuario=None, **filtros):
        """Abre el reporte con los filtros dados (por defecto como Administrador General).

        Args:
            usuario: Usuario con el que se inicia sesión.
            **filtros: Parámetros GET del reporte.

        Returns:
            HttpResponse: La respuesta de la vista.
        """
        self.client.force_login(usuario or self.admin)
        return self.client.get(URL, filtros)

    def ids_listados(self, respuesta):
        """Devuelve los ids de las transacciones de la página del reporte.

        Args:
            respuesta: Respuesta de la vista del reporte.

        Returns:
            set: Ids de las transacciones listadas.
        """
        return {t.pk for t in respuesta.context['page_obj']}


class AccesoReporteTestCase(BaseReporteTestCase):
    """Solo el Administrador General y el Analista Cambiario acceden al reporte (criterio 5 y 6)."""

    def test_administrador_general_accede(self):
        """El Administrador General ve el reporte."""
        self.assertEqual(self.ver_reporte(self.admin).status_code, 200)

    def test_analista_cambiario_accede(self):
        """El Analista Cambiario ve el reporte."""
        respuesta = self.ver_reporte(self.analista)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'operaciones/reporte_transacciones.html')

    def test_cajero_no_accede(self):
        """Un cajero recibe 403."""
        self.assertEqual(self.ver_reporte(self.cajero).status_code, 403)

    def test_cliente_no_accede(self):
        """Un usuario cliente (sin rol administrativo) recibe 403."""
        self.assertEqual(self.ver_reporte(self.usuario_a).status_code, 403)

    def test_anonimo_no_accede(self):
        """Un visitante sin sesión recibe 403."""
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_descargas_restringidas(self):
        """Las descargas del reporte también dan 403 a quien no tiene el rol."""
        self.client.force_login(self.usuario_a)
        self.assertEqual(self.client.get(URL_PDF).status_code, 403)
        self.assertEqual(self.client.get(URL_EXCEL).status_code, 403)

    def test_solo_lectura(self):
        """El reporte no acepta POST (405)."""
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(URL).status_code, 405)


class ContenidoReporteTestCase(BaseReporteTestCase):
    """El reporte lista todas las transacciones con su ganancia (criterios 1, 6 y 7)."""

    def test_lista_transacciones_de_todos_los_clientes(self):
        """Aparecen las transacciones de `cliente_a` y de `cliente_b`."""
        respuesta = self.ver_reporte()
        self.assertEqual(respuesta.context['total'], 5)
        self.assertContains(respuesta, 'Ana Pérez')
        self.assertContains(respuesta, 'Empresa B S.A.')

    def test_ganancia_global_solo_con_concretadas(self):
        """La ganancia global suma solo las tres transacciones pagadas."""
        resumen = self.ver_reporte().context['resumen']
        self.assertEqual(resumen['operaciones'], 3)
        self.assertEqual(resumen['ganancia'], self.ganancia_total)

    def test_ganancia_por_moneda(self):
        """El desglose reparte el cambio: EUR recibe su parte y USD el resto."""
        desglose = {f['moneda']: f for f in self.ver_reporte().context['desglose']}
        self.assertEqual(desglose['EUR']['ganancia'], GANANCIA_CAMBIO_PARTE_EUR)
        self.assertEqual(desglose['USD']['ganancia'], self.ganancia_total - GANANCIA_CAMBIO_PARTE_EUR)

    def test_ganancia_por_transaccion(self):
        """Cada transacción pagada muestra su ganancia; las demás, ninguna."""
        respuesta = self.ver_reporte()
        ganancias = {t.pk: t.ganancia_mostrada for t in respuesta.context['page_obj']}
        self.assertEqual(ganancias[self.venta_a.pk], GANANCIA_VENTA_USD)
        self.assertEqual(ganancias[self.cambio_a.pk], GANANCIA_CAMBIO_USD_EUR)
        self.assertIsNone(ganancias[self.pendiente_b.pk])
        self.assertIsNone(ganancias[self.cancelada_b.pk])
        self.assertContains(respuesta, '19.900')

    def test_columnas_del_reporte(self):
        """La tabla muestra quién operó, el cliente y los montos desde su lado."""
        respuesta = self.ver_reporte()
        for columna in ('Fecha de operación', 'Cliente', 'Operado por', 'Cliente pagó',
                        'Cliente recibió', 'Ganancia (Gs)'):
            self.assertContains(respuesta, columna)

    def test_botones_de_descarga_llevan_los_filtros(self):
        """Los enlaces de descarga conservan los filtros y quitan la página."""
        respuesta = self.ver_reporte(tipo='VENTA', page='1')
        self.assertContains(respuesta, f'{URL_PDF}?tipo=VENTA"')
        self.assertContains(respuesta, f'{URL_EXCEL}?tipo=VENTA"')


class FiltrosReporteTestCase(BaseReporteTestCase):
    """Filtros por fechas, moneda, tipo y estado (criterio 2)."""

    def test_filtro_por_intervalo_de_fechas(self):
        """Del 10/09 al 16/09 solo quedan las tres del día 15."""
        respuesta = self.ver_reporte(fecha_desde='2026-09-10', fecha_hasta='2026-09-16')
        self.assertEqual(
            self.ids_listados(respuesta), {self.compra_a.pk, self.pendiente_b.pk, self.cancelada_b.pk},
        )
        self.assertEqual(respuesta.context['resumen']['ganancia'], GANANCIA_COMPRA_USD)

    def test_filtro_por_moneda(self):
        """Filtrar por EUR trae el cambio USD → EUR (la moneda puede ser la de origen o destino)."""
        respuesta = self.ver_reporte(moneda=str(self.eur.pk))
        self.assertEqual(self.ids_listados(respuesta), {self.cambio_a.pk})

    def test_filtro_por_tipo(self):
        """Filtrar por VENTA trae las dos ventas; la ganancia es solo la de la pagada."""
        respuesta = self.ver_reporte(tipo='VENTA')
        self.assertEqual(self.ids_listados(respuesta), {self.venta_a.pk, self.pendiente_b.pk})
        self.assertEqual(respuesta.context['resumen']['ganancia'], GANANCIA_VENTA_USD)

    def test_filtro_por_estado(self):
        """Filtrar por PENDIENTE trae solo esa y no hay ganancia."""
        respuesta = self.ver_reporte(estado='PENDIENTE')
        self.assertEqual(self.ids_listados(respuesta), {self.pendiente_b.pk})
        self.assertEqual(respuesta.context['resumen'], {'operaciones': 0, 'ganancia': Decimal('0')})
        self.assertEqual(respuesta.context['desglose'], [])
        self.assertContains(respuesta, 'No hay transacciones concretadas')

    def test_sin_resultados_se_informa(self):
        """Si ningún registro coincide se muestra el aviso (criterio 8)."""
        respuesta = self.ver_reporte(fecha_desde='2020-01-01', fecha_hasta='2020-01-31')
        self.assertEqual(respuesta.context['total'], 0)
        self.assertContains(respuesta, SIN_RESULTADOS)


class DescargasReporteTestCase(BaseReporteTestCase):
    """Descargas en PDF y Excel que respetan los filtros (criterios 3 y 4)."""

    def descargar(self, url, **filtros):
        """Descarga un archivo como Administrador General.

        Args:
            url: URL de descarga.
            **filtros: Parámetros GET.

        Returns:
            HttpResponse: La respuesta con el archivo.
        """
        self.client.force_login(self.admin)
        return self.client.get(url, filtros)

    def test_excel_tiene_transacciones_y_ganancias(self):
        """El Excel trae primero la hoja con el detalle y después la de ganancias por moneda."""
        respuesta = self.descargar(URL_EXCEL)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], TIPO_EXCEL)
        self.assertIn('attachment; filename="reporte_transacciones_', respuesta['Content-Disposition'])
        hojas = leer_excel(respuesta)
        self.assertEqual(list(hojas), ['Transacciones', 'Ganancias por moneda'])
        self.assertEqual(load_workbook(BytesIO(respuesta.content)).active.title, 'Transacciones')
        self.assertEqual(len(hojas['Transacciones']['filas']), 5)
        self.assertEqual(hojas['Ganancias por moneda']['pie'][3], self.ganancia_total)
        self.assertEqual(hojas['Transacciones']['pie'][-1], self.ganancia_total)

    def test_excel_respeta_los_filtros(self):
        """Con `tipo=VENTA` el Excel trae solo las ventas y lo indica en el encabezado."""
        hojas = leer_excel(self.descargar(URL_EXCEL, tipo='VENTA'))
        detalle = hojas['Transacciones']
        self.assertIn('Tipo: Venta', detalle['filtros'])
        self.assertEqual(len(detalle['filas']), 2)
        self.assertTrue(all(fila[3] == 'Venta USD' for fila in detalle['filas']))
        self.assertEqual(detalle['pie'][-1], GANANCIA_VENTA_USD)

    def test_excel_montos_como_numeros(self):
        """Los montos y ganancias quedan como números para poder sumarlos en Excel."""
        detalle = leer_excel(self.descargar(URL_EXCEL, tipo='VENTA', estado='PAGADA'))['Transacciones']
        fila = detalle['filas'][0]
        self.assertEqual(fila[5], 100)  # Cliente pagó (USD)
        self.assertEqual(fila[7], 730100)  # Cliente recibió (Gs)
        self.assertEqual(fila[9], GANANCIA_VENTA_USD)  # Ganancia (Gs)

    def test_excel_sin_ganancia_en_no_pagadas(self):
        """Una transacción no pagada lleva «—» en la ganancia."""
        detalle = leer_excel(self.descargar(URL_EXCEL, estado='CANCELADA'))['Transacciones']
        self.assertEqual(detalle['filas'][0][9], '—')

    def test_excel_sin_resultados_lo_informa(self):
        """Sin registros, cada hoja lo indica con un mensaje (criterio 8)."""
        hojas = leer_excel(self.descargar(URL_EXCEL, fecha_desde='2020-01-01', fecha_hasta='2020-01-31'))
        self.assertIn('No hay registros', hojas['Transacciones']['filas'][0][0])
        self.assertIn('No hay transacciones concretadas', hojas['Ganancias por moneda']['filas'][0][0])

    def test_pdf(self):
        """El PDF se descarga como archivo PDF válido."""
        respuesta = self.descargar(URL_PDF, estado='PAGADA')
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], 'application/pdf')
        self.assertIn('.pdf"', respuesta['Content-Disposition'])
        self.assertTrue(respuesta.content.startswith(b'%PDF'))

    def test_formato_invalido(self):
        """Un formato distinto de pdf o excel da 404."""
        self.assertEqual(self.descargar(reverse('exportar_reporte_transacciones', args=['csv'])).status_code, 404)


class MenuReporteTestCase(BaseReporteTestCase):
    """La sección "Transacciones" del menú aparece solo para los roles con permiso."""

    def secciones(self, roles, cliente=None):
        """Devuelve las etiquetas de las secciones del menú para unos roles.

        Args:
            roles: Lista de roles del usuario.
            cliente: Cliente activo (opcional).

        Returns:
            list[str]: Etiquetas de las secciones.
        """
        return [s['label'] for s in get_menu_sections(None, cliente, is_authenticated=True, roles=roles)]

    def test_administrador_y_analista_ven_la_seccion(self):
        """Administrador y Analista ven "Transacciones"; con ambos roles aparece una sola vez."""
        self.assertIn('Transacciones', self.secciones(['Administrador General']))
        self.assertIn('Transacciones', self.secciones(['Analista Cambiario']))
        self.assertEqual(self.secciones(['Administrador General', 'Analista Cambiario']).count('Transacciones'), 1)

    def test_cliente_y_cajero_no_ven_la_seccion(self):
        """Un cliente o un cajero no ven la sección."""
        self.assertNotIn('Transacciones', self.secciones([], cliente=self.cliente_a))
        self.assertNotIn('Transacciones', self.secciones(['Cajero']))

    def test_el_enlace_lleva_al_reporte(self):
        """El ítem del menú apunta al reporte.

        El menú lee los roles del token de Keycloak guardado en la sesión, así
        que se simula ese token como lo deja el inicio de sesión.
        """
        self.client.force_login(self.admin)
        sesion = self.client.session
        sesion['oidc_access_token_payload'] = {'realm_access': {'roles': ['Administrador General']}}
        sesion.save()
        respuesta = self.client.get(URL)
        urls = [item['url'] for s in respuesta.context['menu_sections'] for item in s['items']]
        self.assertIn(URL, urls)
