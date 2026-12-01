from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django import template

register = template.Library()


def formatear_numero_py(valor, decimales=None):
    """Formatea un número con '.' para miles y ',' para decimales (ej. 1.000.000 o 109,6914)."""
    if valor is None or valor == '':
        return ''

    try:
        num = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError, TypeError):
        return str(valor)

    negativo = num < 0
    num = abs(num)

    if decimales is not None:
        d = int(decimales)
        cuanto = Decimal('1') if d == 0 else Decimal('0.' + '0' * (d - 1) + '1')
        num = num.quantize(cuanto, rounding=ROUND_HALF_UP)
        texto = f"{num:f}"
    else:
        texto = f"{num:f}"
        if '.' in texto:
            texto = texto.rstrip('0').rstrip('.')

    if '.' in texto:
        parte_entera, parte_decimal = texto.split('.', 1)
    else:
        parte_entera, parte_decimal = texto, ''

    entera_con_miles = f"{int(parte_entera):,}".replace(',', '.')
    resultado = f"{entera_con_miles},{parte_decimal}" if parte_decimal else entera_con_miles

    return f"-{resultado}" if negativo else resultado


@register.filter(name='fmt_num')
def fmt_num(valor, decimales=None):
    """Uso en templates: {{ monto|fmt_num }} o {{ monto|fmt_num:2 }}."""
    return formatear_numero_py(valor, decimales=decimales)