"""Datos de prueba de los reportes de transacciones y ganancias (SCRUM-57).

Extiende `HistorialDatosMixin` con lo que el cálculo de ganancias necesita:
tasas de cambio guardadas en cada transacción, comisión aplicada y usuarios
con los roles que pueden ver el reporte de la casa.

Tasas usadas (en guaraníes):

- USD: base 7.500, margen de compra 50 y de venta 50 (compra a 7.450, vende a 7.550).
- EUR: base 8.300, margen de compra 100 y de venta 100 (compra a 8.200, vende a 8.400).

Con comisión del 2 % (cliente minorista), las operaciones de ejemplo dejan:

- Venta de 100 USD: el cliente recibe 730.100 Gs; la casa gana 19.900 Gs.
- Compra con 755.000 Gs: el cliente recibe 98 USD; la casa gana 20.000 Gs.
- Cambio de 100 USD a EUR: el cliente recibe 86,92 EUR; la casa gana 28.564 Gs
  (5.000 al comprar los USD y 23.564 al vender los EUR).
"""

from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from operaciones.models import TasaDeCambio, Transaccion

from .datos_historial import HistorialDatosMixin, Usuario

GANANCIA_VENTA_USD = Decimal('19900')
GANANCIA_COMPRA_USD = Decimal('20000')
GANANCIA_CAMBIO_USD_EUR = Decimal('28564')
GANANCIA_CAMBIO_PARTE_USD = Decimal('5000')
GANANCIA_CAMBIO_PARTE_EUR = Decimal('23564')

TIPO_EXCEL = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def leer_excel(respuesta):
    """Abre el `.xlsx` de una respuesta y separa las partes de cada hoja.

    Cada hoja tiene: título (fila 1), fecha de generación (2), filtros (3),
    título de la sección (4), encabezados (5), filas de datos y, si hay,
    una fila de pie que empieza con "Total".

    Args:
        respuesta: `HttpResponse` con el archivo Excel.

    Returns:
        dict: `{nombre de hoja: {'titulo', 'filtros', 'encabezado', 'filas', 'pie'}}`.
    """
    libro = load_workbook(BytesIO(respuesta.content))
    hojas = {}
    for hoja in libro.worksheets:
        filas = [list(fila) for fila in hoja.iter_rows(values_only=True)]
        cuerpo = filas[5:]
        pie = cuerpo.pop() if cuerpo and cuerpo[-1][0] == 'Total' else None
        hojas[hoja.title] = {
            'titulo': filas[0][0], 'filtros': filas[2][0], 'encabezado': filas[4],
            'filas': cuerpo, 'pie': pie,
        }
    return hojas


class ReportesDatosMixin(HistorialDatosMixin):
    """Datos del historial más tasas de cambio y usuarios con rol administrativo.

    - `admin`: Administrador General.
    - `analista`: Analista Cambiario.
    - `cajero` (heredado): Cajero, sin acceso al reporte de la casa.
    """

    def setUp(self):
        """Carga los datos del historial, las tasas de USD y EUR y los usuarios con rol."""
        super().setUp()
        self.tasa_usd = TasaDeCambio.objects.create(
            moneda=self.usd, tasa_base=Decimal('7500'), margen_compra=Decimal('50'), margen_venta=Decimal('50'),
        )
        self.tasa_eur = TasaDeCambio.objects.create(
            moneda=self.eur, tasa_base=Decimal('8300'), margen_compra=Decimal('100'), margen_venta=Decimal('100'),
        )
        self.admin = Usuario.objects.create_user(
            username='admin1', password='password123', first_name='Ada', last_name='Admin',
            roles=['Administrador General'],
        )
        self.analista = Usuario.objects.create_user(
            username='analista1', password='password123', first_name='Luis', last_name='Analista',
            roles=['Analista Cambiario'],
        )

    def crear_transaccion(self, cliente=None, usuario=None, **campos):
        """Crea una transacción con todos los campos obligatorios del modelo.

        Completa la tasa de referencia (la de la moneda operada o, en un
        cambio, la de la moneda de origen), la categoría del cliente y la
        comisión. Por defecto es la compra pagada de 100 USD del mixin base.

        Args:
            cliente: Cliente de la transacción (por defecto `cliente_a`).
            usuario: Usuario que operó (por defecto, el asociado al cliente).
            **campos: Campos de `Transaccion` que reemplazan a los valores por defecto.

        Returns:
            Transaccion: La transacción creada.
        """
        moneda = campos.get('moneda', self.usd)
        tasas = {self.usd.codigo: self.tasa_usd, self.eur.codigo: self.tasa_eur}
        codigo_origen = campos.get('moneda_origen_codigo') or moneda.codigo
        cliente_real = cliente or self.cliente_a
        campos.setdefault('tasa_referencia', tasas[codigo_origen])
        campos.setdefault('categoria_cliente_aplicada', cliente_real.categoria)
        campos.setdefault('porcentaje_comision', Decimal('2.00'))
        campos.setdefault('monto_comision', Decimal('0'))
        campos.setdefault('moneda_comision', Transaccion.MONEDA_LOCAL)
        return super().crear_transaccion(cliente=cliente, usuario=usuario, **campos)

    def venta_usd(self, **campos):
        """El cliente vende 100 USD y recibe 730.100 Gs (ganancia de la casa: 19.900 Gs).

        Args:
            **campos: Campos que reemplazan a los valores por defecto.

        Returns:
            Transaccion: La venta creada.
        """
        valores = {
            'tipo': Transaccion.Tipo.VENTA, 'moneda': self.usd,
            'monto_pagado': Decimal('100.00'), 'monto_recibido': Decimal('730100.00'),
            'tasa_aplicada': Decimal('7450'), 'monto_comision': Decimal('14900'),
        }
        valores.update(campos)
        return self.crear_transaccion(**valores)

    def compra_usd(self, **campos):
        """El cliente paga 755.000 Gs y recibe 98 USD (ganancia de la casa: 20.000 Gs).

        Args:
            **campos: Campos que reemplazan a los valores por defecto.

        Returns:
            Transaccion: La compra creada.
        """
        valores = {
            'tipo': Transaccion.Tipo.COMPRA, 'moneda': self.usd,
            'monto_pagado': Decimal('755000.00'), 'monto_recibido': Decimal('98.00'),
            'tasa_aplicada': Decimal('7550'), 'monto_comision': Decimal('2'),
            'moneda_comision': 'USD',
        }
        valores.update(campos)
        return self.crear_transaccion(**valores)

    def cambio_usd_eur(self, **campos):
        """El cliente paga 100 USD y recibe 86,92 EUR (ganancia de la casa: 28.564 Gs).

        Args:
            **campos: Campos que reemplazan a los valores por defecto.

        Returns:
            Transaccion: El cambio entre divisas creado.
        """
        valores = {
            'tipo': Transaccion.Tipo.CAMBIO, 'moneda': self.eur,
            'moneda_origen_codigo': 'USD', 'moneda_destino_codigo': 'EUR',
            'tasa_referencia_destino': self.tasa_eur,
            'monto_pagado': Decimal('100.00'), 'monto_recibido': Decimal('86.92'),
            'tasa_aplicada': Decimal('0.8869'), 'monto_comision': Decimal('1.77'),
            'moneda_comision': 'EUR',
        }
        valores.update(campos)
        return self.crear_transaccion(**valores)
