"""Vistas de la aplicación operaciones (monedas, tasas de cambio, simulador e historial de transacciones)."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import time

import stripe
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from clientes.models import Cliente
from facturacion.services.emision import sincronizar_estado_sifen
from facturacion.services.factura_segura import FacturaSeguraError
from main.views import get_menu_sections, resolve_user_role, resolve_user_roles
from notificaciones.services import crear_notificacion_cambio_tasa
from usuarios.decorators import requiere_rol

from .forms import (
    FiltroHistorialForm,
    MonedaForm,
    OperacionForm,
    TasaDeCambioForm,
    opciones_monedas_operables,
    parsear_monto_formateado,
)
from .models import Moneda, TasaDeCambio, Transaccion
from .pagos.stripe_service import crear_payment_intent_tarjeta_guardada
from .services import (
    CotizacionDesactualizada,
    cambiar_estado_transaccion,
    crear_transaccion,
    obtener_o_crear_medio_efectivo,
    registrar_transaccion_cancelada,
    simular_operacion,
)
from .templatetags.formato_numeros import formatear_numero_py


@requiere_rol('Administrador General')
def lista_monedas(request):
    """Lista todas las monedas registradas."""
    monedas = Moneda.objects.all()
    return render(request, 'operaciones/lista_monedas.html', {'monedas': monedas})


@requiere_rol('Administrador General')
def crear_moneda(request):
    """Muestra y procesa el formulario de alta de una moneda."""
    if request.method == 'POST':
        form = MonedaForm(request.POST)
        if form.is_valid():
            moneda = form.save()
            return redirect('crear_tasa_con_moneda', moneda_id=moneda.id)
    else:
        form = MonedaForm()
    return render(request, 'operaciones/form_moneda.html', {'form': form})


@requiere_rol('Administrador General')
def editar_moneda(request, moneda_id):
    """Muestra y procesa el formulario de edición de una moneda."""
    moneda = get_object_or_404(Moneda, id=moneda_id)
    if request.method == 'POST':
        form = MonedaForm(request.POST, instance=moneda)
        if form.is_valid():
            form.save()
            return redirect('lista_monedas')
    else:
        form = MonedaForm(instance=moneda)
    return render(request, 'operaciones/form_moneda.html', {'form': form})


# Tasa de cambio

@requiere_rol('Analista Cambiario', 'Administrador General')
def lista_tasas(request):
    """Lista la tasa vigente (la más reciente) de cada moneda habilitada."""
    monedas = Moneda.objects.filter(habilitada=True)
    tasas_actuales = []
    for moneda in monedas:
        ultima_tasa = moneda.tasas.first()
        tasas_actuales.append({'moneda': moneda, 'tasa': ultima_tasa})
    return render(request, 'operaciones/lista_tasas.html', {'tasas_actuales': tasas_actuales})


@requiere_rol('Analista Cambiario', 'Administrador General')
def crear_tasa(request, moneda_id=None):
    """Muestra y procesa el formulario de una nueva tasa de cambio."""
    moneda_inicial = get_object_or_404(Moneda, id=moneda_id) if moneda_id else None

    if request.method == 'POST':
        form = TasaDeCambioForm(request.POST)

        if form.is_valid():
            moneda = form.cleaned_data['moneda']
            tasa_anterior = (
                TasaDeCambio.objects
                .filter(moneda=moneda)
                .order_by('-fecha_vigencia')
                .first()
            )

            with transaction.atomic():
                tasa_nueva = form.save()
                crear_notificacion_cambio_tasa(
                    tasa_nueva=tasa_nueva,
                    tasa_anterior=tasa_anterior,
                    usuario=request.user,
                )

            messages.success(
                request,
                f"La tasa de {moneda.codigo} fue actualizada correctamente."
            )
            return redirect('lista_tasas')
    else:
        form = TasaDeCambioForm(initial={'moneda': moneda_inicial} if moneda_inicial else None)

    return render(request, 'operaciones/form_tasa.html', {'form': form})


def simular(request):
    """Simulador público de conversión entre cualquier par de monedas habilitadas (incluyendo PYG)."""
    resultado = None
    monto_ingresado = request.GET.get('monto', '').strip()
    moneda_origen = request.GET.get('moneda_origen', 'USD').upper()
    moneda_destino = request.GET.get('moneda_destino', 'PYG').upper()

    opciones_monedas = opciones_monedas_operables(incluir_vacio=False)

    if monto_ingresado:
        try:
            monto = Decimal(parsear_monto_formateado(monto_ingresado))
            if monto <= 0:
                raise InvalidOperation()

            if moneda_origen == moneda_destino:
                resultado = {'error': 'Seleccione dos monedas diferentes para realizar la conversión.'}

            elif moneda_origen == 'PYG':
                m_dest = Moneda.objects.get(codigo=moneda_destino, habilitada=True)
                tasa_dest = m_dest.tasas.first()
                if not tasa_dest:
                    raise TasaDeCambio.DoesNotExist()

                precio_venta = tasa_dest.calcular_precio_venta()
                monto_destino = (monto / precio_venta).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)

                resultado = {
                    'monto_origen': monto,
                    'monto_destino': monto_destino,
                    'precio_aplicado': precio_venta.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP),
                    'tasa_texto': f"1 {moneda_destino} = {formatear_numero_py(precio_venta)} PYG",
                    'moneda_origen': 'PYG',
                    'moneda_destino': moneda_destino,
                    'modalidad': f"Compra de {moneda_destino}",
                }

            elif moneda_destino == 'PYG':
                m_orig = Moneda.objects.get(codigo=moneda_origen, habilitada=True)
                tasa_orig = m_orig.tasas.first()
                if not tasa_orig:
                    raise TasaDeCambio.DoesNotExist()

                precio_compra = tasa_orig.calcular_precio_compra()
                monto_destino = (monto * precio_compra).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)

                resultado = {
                    'monto_origen': monto,
                    'monto_destino': monto_destino,
                    'precio_aplicado': precio_compra.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP),
                    'tasa_texto': f"1 {moneda_origen} = {formatear_numero_py(precio_compra)} PYG",
                    'moneda_origen': moneda_origen,
                    'moneda_destino': 'PYG',
                    'modalidad': f"Venta de {moneda_origen}",
                }

            else:
                m_orig = Moneda.objects.get(codigo=moneda_origen, habilitada=True)
                m_dest = Moneda.objects.get(codigo=moneda_destino, habilitada=True)
                tasa_orig = m_orig.tasas.first()
                tasa_dest = m_dest.tasas.first()
                if not tasa_orig or not tasa_dest:
                    raise TasaDeCambio.DoesNotExist()

                precio_compra = tasa_orig.calcular_precio_compra()
                precio_venta = tasa_dest.calcular_precio_venta()
                precio_cruzado = (precio_compra / precio_venta).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
                monto_destino = ((monto * precio_compra) / precio_venta).quantize(
                    Decimal('0.0001'), rounding=ROUND_HALF_UP
                )

                resultado = {
                    'monto_origen': monto,
                    'monto_destino': monto_destino,
                    'precio_aplicado': precio_cruzado,
                    'tasa_texto': f"1 {moneda_origen} = {formatear_numero_py(precio_cruzado)} {moneda_destino}",
                    'moneda_origen': moneda_origen,
                    'moneda_destino': moneda_destino,
                    'modalidad': f"Cambio {moneda_origen} → {moneda_destino}",
                }

        except (InvalidOperation, Moneda.DoesNotExist, TasaDeCambio.DoesNotExist):
            resultado = {
                'error': 'Por favor ingrese un monto válido y asegúrese de que las monedas tengan cotización vigente.'
            }

    context = {
        'opciones_monedas': opciones_monedas,
        'resultado': resultado,
        'monto_input': monto_ingresado,
        'moneda_origen_sel': moneda_origen,
        'moneda_destino_sel': moneda_destino,
    }
    return render(request, 'operaciones/simulador.html', context)


def obtener_cliente_activo(request):
    """Devuelve el cliente activo solo si pertenece realmente al usuario autenticado."""
    clientes = list(
        Cliente.objects.filter(
            usuarios_asociados__usuario=request.user
        )
    )

    if not clientes:
        return None

    cliente_id = request.session.get('ge_active_client')

    cliente = next(
        (c for c in clientes if str(c.id) == str(cliente_id)),
        clientes[0],
    )
    request.session['ge_active_client'] = str(cliente.id)

    return cliente


TRANSACCIONES_POR_PAGINA = 20
PAGINAS_A_CADA_LADO = 2
PAGINAS_EN_EXTREMOS = 1


@login_required
@require_GET
def historial_transacciones(request):
    """Lista, en modo solo lectura, las transacciones del cliente activo."""
    cliente = obtener_cliente_activo(request)
    if cliente is None:
        return redirect('convertirse_en_cliente')

    transacciones = Transaccion.objects.filter(cliente=cliente).select_related(
        'usuario', 'moneda', 'medio_pago', 'cajero'
    )

    form = FiltroHistorialForm(request.GET or None, transacciones=transacciones)
    if form.is_bound:
        form.is_valid()
    filtradas = form.filtrar(transacciones).order_by('-fecha')

    page_obj = Paginator(filtradas, TRANSACCIONES_POR_PAGINA).get_page(request.GET.get('page'))

    context = {
        'cliente': cliente,
        'form': form,
        'page_obj': page_obj,
        'rango_paginas': list(page_obj.paginator.get_elided_page_range(
            page_obj.number, on_each_side=PAGINAS_A_CADA_LADO, on_ends=PAGINAS_EN_EXTREMOS
        )),
        'total': page_obj.paginator.count,
        'hay_filtros': any(v for k, v in request.GET.items() if k != 'page'),
        'menu_sections': get_menu_sections(
            resolve_user_role(request), cliente, is_authenticated=True, roles=resolve_user_roles(request)
        ),
    }
    return render(request, 'operaciones/historial.html', context)


@login_required
def operar(request):
    """Permite al usuario simular y confirmar operaciones entre cualquier par de monedas."""
    cliente = obtener_cliente_activo(request)

    if not cliente:
        messages.warning(
            request,
            "Debe tener un cliente asociado y seleccionado para realizar operaciones."
        )
        return redirect('dashboard')

    obtener_o_crear_medio_efectivo(cliente=cliente, usuario=request.user)
    simulacion = None

    if request.method == 'POST':
        form = OperacionForm(request.POST, cliente=cliente)
        # La simulación no requiere medio de pago; se valida al confirmar.
        form.fields['medio_pago'].required = False

        if form.is_valid():
            accion = request.POST.get('accion')
            moneda_origen = form.cleaned_data['moneda_origen']
            moneda_destino = form.cleaned_data['moneda_destino']
            monto = form.cleaned_data['monto']
            medio_pago = form.cleaned_data.get('medio_pago')

            if accion == 'simular':
                try:
                    simulacion = simular_operacion(
                        cliente=cliente,
                        moneda_origen=moneda_origen,
                        moneda_destino=moneda_destino,
                        monto=monto,
                    )
                except ValidationError as error:
                    form.add_error(None, error.message if hasattr(error, 'message') else str(error))

            elif accion == 'confirmar':
                tasa_id = request.POST.get('tasa_id_simulada')

                if not medio_pago:
                    form.add_error('medio_pago', 'Debe seleccionar un medio de pago.')
                    try:
                        simulacion = simular_operacion(
                            cliente=cliente,
                            moneda_origen=moneda_origen,
                            moneda_destino=moneda_destino,
                            monto=monto,
                        )
                    except ValidationError as error:
                        form.add_error(None, error.message if hasattr(error, 'message') else str(error))

                elif not tasa_id:
                    form.add_error(None, "Debe simular la operación antes de confirmarla.")
                else:
                    try:
                        time.sleep(10)

                        transaccion = crear_transaccion(
                            usuario=request.user,
                            cliente=cliente,
                            moneda_origen=moneda_origen,
                            moneda_destino=moneda_destino,
                            monto=monto,
                            medio_pago=medio_pago,
                            tasa_id_simulada=tasa_id,
                        )

                        messages.success(request, "La operación fue registrada correctamente.")
                        return redirect('detalle_transaccion', transaccion_id=transaccion.id)

                    except CotizacionDesactualizada as error:
                        transaccion_cancelada = registrar_transaccion_cancelada(
                            usuario=request.user,
                            cliente=cliente,
                            moneda_origen=moneda_origen,
                            moneda_destino=moneda_destino,
                            monto=monto,
                            medio_pago=medio_pago,
                        )

                        context_cancelado = {
                            'cliente': cliente,
                            'transaccion': transaccion_cancelada,
                            'motivo': str(error),
                            'par_monedas': f"{moneda_origen} → {moneda_destino}",
                        }
                        return render(request, 'operaciones/operacion_cancelada.html', context_cancelado)

                    except ValidationError as error:
                        form.add_error(None, error.message if hasattr(error, 'message') else str(error))

        elif request.POST.get('accion') == 'confirmar' and request.POST.get('tasa_id_simulada'):
            moneda_origen = form.cleaned_data.get('moneda_origen')
            moneda_destino = form.cleaned_data.get('moneda_destino')
            monto = form.cleaned_data.get('monto')
            if moneda_origen and moneda_destino and monto and not form.errors.get('monto') and not form.errors.get('moneda_destino'):
                try:
                    simulacion = simular_operacion(
                        cliente=cliente,
                        moneda_origen=moneda_origen,
                        moneda_destino=moneda_destino,
                        monto=monto,
                    )
                except ValidationError:
                    pass
    else:
        form = OperacionForm(
            cliente=cliente,
            initial={'moneda_origen': 'PYG', 'moneda_destino': 'USD'}
        )

    context = {
        'form': form,
        'cliente': cliente,
        'simulacion': simulacion,
    }
    return render(request, 'operaciones/operar.html', context)

@login_required
def detalle_transaccion(request, transaccion_id):
    cliente = obtener_cliente_activo(request)
    if not cliente:
        messages.warning(request, "Debe tener un cliente activo.")
        return redirect('dashboard')

    transaccion = get_object_or_404(
        Transaccion.objects.select_related('cliente', 'usuario', 'moneda', 'medio_pago'),
        id=transaccion_id,
        cliente=cliente,
    )

    factura = getattr(transaccion, 'factura', None)

    if (
        factura
        and factura.cdc
        and factura.estado == factura.Estado.EMITIDA
    ):
        try:
            factura = sincronizar_estado_sifen(factura)
        except FacturaSeguraError as exc:
            print('ERROR CONSULTANDO SIFEN:', str(exc), flush=True)

    return render(
        request,
        'operaciones/detalle_transaccion.html',
        {
            'transaccion': transaccion,
            'factura': factura,
            'stripe_publishable_key': settings.STRIPE_PUBLISHABLE_KEY,
        },
    )


@login_required
@require_POST
def iniciar_pago_stripe(request, transaccion_id):
    """Crea un PaymentIntent para una tarjeta previamente guardada en Stripe."""
    cliente = obtener_cliente_activo(request)

    if not cliente:
        return JsonResponse({'error': 'Debe tener un cliente activo.'}, status=400)

    transaccion = get_object_or_404(
        Transaccion.objects.select_related('cliente', 'medio_pago', 'moneda'),
        id=transaccion_id,
        cliente=cliente,
    )

    try:
        payment_intent = crear_payment_intent_tarjeta_guardada(transaccion)
        return JsonResponse({'client_secret': payment_intent.client_secret})

    except ValidationError as error:
        mensaje = error.message if hasattr(error, 'message') else str(error)
        return JsonResponse({'error': mensaje}, status=400)

    except Exception as error:
        print("ERROR PAYMENT INTENT STRIPE:", type(error).__name__, repr(error), flush=True)
        return JsonResponse({'error': 'No se pudo iniciar el pago con Stripe.'}, status=500)


@login_required
def stripe_pago_exitoso(request, transaccion_id):
    cliente = obtener_cliente_activo(request)

    transaccion = get_object_or_404(
        Transaccion,
        id=transaccion_id,
        cliente=cliente,
    )

    messages.info(
        request,
        "Stripe recibió el pago. Estamos verificando la confirmación."
    )
    return redirect('detalle_transaccion', transaccion_id=transaccion.id)


@csrf_exempt
@require_POST
def stripe_webhook(request):
    """Recibe eventos firmados de Stripe y confirma las operaciones pagadas."""
    payload = request.body
    signature = request.META.get('HTTP_STRIPE_SIGNATURE')

    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse(status=500)

    try:
        event = stripe.Webhook.construct_event(
            payload,
            signature,
            settings.STRIPE_WEBHOOK_SECRET,
        )
    except Exception as error:
        print("ERROR FIRMA WEBHOOK STRIPE:", type(error).__name__, repr(error), flush=True)
        return HttpResponse(status=400)

    if event.type != 'payment_intent.succeeded':
        return HttpResponse(status=200)

    payment_intent = event.data.object
    metadata = payment_intent.metadata.to_dict() if payment_intent.metadata else {}
    transaccion_id = metadata.get('transaccion_id')

    if not transaccion_id:
        return HttpResponse(status=200)

    try:
        transaccion = (
            Transaccion.objects
            .select_related('cliente', 'medio_pago', 'usuario')
            .get(id=transaccion_id)
        )
    except Transaccion.DoesNotExist:
        return HttpResponse(status=404)

    if payment_intent.customer != transaccion.cliente.stripe_customer_id:
        return HttpResponse(status=400)

    if payment_intent.payment_method != transaccion.medio_pago.stripe_payment_method_id:
        return HttpResponse(status=400)

    transaccion.refresh_from_db()

    if transaccion.estado == Transaccion.Estado.PAGADA:
        return HttpResponse(status=200)

    if transaccion.estado != Transaccion.Estado.PENDIENTE:
        return HttpResponse(status=200)

    cambiar_estado_transaccion(
        transaccion=transaccion,
        nuevo_estado=Transaccion.Estado.PAGADA,
        usuario=transaccion.usuario,
        motivo="Pago confirmado mediante Stripe Sandbox.",
    )

    print("STRIPE: Transacción", transaccion.id, "confirmada como PAGADA.", flush=True)
    return HttpResponse(status=200)


@login_required
@require_GET
def estado_pago_stripe(request, transaccion_id):
    """Devuelve el estado actual de una transacción perteneciente al cliente activo."""
    cliente = obtener_cliente_activo(request)

    if not cliente:
        return JsonResponse({'error': 'Debe tener un cliente activo.'}, status=400)

    transaccion = get_object_or_404(
        Transaccion,
        id=transaccion_id,
        cliente=cliente,
    )

    return JsonResponse({
        'estado': transaccion.estado,
        'pagada': transaccion.estado == Transaccion.Estado.PAGADA,
    })


@login_required
@require_POST
def confirmar_pago_sipap(request, transaccion_id):
    """Confirma de forma simulada un pago mediante SIPAP."""
    cliente = obtener_cliente_activo(request)

    if not cliente:
        messages.warning(request, "Debe tener un cliente activo.")
        return redirect('dashboard')

    transaccion = get_object_or_404(
        Transaccion.objects.select_related('medio_pago'),
        id=transaccion_id,
        cliente=cliente,
    )

    if transaccion.medio_pago.tipo != 'SIPAP':
        messages.error(request, "El medio de pago de esta operación no es SIPAP.")
        return redirect('detalle_transaccion', transaccion_id=transaccion.id)

    if transaccion.estado != Transaccion.Estado.PENDIENTE:
        messages.warning(request, "La operación ya fue procesada.")
        return redirect('detalle_transaccion', transaccion_id=transaccion.id)

    try:
        cambiar_estado_transaccion(
            transaccion=transaccion,
            nuevo_estado=Transaccion.Estado.PAGADA,
            usuario=request.user,
            motivo="Pago SIPAP confirmado mediante simulación.",
        )
        messages.success(request, "Pago SIPAP confirmado correctamente.")
    except ValidationError as error:
        mensaje = error.message if hasattr(error, 'message') else str(error)
        messages.error(request, mensaje)

    return redirect('detalle_transaccion', transaccion_id=transaccion.id)


@login_required
@require_POST
def confirmar_pago_efectivo(request, transaccion_id):
    """Confirma manualmente la recepción de un pago en efectivo."""
    cliente = obtener_cliente_activo(request)

    if not cliente:
        messages.warning(request, "Debe tener un cliente activo.")
        return redirect('dashboard')

    transaccion = get_object_or_404(
        Transaccion.objects.select_related('medio_pago'),
        id=transaccion_id,
        cliente=cliente,
    )

    if transaccion.medio_pago.tipo != 'EFECTIVO':
        messages.error(request, "El medio de pago de esta operación no es efectivo.")
        return redirect('detalle_transaccion', transaccion_id=transaccion.id)

    if transaccion.estado != Transaccion.Estado.PENDIENTE:
        messages.warning(request, "La operación ya fue procesada.")
        return redirect('detalle_transaccion', transaccion_id=transaccion.id)

    try:
        cambiar_estado_transaccion(
            transaccion=transaccion,
            nuevo_estado=Transaccion.Estado.PAGADA,
            usuario=request.user,
            motivo="Pago en efectivo confirmado manualmente.",
        )
        messages.success(request, "Pago en efectivo confirmado correctamente.")
    except ValidationError as error:
        mensaje = error.message if hasattr(error, 'message') else str(error)
        messages.error(request, mensaje)

    return redirect('detalle_transaccion', transaccion_id=transaccion.id)