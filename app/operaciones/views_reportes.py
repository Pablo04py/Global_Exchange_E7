"""Vistas de reportes de transacciones y ganancias (SCRUM-57).

- **Cliente**: descarga en PDF o Excel del "Historial de Operaciones" del
  cliente seleccionado, con los mismos filtros que la pantalla del historial.
- **Casa de cambio** (Administrador General y Analista Cambiario): reporte de
  todas las transacciones con la ganancia de cada una, la ganancia desglosada
  por moneda y la ganancia global, con descarga en PDF o Excel.

Los filtros son los de `FiltroHistorialForm` (fechas, moneda, tipo, estado y
demás), así el reporte y el historial filtran exactamente igual.
"""

from datetime import date, time

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from main.views import get_menu_sections, resolve_user_role, resolve_user_roles
from usuarios.decorators import requiere_rol

from .exportacion import Columna, Reporte, Seccion, respuesta_excel, respuesta_pdf
from .forms import FiltroHistorialForm
from .ganancias import anotar_ganancia, desglose_por_moneda, ganancia_global
from .models import Transaccion
from .views import (
    PAGINAS_A_CADA_LADO,
    PAGINAS_EN_EXTREMOS,
    TRANSACCIONES_POR_PAGINA,
    obtener_cliente_activo,
)

# Roles que pueden ver el reporte de transacciones y ganancias de la casa (RF10, RF11).
ROLES_REPORTE = ('Administrador General', 'Analista Cambiario')

# Formatos de descarga admitidos: nombre en la URL -> (generador, extensión)
FORMATOS = {
    'pdf': (respuesta_pdf, 'pdf'),
    'excel': (respuesta_excel, 'xlsx'),
}

SIN_DATO = '—'


# --- Utilidades -----------------------------------------------------------

def _nombre_usuario(usuario):
    """Devuelve el nombre completo de un usuario o, si no lo tiene, su nombre de usuario.

    Args:
        usuario: Usuario o `None`.

    Returns:
        str: Nombre a mostrar (`—` si no hay usuario).
    """
    if usuario is None:
        return SIN_DATO
    return usuario.get_full_name() or usuario.username


def _filtrar(request, transacciones):
    """Aplica a las transacciones los filtros que llegan por GET.

    Args:
        request: Petición HTTP con los filtros en el query string.
        transacciones: QuerySet base de `Transaccion`.

    Returns:
        tuple: `(form, QuerySet filtrado)`. Los campos con error se ignoran.
    """
    form = FiltroHistorialForm(request.GET or None, transacciones=transacciones)
    if form.is_bound:
        form.is_valid()  # completa cleaned_data; los campos con error no filtran
    return form, form.filtrar(transacciones)


def filtros_aplicados(form):
    """Describe los filtros con valor válido, para mostrarlos en los archivos descargados.

    Args:
        form: `FiltroHistorialForm` ya validado (o sin datos).

    Returns:
        list[tuple[str, str]]: Pares `(etiqueta, valor)` en el orden del formulario.
    """
    datos = getattr(form, 'cleaned_data', None) or {}
    filtros = []
    for nombre, campo in form.fields.items():
        valor = datos.get(nombre)
        if valor in (None, ''):
            continue
        if isinstance(campo, forms.ModelChoiceField):
            texto = _nombre_usuario(valor) if hasattr(valor, 'get_full_name') else str(valor)
        elif isinstance(campo, forms.ChoiceField):
            texto = str(dict(campo.choices).get(valor, valor))
        elif isinstance(valor, date):
            texto = valor.strftime('%d/%m/%Y')
        elif isinstance(valor, time):
            texto = valor.strftime('%H:%M')
        else:
            texto = str(valor)
        filtros.append((campo.label or nombre.replace('_', ' ').capitalize(), texto))
    return filtros


def _descargar(reporte, formato, prefijo):
    """Genera la descarga del reporte en el formato pedido.

    Args:
        reporte: `Reporte` a exportar.
        formato: `pdf` o `excel` (validado antes con `_validar_formato`).
        prefijo: Inicio del nombre del archivo.

    Returns:
        HttpResponse: El archivo descargable.
    """
    generador, extension = FORMATOS[formato]
    return generador(reporte, f'{prefijo}_{timezone.localtime():%Y%m%d_%H%M}.{extension}')


def _validar_formato(formato):
    """Corta con 404 si el formato de descarga no es `pdf` ni `excel`.

    Args:
        formato: Formato recibido en la URL.

    Raises:
        Http404: Si el formato no está admitido.
    """
    if formato not in FORMATOS:
        raise Http404('Formato de descarga no admitido.')


# --- Historial del cliente (RF23, RF25) ------------------------------------

COLUMNAS_HISTORIAL = [
    Columna('Fecha y hora', 'fecha', ancho=1.1),
    Columna('Operación', ancho=1.2),
    Columna('Medio de pago', ancho=1.3),
    Columna('Monto pagado', 'numero', ancho=1.1),
    Columna('Moneda pagada', ancho=0.7),
    Columna('Monto recibido', 'numero', ancho=1.1),
    Columna('Moneda recibida', ancho=0.7),
    Columna('Operado por', ancho=1.1),
    Columna('Cajero', ancho=1),
    Columna('Estado', ancho=0.8),
    Columna('Factura', ancho=0.6),
    Columna('Dispositivo', ancho=0.8),
]


def filas_historial(transacciones):
    """Arma las filas del historial del cliente, en el orden de `COLUMNAS_HISTORIAL`.

    Args:
        transacciones: QuerySet de `Transaccion` ya filtrado y ordenado.

    Returns:
        list[list]: Una fila por transacción.
    """
    filas = []
    for t in transacciones:
        medio = f'{t.medio_pago.numero_enmascarado} ({t.medio_pago.get_tipo_display()})'
        filas.append([
            t.fecha, t.descripcion_operacion, medio,
            t.monto_pagado, t.moneda_pagada, t.monto_recibido, t.moneda_recibida,
            _nombre_usuario(t.usuario), _nombre_usuario(t.cajero),
            t.get_estado_display(), 'Sí' if t.facturada else 'No', t.get_dispositivo_display(),
        ])
    return filas


@login_required
@require_GET
def exportar_historial(request, formato):
    """Descarga en PDF o Excel el historial de transacciones del cliente activo.

    Acceso: usuario autenticado con un cliente asociado; sin cliente se lo
    redirige a `convertirse_en_cliente`. Solo se exportan las transacciones
    del cliente activo, con los mismos filtros que la pantalla del historial
    (`historial_transacciones`).

    Args:
        request: Petición HTTP con los filtros del historial en el query string.
        formato: `pdf` o `excel`.

    Returns:
        HttpResponse: El archivo, o una redirección si no hay cliente activo.

    Raises:
        Http404: Si el formato no está admitido.
    """
    _validar_formato(formato)
    cliente = obtener_cliente_activo(request)
    if cliente is None:
        return redirect('convertirse_en_cliente')

    # Límite de seguridad: solo transacciones del cliente activo (asociado al usuario)
    base = Transaccion.objects.filter(cliente=cliente).select_related(
        'usuario', 'moneda', 'medio_pago', 'cajero'
    )
    form, filtradas = _filtrar(request, base)

    reporte = Reporte(
        titulo=f'Historial de transacciones - {cliente.nombre_o_denominacion}',
        filtros=[('Cliente', cliente.nombre_o_denominacion)] + filtros_aplicados(form),
        secciones=[Seccion(
            'Transacciones', COLUMNAS_HISTORIAL, filas_historial(filtradas.order_by('-fecha')),
        )],
    )
    return _descargar(reporte, formato, 'historial_transacciones')


# --- Reporte de la casa de cambio (RF42, RF43, RF44) -----------------------

COLUMNAS_GANANCIAS = [
    Columna('Moneda', ancho=0.8),
    Columna('Nombre', ancho=1.5),
    Columna('Operaciones concretadas', 'numero', decimales=0, ancho=1),
    Columna('Ganancia (Gs)', 'numero', decimales=0, ancho=1.2),
]

COLUMNAS_TRANSACCIONES = [
    Columna('Fecha de operación', 'fecha', ancho=1.1),
    Columna('Cliente', ancho=1.4),
    Columna('Operado por', ancho=1.2),
    Columna('Operación', ancho=1.2),
    Columna('Estado', ancho=0.8),
    Columna('Cliente pagó', 'numero', ancho=1.1),
    Columna('Moneda pagada', ancho=0.7),
    Columna('Cliente recibió', 'numero', ancho=1.1),
    Columna('Moneda recibida', ancho=0.7),
    Columna('Ganancia (Gs)', 'numero', decimales=0, ancho=1),
]


def _reporte_filtrado(request):
    """Arma el formulario y las transacciones de toda la casa, filtradas y con su ganancia.

    Args:
        request: Petición HTTP con los filtros en el query string.

    Returns:
        tuple: `(form, QuerySet)` con la anotación `ganancia`, ordenado de la
        más reciente a la más antigua.
    """
    form, filtradas = _filtrar(request, Transaccion.objects.all())
    detalle = anotar_ganancia(filtradas).select_related(
        'cliente', 'usuario', 'moneda', 'tasa_referencia', 'tasa_referencia_destino'
    ).order_by('-fecha')
    return form, detalle


def ganancia_visible(transaccion):
    """Devuelve la ganancia a mostrar de una transacción: solo las concretadas generan ganancia.

    Args:
        transaccion: `Transaccion` anotada con `ganancia`.

    Returns:
        Decimal | None: La ganancia en PYG si está `PAGADA`; `None` si no.
    """
    if transaccion.estado == Transaccion.Estado.PAGADA:
        return transaccion.ganancia
    return None


def filas_transacciones(transacciones):
    """Arma las filas del detalle del reporte, en el orden de `COLUMNAS_TRANSACCIONES`.

    Args:
        transacciones: QuerySet anotado con `ganancia`.

    Returns:
        list[list]: Una fila por transacción (`—` en la ganancia si no está pagada).
    """
    filas = []
    for t in transacciones:
        ganancia = ganancia_visible(t)
        filas.append([
            t.fecha, t.cliente.nombre_o_denominacion, _nombre_usuario(t.usuario),
            t.descripcion_operacion, t.get_estado_display(),
            t.monto_pagado, t.moneda_pagada, t.monto_recibido, t.moneda_recibida,
            SIN_DATO if ganancia is None else ganancia,
        ])
    return filas


@require_GET
@requiere_rol(*ROLES_REPORTE)
def reporte_transacciones(request):
    """Reporte de transacciones y ganancias de la casa de cambio (solo lectura).

    Muestra la ganancia global y la ganancia por moneda de las transacciones
    filtradas (solo cuentan las concretadas) y, debajo, el detalle paginado de
    todas las transacciones de todos los clientes con la ganancia de cada una.

    Args:
        request: Petición HTTP de un Administrador General o Analista Cambiario.

    Returns:
        HttpResponse: Plantilla `operaciones/reporte_transacciones.html`.
    """
    form, detalle = _reporte_filtrado(request)
    page_obj = Paginator(detalle, TRANSACCIONES_POR_PAGINA).get_page(request.GET.get('page'))
    for transaccion in page_obj:
        transaccion.ganancia_mostrada = ganancia_visible(transaccion)

    return render(request, 'operaciones/reporte_transacciones.html', {
        'form': form,
        'page_obj': page_obj,
        'rango_paginas': list(page_obj.paginator.get_elided_page_range(
            page_obj.number, on_each_side=PAGINAS_A_CADA_LADO, on_ends=PAGINAS_EN_EXTREMOS
        )),
        'total': page_obj.paginator.count,
        'hay_filtros': any(v for k, v in request.GET.items() if k != 'page'),
        'desglose': desglose_por_moneda(detalle),
        'resumen': ganancia_global(detalle),
        # Igual que en arqueos: el reporte es de la casa, no depende del cliente activo
        'menu_sections': get_menu_sections(
            resolve_user_role(request), None, is_authenticated=True, roles=resolve_user_roles(request),
        ),
    })


@require_GET
@requiere_rol(*ROLES_REPORTE)
def exportar_reporte_transacciones(request, formato):
    """Descarga en PDF o Excel el reporte de transacciones y ganancias.

    Usa los mismos filtros que la pantalla. Incluye dos secciones: la ganancia
    por moneda (con la ganancia global al pie) y el detalle de transacciones.
    En el PDF va primero el resumen, como en la pantalla; en el Excel va
    primero la hoja "Transacciones", que es la que se ve al abrir el archivo.

    Args:
        request: Petición HTTP de un Administrador General o Analista Cambiario.
        formato: `pdf` o `excel`.

    Returns:
        HttpResponse: El archivo descargable.

    Raises:
        Http404: Si el formato no está admitido.
    """
    _validar_formato(formato)
    form, detalle = _reporte_filtrado(request)
    total = ganancia_global(detalle)

    ganancias = Seccion(
        'Ganancias por moneda', COLUMNAS_GANANCIAS,
        [[f['moneda'], f['nombre'], f['operaciones'], f['ganancia']] for f in desglose_por_moneda(detalle)],
        pie=['Total', 'Ganancia global', total['operaciones'], total['ganancia']],
        mensaje_vacio='No hay transacciones concretadas con los filtros seleccionados.',
    )
    transacciones = Seccion(
        'Transacciones', COLUMNAS_TRANSACCIONES, filas_transacciones(detalle),
        pie=['Total', '', '', '', '', None, '', None, '', total['ganancia']],
    )
    secciones = [transacciones, ganancias] if formato == 'excel' else [ganancias, transacciones]

    reporte = Reporte(
        titulo='Reporte de transacciones y ganancias',
        filtros=filtros_aplicados(form),
        secciones=secciones,
    )
    return _descargar(reporte, formato, 'reporte_transacciones')
