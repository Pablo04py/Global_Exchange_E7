"""Pruebas del cálculo de ganancias de la casa de cambio (SCRUM-57, RF42-RF44).

Verifican las fórmulas de `operaciones.ganancias` con los ejemplos de
`datos_reportes`: la ganancia sale de valuar a la tasa base lo que la casa
recibe y lo que entrega (diferencial + comisión), y solo cuentan las
transacciones concretadas (`PAGADA`).
"""

from decimal import Decimal

from django.test import TestCase

from operaciones.ganancias import (
    anotar_ganancia,
    desglose_por_moneda,
    ganancia_global,
    transacciones_concretadas,
)
from operaciones.models import Transaccion

from .datos_reportes import (
    GANANCIA_CAMBIO_PARTE_EUR,
    GANANCIA_CAMBIO_PARTE_USD,
    GANANCIA_CAMBIO_USD_EUR,
    GANANCIA_COMPRA_USD,
    GANANCIA_VENTA_USD,
    ReportesDatosMixin,
)


def ganancia_de(transaccion):
    """Devuelve la ganancia anotada de una transacción, leída desde la base de datos.

    Args:
        transaccion: `Transaccion` ya guardada.

    Returns:
        Decimal: Ganancia en PYG.
    """
    return anotar_ganancia(Transaccion.objects.filter(pk=transaccion.pk)).get().ganancia


def desglose_como_dict(transacciones):
    """Convierte el desglose por moneda en `{código: fila}` para consultarlo fácil.

    Args:
        transacciones: QuerySet de `Transaccion`.

    Returns:
        dict: Filas de `desglose_por_moneda` indexadas por código de moneda.
    """
    return {fila['moneda']: fila for fila in desglose_por_moneda(transacciones)}


class GananciaPorTransaccionTestCase(ReportesDatosMixin, TestCase):
    """La ganancia de cada tipo de operación se calcula con su fórmula."""

    def test_venta_ganancia_es_divisa_a_base_menos_guaranies_entregados(self):
        """Venta de 100 USD: 100 × 7.500 − 730.100 = 19.900 Gs."""
        self.assertEqual(ganancia_de(self.venta_usd()), GANANCIA_VENTA_USD)

    def test_compra_ganancia_es_guaranies_recibidos_menos_divisa_a_base(self):
        """Compra con 755.000 Gs: 755.000 − 98 × 7.500 = 20.000 Gs."""
        self.assertEqual(ganancia_de(self.compra_usd()), GANANCIA_COMPRA_USD)

    def test_cambio_ganancia_usa_la_tasa_base_de_cada_moneda(self):
        """Cambio de 100 USD a 86,92 EUR: 100 × 7.500 − 86,92 × 8.300 = 28.564 Gs."""
        self.assertEqual(ganancia_de(self.cambio_usd_eur()), GANANCIA_CAMBIO_USD_EUR)

    def test_ganancia_usa_la_tasa_guardada_en_la_transaccion(self):
        """Si después se carga una tasa nueva, la ganancia de una operación anterior no cambia."""
        venta = self.venta_usd()
        # Cada ajuste de tasa crea un registro nuevo; la transacción conserva el suyo
        nueva = type(self.tasa_usd).objects.create(
            moneda=self.usd, tasa_base=Decimal('9000'), margen_compra=Decimal('50'), margen_venta=Decimal('50'),
        )
        self.assertNotEqual(nueva.pk, venta.tasa_referencia_id)
        self.assertEqual(ganancia_de(venta), GANANCIA_VENTA_USD)

    def test_anotar_dos_veces_no_falla(self):
        """Anotar un QuerySet ya anotado lo devuelve sin cambios."""
        self.venta_usd()
        qs = anotar_ganancia(Transaccion.objects.all())
        self.assertIs(anotar_ganancia(qs), qs)


class GananciaSoloConcretadasTestCase(ReportesDatosMixin, TestCase):
    """Solo las transacciones concretadas (PAGADA) generan ganancia (criterio 7)."""

    def setUp(self):
        """Crea una venta pagada, una pendiente y una cancelada."""
        super().setUp()
        self.pagada = self.venta_usd()
        self.venta_usd(estado=Transaccion.Estado.PENDIENTE)
        self.venta_usd(estado=Transaccion.Estado.CANCELADA)

    def test_concretadas_son_solo_las_pagadas(self):
        """`transacciones_concretadas` deja afuera pendientes y canceladas."""
        self.assertEqual(list(transacciones_concretadas(Transaccion.objects.all())), [self.pagada])

    def test_ganancia_global_ignora_pendientes_y_canceladas(self):
        """La ganancia global suma solo la venta pagada."""
        total = ganancia_global(Transaccion.objects.all())
        self.assertEqual(total['operaciones'], 1)
        self.assertEqual(total['ganancia'], GANANCIA_VENTA_USD)

    def test_desglose_ignora_pendientes_y_canceladas(self):
        """El desglose por moneda cuenta una sola operación en USD."""
        usd = desglose_como_dict(Transaccion.objects.all())['USD']
        self.assertEqual(usd['operaciones'], 1)
        self.assertEqual(usd['ganancia'], GANANCIA_VENTA_USD)

    def test_sin_concretadas_la_ganancia_es_cero(self):
        """Sin transacciones pagadas el total es 0 y el desglose queda vacío."""
        qs = Transaccion.objects.exclude(estado=Transaccion.Estado.PAGADA)
        self.assertEqual(ganancia_global(qs), {'operaciones': 0, 'ganancia': Decimal('0')})
        self.assertEqual(desglose_por_moneda(qs), [])


class GananciaPorMonedaTestCase(ReportesDatosMixin, TestCase):
    """La ganancia se desglosa por moneda y un cambio se reparte entre sus dos monedas (criterio 6)."""

    def setUp(self):
        """Crea una venta y una compra de USD y un cambio de USD a EUR, todas pagadas."""
        super().setUp()
        self.venta_usd()
        self.compra_usd()
        self.cambio_usd_eur()

    def test_cambio_reparte_la_ganancia_entre_origen_y_destino(self):
        """El cambio suma 5.000 Gs a USD (compra de la divisa) y 23.564 Gs a EUR."""
        desglose = desglose_como_dict(Transaccion.objects.filter(tipo=Transaccion.Tipo.CAMBIO))
        self.assertEqual(desglose['USD']['ganancia'], GANANCIA_CAMBIO_PARTE_USD)
        self.assertEqual(desglose['EUR']['ganancia'], GANANCIA_CAMBIO_PARTE_EUR)
        self.assertEqual(desglose['USD']['operaciones'], 1)
        self.assertEqual(desglose['EUR']['operaciones'], 1)

    def test_desglose_por_moneda(self):
        """USD suma venta + compra + parte del cambio; EUR, el resto del cambio."""
        desglose = desglose_como_dict(Transaccion.objects.all())
        self.assertEqual(
            desglose['USD']['ganancia'],
            GANANCIA_VENTA_USD + GANANCIA_COMPRA_USD + GANANCIA_CAMBIO_PARTE_USD,
        )
        self.assertEqual(desglose['USD']['operaciones'], 3)
        self.assertEqual(desglose['EUR']['ganancia'], GANANCIA_CAMBIO_PARTE_EUR)
        self.assertEqual(desglose['EUR']['nombre'], 'Euro')

    def test_desglose_suma_lo_mismo_que_la_ganancia_global(self):
        """Repartir un cambio no crea ni pierde ganancia: el desglose suma el total global."""
        qs = Transaccion.objects.all()
        total = ganancia_global(qs)
        self.assertEqual(total['operaciones'], 3)
        self.assertEqual(
            total['ganancia'], GANANCIA_VENTA_USD + GANANCIA_COMPRA_USD + GANANCIA_CAMBIO_USD_EUR,
        )
        self.assertEqual(sum(fila['ganancia'] for fila in desglose_por_moneda(qs)), total['ganancia'])

    def test_desglose_ordenado_por_codigo(self):
        """Las monedas salen ordenadas por código."""
        self.assertEqual([f['moneda'] for f in desglose_por_moneda(Transaccion.objects.all())], ['EUR', 'USD'])
