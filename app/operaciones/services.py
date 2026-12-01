from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from mpagos.models import MedioPago
from .models import (
    ConfiguracionComision,
    LogTransaccion,
    Moneda,
    TasaDeCambio,
    Transaccion,
)

CUATRO_DECIMALES = Decimal('0.0001')
MONEDA_LOCAL = Transaccion.MONEDA_LOCAL


class CotizacionDesactualizada(Exception):
    pass


def obtener_tasa_vigente(moneda):
    """Obtiene la tasa más reciente de una moneda."""
    tasa = (
        TasaDeCambio.objects
        .filter(moneda=moneda)
        .order_by('-fecha_vigencia')
        .first()
    )
    if not tasa:
        raise ValidationError(
            f"La moneda {moneda.codigo} no posee una tasa de cambio vigente."
        )
    return tasa


def obtener_moneda_habilitada(codigo):
    """Obtiene una moneda habilitada por su código ISO."""
    moneda = Moneda.objects.filter(codigo=codigo.upper(), habilitada=True).first()
    if not moneda:
        raise ValidationError(
            f"La moneda '{codigo}' no existe o no está habilitada."
        )
    return moneda


def obtener_porcentaje_comision(cliente):
    """Obtiene la comisión configurada para la categoría del cliente."""
    configuracion = (
        ConfiguracionComision.objects
        .filter(categoria=cliente.categoria)
        .first()
    )
    if not configuracion:
        raise ValidationError(
            f"No existe una comisión configurada para "
            f"{cliente.get_categoria_display()}."
        )
    return configuracion.porcentaje


def _resolver_contexto_par(moneda_origen_codigo, moneda_destino_codigo):
    """Resuelve monedas, tasas vigentes y tipo de operación para cualquier par."""
    origen = (moneda_origen_codigo or '').upper().strip()
    destino = (moneda_destino_codigo or '').upper().strip()

    if not origen or not destino:
        raise ValidationError("Debe seleccionar la moneda de origen y la moneda de destino.")

    if origen == destino:
        raise ValidationError("La moneda de origen y la moneda de destino deben ser distintas.")

    if origen == MONEDA_LOCAL:
        moneda_dest = obtener_moneda_habilitada(destino)
        tasa_dest = obtener_tasa_vigente(moneda_dest)
        return {
            'tipo_operacion': Transaccion.Tipo.COMPRA,
            'moneda_origen': MONEDA_LOCAL,
            'moneda_destino': moneda_dest.codigo,
            'moneda_principal': moneda_dest,
            'tasa_origen': None,
            'tasa_destino': tasa_dest,
            'tasa_referencia': tasa_dest,
            'tasa_referencia_destino': None,
            'tasa_id': str(tasa_dest.id),
        }

    if destino == MONEDA_LOCAL:
        moneda_orig = obtener_moneda_habilitada(origen)
        tasa_orig = obtener_tasa_vigente(moneda_orig)
        return {
            'tipo_operacion': Transaccion.Tipo.VENTA,
            'moneda_origen': moneda_orig.codigo,
            'moneda_destino': MONEDA_LOCAL,
            'moneda_principal': moneda_orig,
            'tasa_origen': tasa_orig,
            'tasa_destino': None,
            'tasa_referencia': tasa_orig,
            'tasa_referencia_destino': None,
            'tasa_id': str(tasa_orig.id),
        }

    # Cambio directo entre dos divisas extranjeras (triangulación vía PYG)
    moneda_orig = obtener_moneda_habilitada(origen)
    moneda_dest = obtener_moneda_habilitada(destino)
    tasa_orig = obtener_tasa_vigente(moneda_orig)
    tasa_dest = obtener_tasa_vigente(moneda_dest)

    return {
        'tipo_operacion': Transaccion.Tipo.CAMBIO,
        'moneda_origen': moneda_orig.codigo,
        'moneda_destino': moneda_dest.codigo,
        'moneda_principal': moneda_dest,
        'tasa_origen': tasa_orig,
        'tasa_destino': tasa_dest,
        'tasa_referencia': tasa_orig,
        'tasa_referencia_destino': tasa_dest,
        'tasa_id': f"{tasa_orig.id}:{tasa_dest.id}",
    }


def calcular_operacion(tipo_operacion, monto, tasa, porcentaje_comision):
    """Calcula una compra o venta contra PYG (mantiene compatibilidad directa)."""
    if monto <= 0:
        raise ValidationError("El monto debe ser mayor a cero.")

    factor_comision = porcentaje_comision / Decimal('100')

    if tipo_operacion == Transaccion.Tipo.COMPRA:
        tasa_aplicada = tasa.calcular_precio_venta()
        monto_bruto = monto / tasa_aplicada
        monto_comision = monto_bruto * factor_comision
        monto_destino = monto_bruto - monto_comision
        moneda_comision = tasa.moneda.codigo
        moneda_origen = MONEDA_LOCAL
        moneda_destino = tasa.moneda.codigo
        monto_pyg = monto

    elif tipo_operacion == Transaccion.Tipo.VENTA:
        tasa_aplicada = tasa.calcular_precio_compra()
        monto_bruto = monto * tasa_aplicada
        monto_comision = monto_bruto * factor_comision
        monto_destino = monto_bruto - monto_comision
        moneda_comision = MONEDA_LOCAL
        moneda_origen = tasa.moneda.codigo
        moneda_destino = MONEDA_LOCAL
        monto_pyg = monto_destino

    else:
        raise ValidationError("Tipo de operación inválido.")

    return {
        'tipo_operacion': tipo_operacion,
        'moneda_origen': moneda_origen,
        'moneda_destino': moneda_destino,
        'monto_origen': monto.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'monto_bruto': monto_bruto.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'monto_destino': monto_destino.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'tasa_aplicada': tasa_aplicada.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'porcentaje_comision': porcentaje_comision,
        'monto_comision': monto_comision.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'moneda_comision': moneda_comision,
        'monto_pyg_equivalente': Decimal(monto_pyg).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
    }


def calcular_cambio_divisas(monto, tasa_origen, tasa_destino, porcentaje_comision):
    """Calcula el cambio entre dos divisas extranjeras triangulando vía PYG."""
    if monto <= 0:
        raise ValidationError("El monto debe ser mayor a cero.")

    precio_compra_origen = tasa_origen.calcular_precio_compra()
    precio_venta_destino = tasa_destino.calcular_precio_venta()

    if precio_venta_destino <= 0:
        raise ValidationError("La tasa de venta de la moneda destino no es válida.")

    monto_pyg = monto * precio_compra_origen
    monto_bruto = monto_pyg / precio_venta_destino
    tasa_cruzada = precio_compra_origen / precio_venta_destino

    factor_comision = porcentaje_comision / Decimal('100')
    monto_comision = monto_bruto * factor_comision
    monto_destino = monto_bruto - monto_comision

    return {
        'tipo_operacion': Transaccion.Tipo.CAMBIO,
        'moneda_origen': tasa_origen.moneda.codigo,
        'moneda_destino': tasa_destino.moneda.codigo,
        'monto_origen': monto.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'monto_bruto': monto_bruto.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'monto_destino': monto_destino.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'tasa_aplicada': tasa_cruzada.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'tasa_compra_origen': precio_compra_origen.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'tasa_venta_destino': precio_venta_destino.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'porcentaje_comision': porcentaje_comision,
        'monto_comision': monto_comision.quantize(CUATRO_DECIMALES, rounding=ROUND_HALF_UP),
        'moneda_comision': tasa_destino.moneda.codigo,
        'monto_pyg_equivalente': monto_pyg.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
    }


def _normalizar_par_desde_args(tipo_operacion=None, moneda=None, moneda_origen=None, moneda_destino=None):
    """Permite invocar los servicios tanto con (moneda_origen, moneda_destino) como con (tipo_operacion, moneda)."""
    if moneda_origen and moneda_destino:
        return moneda_origen, moneda_destino
    if tipo_operacion and moneda:
        codigo = moneda.codigo if isinstance(moneda, Moneda) else str(moneda).upper()
        if tipo_operacion == Transaccion.Tipo.COMPRA:
            return MONEDA_LOCAL, codigo
        if tipo_operacion == Transaccion.Tipo.VENTA:
            return codigo, MONEDA_LOCAL
    raise ValidationError("Debe indicar el par de monedas de la operación.")


def simular_operacion(
    cliente,
    tipo_operacion=None,
    moneda=None,
    monto=None,
    *,
    moneda_origen=None,
    moneda_destino=None,
):
    """Realiza una simulación para cualquier par de monedas sin guardar la transacción."""
    cod_origen, cod_destino = _normalizar_par_desde_args(
        tipo_operacion=tipo_operacion,
        moneda=moneda,
        moneda_origen=moneda_origen,
        moneda_destino=moneda_destino,
    )
    contexto = _resolver_contexto_par(cod_origen, cod_destino)
    porcentaje = obtener_porcentaje_comision(cliente)

    if contexto['tipo_operacion'] == Transaccion.Tipo.CAMBIO:
        resultado = calcular_cambio_divisas(
            monto=monto,
            tasa_origen=contexto['tasa_origen'],
            tasa_destino=contexto['tasa_destino'],
            porcentaje_comision=porcentaje,
        )
    else:
        resultado = calcular_operacion(
            tipo_operacion=contexto['tipo_operacion'],
            monto=monto,
            tasa=contexto['tasa_referencia'],
            porcentaje_comision=porcentaje,
        )

    resultado['tasa_id'] = contexto['tasa_id']
    resultado['tipo_operacion_display'] = Transaccion.Tipo(contexto['tipo_operacion']).label
    return resultado


def obtener_o_crear_medio_efectivo(cliente, usuario):
    """Obtiene el medio técnico de efectivo del cliente o lo crea automáticamente."""
    medio = (
        MedioPago.objects
        .filter(cliente=cliente, tipo='EFECTIVO')
        .order_by('-activo', '-creado_en')
        .first()
    )

    if medio:
        cambios = []
        if not medio.activo:
            medio.activo = True
            cambios.append('activo')
        if medio.nombre_titular != 'Efectivo en caja':
            medio.nombre_titular = 'Efectivo en caja'
            cambios.append('nombre_titular')
        if medio.numero_enmascarado != 'CAJA':
            medio.numero_enmascarado = 'CAJA'
            cambios.append('numero_enmascarado')
        if medio.banco_emisor is not None:
            medio.banco_emisor = None
            cambios.append('banco_emisor')
        if medio.es_predeterminado:
            medio.es_predeterminado = False
            cambios.append('es_predeterminado')
        if cambios:
            medio.save(update_fields=cambios)
        return medio

    return MedioPago.objects.create(
        usuario=usuario,
        cliente=cliente,
        tipo='EFECTIVO',
        nombre_titular='Efectivo en caja',
        banco_emisor=None,
        numero_enmascarado='CAJA',
        es_predeterminado=False,
        activo=True,
    )


@transaction.atomic
def crear_transaccion(
    usuario,
    cliente,
    tipo_operacion=None,
    moneda=None,
    monto=None,
    medio_pago=None,
    tasa_id_simulada=None,
    canal=Transaccion.Canal.WEB,
    *,
    moneda_origen=None,
    moneda_destino=None,
):
    """Crea una transacción PENDIENTE validando que las tasas simuladas sigan vigentes."""
    cod_origen, cod_destino = _normalizar_par_desde_args(
        tipo_operacion=tipo_operacion,
        moneda=moneda,
        moneda_origen=moneda_origen,
        moneda_destino=moneda_destino,
    )
    contexto = _resolver_contexto_par(cod_origen, cod_destino)

    if str(contexto['tasa_id']) != str(tasa_id_simulada):
        raise CotizacionDesactualizada(
            "La cotización cambió. Debe volver a simular la operación."
        )

    if not medio_pago.activo:
        raise ValidationError("El medio de pago seleccionado no está activo.")

    if medio_pago.cliente_id != cliente.id:
        raise ValidationError("El medio de pago no pertenece al cliente seleccionado.")

    if medio_pago.tipo == 'TARJETA' and contexto['moneda_origen'] != MONEDA_LOCAL:
        raise ValidationError(
            "El pago con tarjeta solo está disponible cuando entrega guaraníes (PYG)."
        )

    porcentaje = obtener_porcentaje_comision(cliente)

    if contexto['tipo_operacion'] == Transaccion.Tipo.CAMBIO:
        resultado = calcular_cambio_divisas(
            monto=monto,
            tasa_origen=contexto['tasa_origen'],
            tasa_destino=contexto['tasa_destino'],
            porcentaje_comision=porcentaje,
        )
    else:
        resultado = calcular_operacion(
            tipo_operacion=contexto['tipo_operacion'],
            monto=monto,
            tasa=contexto['tasa_referencia'],
            porcentaje_comision=porcentaje,
        )

    return Transaccion.objects.create(
        usuario=usuario,
        cliente=cliente,
        moneda=contexto['moneda_principal'],
        moneda_origen_codigo=contexto['moneda_origen'],
        moneda_destino_codigo=contexto['moneda_destino'],
        tipo=contexto['tipo_operacion'],
        canal=canal,
        monto_pagado=resultado['monto_origen'],
        monto_recibido=resultado['monto_destino'],
        tasa_referencia=contexto['tasa_referencia'],
        tasa_referencia_destino=contexto['tasa_referencia_destino'],
        tasa_aplicada=resultado['tasa_aplicada'],
        categoria_cliente_aplicada=cliente.categoria,
        porcentaje_comision=resultado['porcentaje_comision'],
        monto_comision=resultado['monto_comision'],
        moneda_comision=resultado['moneda_comision'],
        medio_pago=medio_pago,
        estado=Transaccion.Estado.PENDIENTE,
    )


def registrar_transaccion_cancelada(
    usuario,
    cliente,
    tipo_operacion=None,
    moneda=None,
    monto=None,
    medio_pago=None,
    *,
    moneda_origen=None,
    moneda_destino=None,
):
    """Registra en la base de datos una transacción en estado CANCELADA."""
    cod_origen, cod_destino = _normalizar_par_desde_args(
        tipo_operacion=tipo_operacion,
        moneda=moneda,
        moneda_origen=moneda_origen,
        moneda_destino=moneda_destino,
    )
    contexto = _resolver_contexto_par(cod_origen, cod_destino)
    porcentaje = obtener_porcentaje_comision(cliente)

    if contexto['tipo_operacion'] == Transaccion.Tipo.CAMBIO:
        resultado = calcular_cambio_divisas(
            monto=monto,
            tasa_origen=contexto['tasa_origen'],
            tasa_destino=contexto['tasa_destino'],
            porcentaje_comision=porcentaje,
        )
    else:
        resultado = calcular_operacion(
            tipo_operacion=contexto['tipo_operacion'],
            monto=monto,
            tasa=contexto['tasa_referencia'],
            porcentaje_comision=porcentaje,
        )

    return Transaccion.objects.create(
        usuario=usuario,
        cliente=cliente,
        moneda=contexto['moneda_principal'],
        moneda_origen_codigo=contexto['moneda_origen'],
        moneda_destino_codigo=contexto['moneda_destino'],
        tipo=contexto['tipo_operacion'],
        monto_pagado=resultado['monto_origen'],
        monto_recibido=resultado['monto_destino'],
        tasa_referencia=contexto['tasa_referencia'],
        tasa_referencia_destino=contexto['tasa_referencia_destino'],
        tasa_aplicada=resultado['tasa_aplicada'],
        categoria_cliente_aplicada=cliente.categoria,
        porcentaje_comision=resultado['porcentaje_comision'],
        monto_comision=resultado['monto_comision'],
        moneda_comision=resultado['moneda_comision'],
        medio_pago=medio_pago,
        estado=Transaccion.Estado.CANCELADA,
    )


def iniciar_facturacion_transaccion(transaccion_id):
    """Inicia la facturación electrónica después de confirmar una transacción como PAGADA."""
    if not settings.FACTURACION_EMISION_AUTOMATICA:
        return

    try:
        from facturacion.services.emision import emitir_factura

        transaccion = (
            Transaccion.objects
            .select_related('cliente', 'usuario', 'moneda', 'medio_pago', 'tasa_referencia')
            .get(id=transaccion_id)
        )
        emitir_factura(transaccion)

    except Exception as exc:
        print(
            'ERROR FACTURACIÓN:',
            type(exc).__name__,
            str(exc),
            flush=True,
        )


@transaction.atomic
def cambiar_estado_transaccion(transaccion, nuevo_estado, usuario, motivo=""):
    """Cambia el estado de una transacción y guarda el log de auditoría inmutable (RNF15)."""
    estado_anterior = transaccion.estado

    TRANSICIONES_PERMITIDAS = {
        Transaccion.Estado.PENDIENTE: [Transaccion.Estado.PAGADA, Transaccion.Estado.CANCELADA],
        Transaccion.Estado.PAGADA: [],
        Transaccion.Estado.CANCELADA: [],
    }

    if nuevo_estado not in TRANSICIONES_PERMITIDAS.get(estado_anterior, []):
        raise ValidationError(
            f"Transición no permitida: no se puede pasar de '{estado_anterior}' a '{nuevo_estado}'."
        )

    transaccion.estado = nuevo_estado
    transaccion.save(update_fields=['estado'])

    LogTransaccion.objects.create(
        transaccion=transaccion,
        estado_anterior=estado_anterior,
        estado_nuevo=nuevo_estado,
        usuario=usuario,
        motivo=motivo
    )

    if nuevo_estado == Transaccion.Estado.PAGADA:
        transaccion_id = transaccion.id
        transaction.on_commit(
            lambda: iniciar_facturacion_transaccion(transaccion_id)
        )

    return transaccion