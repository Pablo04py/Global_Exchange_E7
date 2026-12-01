from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from clientes.models import Cliente
from usuarios.decorators import requiere_rol

from . import caja_gateway
from .forms import CajaOperacionForm
from .models import Transaccion
from .services import CotizacionDesactualizada, simular_operacion
from .services_caja import operar_en_caja

CAMPOS_BUSQUEDA_CLIENTE = ['nombre_o_denominacion', 'documento']

def _huella(moneda_origen, moneda_destino, monto, forma_pago):
    return f"{moneda_origen}|{moneda_destino}|{format(monto.normalize(), 'f')}|{forma_pago}"

@requiere_rol('Cajero')
def buscar_cliente_caja(request):
    """Paso 1: el cajero busca al cliente que está en el mostrador."""
    try:
        sesion = caja_gateway.obtener_sesion_abierta(request.user)
    except caja_gateway.SesionCajaNoAbierta as e:
        return render(request, 'operaciones/caja_buscar_cliente.html', {'sin_sesion': str(e)})

    q = request.GET.get('q', '').strip()
    clientes = []
    if q:
        filtro = Q()
        for campo in CAMPOS_BUSQUEDA_CLIENTE:
            filtro |= Q(**{f'{campo}__icontains': q})
        clientes = Cliente.objects.filter(filtro)[:20]

    return render(request, 'operaciones/caja_buscar_cliente.html',
                  {'q': q, 'clientes': clientes, 'sesion': sesion})


@requiere_rol('Cajero')
def operar_en_caja_view(request, cliente_id):
    cliente = get_object_or_404(Cliente, id=cliente_id)

    try:
        sesion = caja_gateway.obtener_sesion_abierta(request.user)
    except caja_gateway.SesionCajaNoAbierta as e:
        messages.error(request, str(e))
        return redirect('caja_buscar_cliente')

    simulacion = None

    if request.method == 'POST':
        form = CajaOperacionForm(request.POST, cliente=cliente)
        if form.is_valid():
            moneda_origen = form.cleaned_data['moneda_origen']
            moneda_destino = form.cleaned_data['moneda_destino']
            monto = form.cleaned_data['monto']
            forma_pago = form.cleaned_data['forma_pago']
            accion = request.POST.get('accion')

            if accion == 'simular':
                try:
                    simulacion = simular_operacion(
                        cliente=cliente,
                        moneda_origen=moneda_origen,
                        moneda_destino=moneda_destino,
                        monto=monto,
                    )
                    simulacion['huella'] = _huella(moneda_origen, moneda_destino, monto, forma_pago)
                    simulacion['en_efectivo'] = forma_pago == 'EFECTIVO'
                    simulacion['involucra_pyg'] = Transaccion.MONEDA_LOCAL in (moneda_origen, moneda_destino)
                except ValidationError as e:
                    form.add_error(None, e.message if hasattr(e, 'message') else str(e))

            elif accion == 'confirmar':
                tasa_id = request.POST.get('tasa_id_simulada')
                if not tasa_id:
                    form.add_error(None, "Debe simular la operación antes de confirmarla.")
                elif request.POST.get('huella') != _huella(moneda_origen, moneda_destino, monto, forma_pago):
                    form.add_error(None, "Los datos cambiaron después de simular. Simule de nuevo.")
                else:
                    try:
                        tx = operar_en_caja(
                            request.user,
                            cliente,
                            monto=monto,
                            tasa_id_simulada=tasa_id,
                            forma_pago=forma_pago,
                            moneda_origen=moneda_origen,
                            moneda_destino=moneda_destino,
                        )
                        messages.success(request, "Operación confirmada y registrada en caja.")
                        return redirect('caja_ticket', transaccion_id=tx.id)
                    except CotizacionDesactualizada as e:
                        form.add_error(None, f"{e} (el cliente debe aceptar la nueva cotización)")
                    except caja_gateway.SesionCajaNoAbierta as e:
                        form.add_error(None, str(e))
                    except ValidationError as e:
                        form.add_error(None, e.message if hasattr(e, 'message') else str(e))
    else:
        form = CajaOperacionForm(
            cliente=cliente,
            initial={'moneda_origen': 'PYG', 'moneda_destino': 'USD'}
        )

    return render(request, 'operaciones/caja_operar.html', {
        'form': form, 'cliente': cliente, 'simulacion': simulacion, 'sesion': sesion,
    })

@requiere_rol('Cajero')
def ticket_caja(request, transaccion_id):
    """Comprobante de una operación confirmada por el cajero actual."""
    tx = get_object_or_404(Transaccion, id=transaccion_id,
                           cajero=request.user, canal=Transaccion.Canal.CAJA)
    return render(request, 'operaciones/caja_ticket.html', {'transaccion': tx})


@requiere_rol('Cajero')
def historial_caja_dia(request):
    """Operaciones que el cajero actual confirmó hoy."""
    hoy = timezone.localdate()
    transacciones = (
        Transaccion.objects
        .filter(cajero=request.user, canal=Transaccion.Canal.CAJA, fecha__date=hoy)
        .select_related('cliente', 'moneda', 'medio_pago')
        .order_by('-fecha')
    )
    return render(request, 'operaciones/caja_historial_dia.html', {
        'transacciones': transacciones,
        'total': transacciones.count(),
        'hoy': hoy,
    })

@requiere_rol('Cajero')
def saldo_caja(request):
    """Efectivo actual por moneda de la caja abierta del cajero, con sus últimos movimientos."""
    try:
        sesion = caja_gateway.obtener_sesion_abierta(request.user)
    except caja_gateway.SesionCajaNoAbierta:
        return render(request, 'operaciones/caja_saldo.html', {'sesion': None})

    return render(request, 'operaciones/caja_saldo.html', {
    'sesion': sesion,
    'resumen': caja_gateway.obtener_resumen(sesion),
    'movimientos': sesion.movimientos.select_related('transaccion__cliente')[:30],
    })