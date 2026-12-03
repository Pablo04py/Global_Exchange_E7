"""Cálculo de las ganancias de la casa de cambio (SCRUM-57).

La ganancia de una transacción es lo que la casa recibe menos lo que entrega,
con la divisa valuada a la **tasa base** vigente al momento de la operación
(la que quedó guardada en `tasa_referencia`). Así se suman las dos fuentes de
ganancia del ERS (sección 3.4):

- **Diferencial**: la casa compra la divisa más barata (base − margen de
  compra) y la vende más cara (base + margen de venta) que la tasa base.
- **Comisión**: el porcentaje que se descuenta de lo que recibe el cliente.

Todas las ganancias se expresan en guaraníes (PYG), para poder sumarlas
aunque las operaciones sean en monedas distintas. Fórmulas por tipo de
operación (los montos están desde el punto de vista del cliente):

- `COMPRA` (el cliente paga PYG y recibe la divisa):
  `monto_pagado − monto_recibido × base`
- `VENTA` (el cliente paga la divisa y recibe PYG):
  `monto_pagado × base − monto_recibido`
- `CAMBIO` (el cliente paga una divisa y recibe otra):
  `monto_pagado × base_origen − monto_recibido × base_destino`

Ejemplo con USD a base 7.500, márgenes de 50 y comisión del 2 %: si el
cliente vende 100 USD recibe 730.100 Gs, y la casa gana
100 × 7.500 − 730.100 = 19.900 Gs (5.000 de diferencial y 14.900 de comisión).

Solo cuentan como ganancia las transacciones concretadas (`PAGADA`). Las
funciones trabajan sobre QuerySets y calculan en la base de datos, para que
el reporte y el tablero de ganancias puedan reutilizarlas.
"""

from decimal import Decimal

from django.db.models import Case, Count, DecimalField, F, Sum, Value, When
from django.db.models.functions import Coalesce

from .models import Moneda, Transaccion

# Tipo de dato de los importes calculados en la base de datos
_IMPORTE = DecimalField(max_digits=30, decimal_places=6)
_CERO = Value(Decimal('0'), output_field=_IMPORTE)


def _expresion_ganancia():
    """Arma la expresión SQL de la ganancia en PYG de cada transacción.

    Returns:
        Case: Expresión con la fórmula correspondiente a cada tipo de operación.
    """
    base_origen = F('tasa_referencia__tasa_base')
    base_destino = Coalesce(F('tasa_referencia_destino__tasa_base'), _CERO, output_field=_IMPORTE)
    return Case(
        When(tipo=Transaccion.Tipo.COMPRA,
             then=F('monto_pagado') - F('monto_recibido') * base_origen),
        When(tipo=Transaccion.Tipo.VENTA,
             then=F('monto_pagado') * base_origen - F('monto_recibido')),
        When(tipo=Transaccion.Tipo.CAMBIO,
             then=F('monto_pagado') * base_origen - F('monto_recibido') * base_destino),
        default=_CERO,
        output_field=_IMPORTE,
    )


def _expresion_ganancia_origen():
    """Arma la expresión SQL de la parte de un `CAMBIO` que corresponde a la moneda de origen.

    En un cambio, la casa primero compra la divisa de origen al precio de
    compra (base − margen de compra): esa parte de la ganancia es
    `monto_pagado × margen_compra` y se atribuye a la moneda de origen. El
    resto (venta de la divisa de destino más la comisión) se atribuye a la
    moneda de destino. En compras y ventas vale 0.

    Returns:
        Case: Expresión con la ganancia atribuible a la moneda de origen.
    """
    return Case(
        When(tipo=Transaccion.Tipo.CAMBIO,
             then=F('monto_pagado') * F('tasa_referencia__margen_compra')),
        default=_CERO,
        output_field=_IMPORTE,
    )


def anotar_ganancia(transacciones):
    """Agrega a cada transacción su ganancia en PYG.

    Si el QuerySet ya tiene las anotaciones, lo devuelve sin cambios.

    Args:
        transacciones: QuerySet de `Transaccion`.

    Returns:
        QuerySet: El mismo QuerySet con los atributos `ganancia` (total en PYG)
        y `ganancia_origen` (parte de un `CAMBIO` atribuible a la moneda de
        origen; 0 en compras y ventas).
    """
    if 'ganancia' in transacciones.query.annotations:
        return transacciones
    return transacciones.annotate(
        ganancia=_expresion_ganancia(),
        ganancia_origen=_expresion_ganancia_origen(),
    )


def transacciones_concretadas(transacciones):
    """Filtra las transacciones que generan ganancia: las concretadas (`PAGADA`).

    Las pendientes y las canceladas no generan ganancia. El modelo no tiene
    un estado "anulada", por lo que una transacción concretada y no anulada
    es una transacción `PAGADA`.

    Args:
        transacciones: QuerySet de `Transaccion`.

    Returns:
        QuerySet: Solo las transacciones `PAGADA`.
    """
    return transacciones.filter(estado=Transaccion.Estado.PAGADA)


def desglose_por_moneda(transacciones):
    """Calcula la ganancia de las transacciones concretadas, agrupada por moneda.

    En compras y ventas toda la ganancia corresponde a la divisa operada. En
    un `CAMBIO` se reparte: lo ganado al comprar la divisa de origen suma a
    esa moneda y el resto suma a la moneda de destino; por eso un cambio se
    cuenta como operación en las dos monedas.

    Args:
        transacciones: QuerySet de `Transaccion` (ya filtrado o no).

    Returns:
        list[dict]: Una fila por moneda, ordenadas por código, con las claves
        `moneda` (código), `nombre`, `operaciones` y `ganancia` (Decimal en PYG).
    """
    concretadas = transacciones_concretadas(anotar_ganancia(transacciones))

    # Parte principal: la moneda de la transacción (en un CAMBIO, la de destino)
    principal = (
        concretadas.order_by()
        .values(codigo=F('moneda__codigo'))
        .annotate(cantidad=Count('id'), total=Sum(F('ganancia') - F('ganancia_origen')))
    )
    # Parte de origen de los cambios entre divisas
    origen = (
        concretadas.filter(tipo=Transaccion.Tipo.CAMBIO).order_by()
        .values(codigo=F('moneda_origen_codigo'))
        .annotate(cantidad=Count('id'), total=Sum('ganancia_origen'))
    )

    por_moneda = {}
    for fila in list(principal) + list(origen):
        acumulado = por_moneda.setdefault(fila['codigo'], {'operaciones': 0, 'ganancia': Decimal('0')})
        acumulado['operaciones'] += fila['cantidad']
        acumulado['ganancia'] += fila['total'] or Decimal('0')

    nombres = dict(Moneda.objects.filter(codigo__in=por_moneda).values_list('codigo', 'nombre'))
    return [
        {'moneda': codigo, 'nombre': nombres.get(codigo, ''), **datos}
        for codigo, datos in sorted(por_moneda.items())
    ]


def ganancia_global(transacciones):
    """Calcula la ganancia total del negocio con las transacciones concretadas.

    Args:
        transacciones: QuerySet de `Transaccion` (ya filtrado o no).

    Returns:
        dict: `operaciones` (cantidad de transacciones concretadas) y
        `ganancia` (Decimal en PYG; 0 si no hay ninguna).
    """
    totales = transacciones_concretadas(anotar_ganancia(transacciones)).aggregate(
        operaciones=Count('id'), total=Sum('ganancia'),
    )
    return {'operaciones': totales['operaciones'], 'ganancia': totales['total'] or Decimal('0')}
