"""Pruebas de la descarga del historial del cliente en PDF y Excel (SCRUM-57).

El usuario solo descarga las transacciones del cliente seleccionado
(criterio 5), con los mismos filtros que tiene aplicados en la pantalla del
historial (criterio 4).
"""

from django.test import TestCase
from django.urls import reverse

from clientes.models import UsuarioCliente
from operaciones.models import Transaccion

from .datos_historial import Usuario
from .datos_reportes import TIPO_EXCEL, ReportesDatosMixin, leer_excel

URL_HISTORIAL = reverse('historial_transacciones')
URL_PDF = reverse('exportar_historial', args=['pdf'])
URL_EXCEL = reverse('exportar_historial', args=['excel'])


class ExportarHistorialTestCase(ReportesDatosMixin, TestCase):
    """Descarga del historial del cliente activo."""

    def setUp(self):
        """Crea una venta y una compra de `cliente_a` y una venta de `cliente_b`."""
        super().setUp()
        self.venta_a = self.venta_usd()
        self.compra_a = self.compra_usd()
        self.venta_b = self.venta_usd(cliente=self.cliente_b)

    def descargar_excel(self, usuario=None, **filtros):
        """Descarga el historial en Excel y devuelve su única hoja.

        Args:
            usuario: Usuario con el que se inicia sesión (por defecto `usuario_a`).
            **filtros: Parámetros GET del historial.

        Returns:
            dict: La hoja leída con `leer_excel`.
        """
        self.client.force_login(usuario or self.usuario_a)
        respuesta = self.client.get(URL_EXCEL, filtros)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], TIPO_EXCEL)
        return leer_excel(respuesta)['Transacciones']

    def test_anonimo_va_al_login(self):
        """Sin sesión, la descarga redirige al login."""
        respuesta = self.client.get(URL_EXCEL)
        self.assertEqual(respuesta.status_code, 302)
        self.assertNotIn('Content-Disposition', respuesta)

    def test_solo_exporta_el_cliente_activo(self):
        """`usuario_a` descarga sus dos transacciones y ninguna de `cliente_b`."""
        hoja = self.descargar_excel()
        self.assertIn('Ana Pérez', hoja['titulo'])
        self.assertEqual(len(hoja['filas']), 2)

    def test_exporta_el_cliente_seleccionado(self):
        """Con dos clientes asociados, se exporta solo el seleccionado en la sesión."""
        UsuarioCliente.objects.create(usuario=self.usuario_a, cliente=self.cliente_b)
        self.client.force_login(self.usuario_a)
        sesion = self.client.session
        sesion['ge_active_client'] = str(self.cliente_b.pk)
        sesion.save()
        hoja = leer_excel(self.client.get(URL_EXCEL))['Transacciones']
        self.assertIn('Empresa B S.A.', hoja['titulo'])
        self.assertEqual(len(hoja['filas']), 1)

    def test_respeta_los_filtros(self):
        """Con `tipo=VENTA` solo se exporta la venta, y el filtro figura en el archivo."""
        hoja = self.descargar_excel(tipo='VENTA')
        self.assertIn('Tipo: Venta', hoja['filtros'])
        self.assertEqual(len(hoja['filas']), 1)
        self.assertEqual(hoja['filas'][0][1], 'Venta USD')

    def test_columnas_del_historial(self):
        """El archivo trae las mismas columnas que el historial en pantalla."""
        encabezado = self.descargar_excel()['encabezado']
        for columna in ('Fecha y hora', 'Operación', 'Medio de pago', 'Monto pagado', 'Monto recibido',
                        'Operado por', 'Cajero', 'Estado', 'Factura', 'Dispositivo'):
            self.assertIn(columna, encabezado)

    def test_sin_resultados_lo_informa(self):
        """Si ningún registro coincide, el archivo lo indica (criterio 8)."""
        hoja = self.descargar_excel(estado=Transaccion.Estado.CANCELADA)
        self.assertIn('No hay registros', hoja['filas'][0][0])

    def test_pdf(self):
        """El PDF se descarga como archivo PDF válido."""
        self.client.force_login(self.usuario_a)
        respuesta = self.client.get(URL_PDF)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], 'application/pdf')
        self.assertTrue(respuesta.content.startswith(b'%PDF'))

    def test_formato_invalido(self):
        """Un formato distinto de pdf o excel da 404."""
        self.client.force_login(self.usuario_a)
        self.assertEqual(self.client.get(reverse('exportar_historial', args=['csv'])).status_code, 404)

    def test_usuario_sin_cliente_redirige(self):
        """Un usuario sin cliente asociado es enviado a registrarse como cliente."""
        sin_cliente = Usuario.objects.create_user(username='sin_cliente', password='password123')
        self.client.force_login(sin_cliente)
        self.assertRedirects(
            self.client.get(URL_EXCEL), reverse('convertirse_en_cliente'), fetch_redirect_response=False,
        )

    def test_historial_muestra_botones_con_los_filtros(self):
        """El historial ofrece las dos descargas con los filtros actuales y sin la página."""
        self.client.force_login(self.usuario_a)
        respuesta = self.client.get(URL_HISTORIAL, {'tipo': 'VENTA', 'page': '1'})
        self.assertContains(respuesta, f'{URL_PDF}?tipo=VENTA"')
        self.assertContains(respuesta, f'{URL_EXCEL}?tipo=VENTA"')
