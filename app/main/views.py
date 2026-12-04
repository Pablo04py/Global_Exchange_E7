"""Vistas de la aplicación main: dashboard, menú lateral y cliente activo."""

import json
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponseForbidden
from django.conf import settings as django_settings
from django.urls import reverse 

from clientes.models import Cliente, UsuarioCliente

# Mapeo slug de URL -> etiqueta interna de rol
ROLE_SLUGS = {
    "admin": "Administrador General",
    "analista": "Analista Cambiario",
    "cajero": "Cajero",
    "sinrol": "Sin Rol",
}

# Prioridad para resolver el rol real de Keycloak (por si el usuario tiene varios roles)
ROLE_PRIORITY = ["Administrador General", "Analista Cambiario", "Cajero"]


def resolve_keycloak_role(user_roles):
    """Devuelve la etiqueta interna del rol principal según los roles reales de Keycloak."""
    if not user_roles:
        return "Sin Rol"
    for role in ROLE_PRIORITY:
        if role in user_roles:
            return role
    return "Sin Rol"

def resolve_user_role(request):
    """Resuelve el rol del usuario autenticado para armar el menú.

    Orden: override de desarrollo en la sesión (`ge_role`), grupos de Django
    y, por último, roles del token OIDC.

    Args:
        request: Petición HTTP.

    Returns:
        str | None: Etiqueta interna del rol, o `None` si no inició sesión.
    """
    if not request.user.is_authenticated:
        return None

    # Prioridad: si hay override de dev (session), se usa; si no, el rol real de Keycloak
    role = request.session.get('ge_role')
    if not role:
        # 2. Extraer roles desde los Grupos de Django asignados por el backend
        user_roles = list(request.user.groups.values_list('name', flat=True))
        
        # 3. Fallback: buscar en el payload del token OIDC en sesión
        if not user_roles:
            oidc_payload = request.session.get('oidc_access_token_payload', {})
            user_roles = oidc_payload.get('realm_access', {}).get('roles', [])

        role = resolve_keycloak_role(user_roles)
    return role

def resolve_user_roles(request):
    """Devuelve todos los roles funcionales reconocidos del usuario autenticado.

    Usa las mismas fuentes que `resolve_user_role` (override de desarrollo
    `ge_role`, grupos de Django y roles del token OIDC), pero conserva todos
    los roles en orden de prioridad para que un usuario con varios roles
    (por ejemplo, Administrador General y Cajero) vea las opciones de cada uno.

    Args:
        request: Petición HTTP.

    Returns:
        list[str]: Roles reconocidos en orden de `ROLE_PRIORITY`; vacía si no
        inició sesión o no tiene ninguno.
    """
    if not request.user.is_authenticated:
        return []

    override = request.session.get('ge_role')
    if override:
        return [override] if override in ROLE_PRIORITY else []

    user_roles = list(request.user.groups.values_list('name', flat=True))
    if not user_roles:
        oidc_payload = request.session.get('oidc_access_token_payload', {})
        user_roles = oidc_payload.get('realm_access', {}).get('roles', [])
    return [role for role in ROLE_PRIORITY if role in user_roles]

def get_menu_sections(role, active_client, is_authenticated=False, roles=None):
    """
    Construye las secciones del menú lateral según el contexto del usuario.

    El menú considera tanto el rol global obtenido desde Keycloak como
    la existencia de un cliente activo.

    Los usuarios autenticados sin rol global pueden registrarse como
    clientes particulares. Cuando poseen un cliente activo, acceden
    también a las opciones de gestión y operativa correspondientes.

    Args:
        role:
            Rol global funcional del usuario.

        active_client:
            Cliente actualmente seleccionado, o ``None`` cuando no
            existe un cliente activo.

        is_authenticated:
            Indica si existe un usuario autenticado.

        roles:
            Todos los roles del usuario (ver `resolve_user_roles`). Si se
            omite, se usa solo `role`. Con varios roles se agregan las
            secciones de cada uno, sin repetir ítems entre ellas.

    Returns:
        list:
            Lista de secciones e ítems que deben mostrarse en el menú.
    """

    # 1. Menú para Visitantes Públicos (Sin autenticar)
    if not is_authenticated:
        return [
            {
                "label": "Mesa Pública",
                "items": [
                    {"name": "Inicio", "url": "/", "icon": "ti-home"},
                    {"name": "Cotizaciones en Vivo", "url": "/cotizaciones/", "icon": "ti-trending-up"},
                    {"name": "Simulador Divisas", "url": "/operaciones/simulador/", "icon": "ti-chart-bar"},
                ]
            },
            {
                "label": "Información",
                "items": [
                    {"name": "Nuestras Sucursales", "url": "/sucursales/", "icon": "ti-map-pin"},
                    {"name": "Preguntas Frecuentes", "url": "/faq/", "icon": "ti-help"},
                    {"name": "Contacto", "url": "/contacto/", "icon": "ti-headset"},
                ]
            }
        ]

    # 2. Menú base para Usuarios con Rol Operativo
    sections = [
        {
            "label": "General",
            "items": [
                {"name": "Inicio", "url": "/dashboard/", "icon": "ti-layout-dashboard"},
                {"name": "Cotizaciones", "url": "/cotizaciones/", "icon": "ti-trending-up"},
                {"name": "Simulador Divisas", "url": "/operaciones/simulador/", "icon": "ti-chart-bar",},
            ]
        }
    ]

    #Usuario autenticado sin cliente activo puede registrarse como cliente particular
    if not active_client:
        sections.append({
            "label": "Mi Cuenta",
            "items": [
                {"name": "Registrarme como particular", "url": reverse("convertirse_en_cliente"), "icon": "ti-usar-plus"},
                {"name": "Mi Perfil", "url": reverse("perfil"), "icon": "ti-user-circle"},
            ]
        })

    if active_client:
        sections.append({
            "label": "Mi Gestion",
            "items": [
                {"name": "Mis Clientes", "url": reverse("mis_clientes"), "icon": "ti-address-book"},
                {"name": "Medios de Pago", "url": reverse("mpagos:listar"), "icon": "ti-credit-card"},
            ]
        })
    
    if active_client:
        sections.append({
            "label": "Operativa",
            "items": [
                {"name": "Operar / Cambiar Divisas", "url": reverse("operar"), "icon": "ti-arrows-exchange"},
                {"name": "Historial de Operaciones", "url": reverse("historial_transacciones"), "icon": "ti-history"},
                {"name": "Facturas DNIT", "url": reverse("facturacion:lista_facturas"), "icon": "ti-receipt"},
            ]
        })

    roles = roles if roles is not None else [role]
    primera_seccion_de_rol = len(sections)

    # RF30-RF35: Funciones del Cajero
    if "Cajero" in roles:
        sections.append({
            "label": "Gestión de Caja",
            "items": [                
                {"name": "Operar en caja", "url": reverse("caja_buscar_cliente"), "icon": "ti-user-search"},
                {"name": "Historial del día", "url": reverse("caja_historial_dia"), "icon": "ti-history"},
                {"name": "Apertura y Cierre de Caja", "url": reverse("caja:apertura_caja"), "icon": "ti-cash"},
                {"name": "Movimientos de Efectivo", "url": "/caja/movimientos/", "icon": "ti-file-spreadsheet"},
                {"name": "Simulador Divisas", "url": "/operaciones/simulador/", "icon": "ti-chart-bar"},
                {"name": "Medios de Pago", "url": reverse("mpagos:listar"), "icon": "ti-currency-dollar"},
                {"name": "Saldo de caja", "url": reverse("caja_saldo"), "icon": "ti-cash"},
            ]
        })

    # SCRUM-57 (RF42-RF44): transacciones y ganancias de toda la casa de cambio.
    # Una sola sección aunque el usuario sea Administrador y Analista a la vez.
    if "Administrador General" in roles or "Analista Cambiario" in roles:
        sections.append({
            "label": "Transacciones",
            "items": [
                {"name": "Reporte de transacciones y ganancias", "url": reverse("reporte_transacciones"), "icon": "ti-report-money"},
            ]
        })

    # RF10, RF42-RF44, RF47: Funciones del Analista Cambiario
    if "Analista Cambiario" in roles:
        sections.append({
            "label": "Análisis Cambiario",
            "items": [
                {"name": "Ajuste de Tasas", "url": "/operaciones/tasas/", "icon": "ti-currency-dollar"},
                {"name": "Monitoreo de Ganancias", "url": "/ganancias/", "icon": "ti-chart-bar"},
                {"name": "Simulador Divisas", "url": "/operaciones/simulador/", "icon": "ti-chart-bar"},
                {"name": "Medios de Pago", "url": reverse("mpagos:listar"), "icon": "ti-currency-dollar"},
            ]
        })

    # RF7, RF11, RF46-RF48: Funciones de Administración
    if "Administrador General" in roles:
        sections.append({
            "label": "Administración",
            "items": [
                {"name": "Clientes", "url": reverse("lista_clientes"), "icon": "ti-users"},
                {"name": "Nuevo Cliente", "url": reverse("crear_cliente"), "icon": "ti-user-plus"},
                {"name": "Asignar Cliente", "url": reverse("asignar_cliente"), "icon": "ti-link"},
                {"name": "Operaciones con Monedas", "url": "/operaciones/", "icon": "ti-coins"},
                {"name": "Ajuste de Tasas", "url": "/operaciones/tasas/", "icon": "ti-currency-dollar"},
                {"name": "Simulador Divisas", "url": "/operaciones/simulador/", "icon": "ti-chart-bar"},
                {"name": "Medios de Pago", "url": reverse("mpagos:listar"), "icon": "ti-currency-dollar"},
                {"name": "Crear Caja","url": reverse("caja:crear_caja"),"icon": "ti-cash-register"},
                {"name": "Asignar Cajero", "url": reverse("caja:asignar_cajero"), "icon": "ti-user-cog"},
                {"name": "Cajas Bloqueadas", "url": reverse("cajas_bloqueadas"), "icon": "ti-lock"},
                {"name": "Reportes de Caja", "url": reverse("reporte_arqueos"), "icon": "ti-report-analytics"},
                {"name": "Parámetros del Sistema", "url": "/admin/parametros/", "icon": "ti-settings"},
                {"name": "Auditoría de Logs", "url": "/admin/auditoria/", "icon": "ti-shield-check"},
            ]
        })

    # Con varios roles, no repetir en una sección de rol un ítem que ya mostró otra
    urls_de_roles = set()
    for seccion in sections[primera_seccion_de_rol:]:
        seccion["items"] = [item for item in seccion["items"] if item["url"] not in urls_de_roles]
        urls_de_roles.update(item["url"] for item in seccion["items"])

    return sections


def dashboard(request):
    """Muestra el dashboard principal adaptado al rol del usuario.

    El rol se resuelve en este orden: override de desarrollo en la sesión
    (`ge_role`), grupos de Django y, por último, roles del token OIDC.
    También carga los clientes asociados y fija el cliente activo en la
    sesión (`ge_active_client`).

    Args:
        request: Petición HTTP.

    Returns:
        HttpResponse: Plantilla `dashboard.html` con tarjetas, menú y clientes.
    """
    is_auth = request.user.is_authenticated
    role = resolve_user_role(request)

    associated_clients = []
    
    if is_auth:
        asociaciones = (
            UsuarioCliente.objects
            .select_related('cliente')
            .filter(usuario=request.user)
        )

        associated_clients = [
            {
                "id": str(asociacion.cliente.id),
                "name": asociacion.cliente.nombre_o_denominacion,
                "category": asociacion.cliente.get_categoria_display(),
                "role": asociacion.rol_cliente,
                "role_label": asociacion.get_rol_cliente_display(),
            }
            for asociacion in asociaciones
        ]

    active_client_id = request.session.get('ge_active_client')
    valid_ids = [c['id'] for c in associated_clients]

    # Asigna primer cliente de la lista si no hay activo o si el activo guardado en sesión no le pertenece
    if (not active_client_id or active_client_id not in valid_ids) and associated_clients:
        active_client_id = associated_clients[0]['id']
        request.session['ge_active_client'] = active_client_id

    active_client = next((c for c in associated_clients if c['id'] == active_client_id), None)

    if not is_auth:
        user_role_label = "Visitante"

    elif role != "Sin Rol":
        user_role_label = role

    elif active_client:
        user_role_label = f"{active_client['role_label']} de Cliente"

    else:
        user_role_label = "Cliente sin registrar"

    cards_by_role = {
        "Administrador General": [
            {"label": "Transacciones hoy", "value": "142",     "sub": "+12% vs ayer",          "icon": "ti-arrows-right-left", "bg": "#DBEAFE", "color": "#2563EB"},
            {"label": "Clientes activos",  "value": str(len(associated_clients)),   "sub": "8 nuevos esta semana",  "icon": "ti-users",             "bg": "#D1FAE5", "color": "#059669"},
            {"label": "Ganancia del día",  "value": "G. 4,2M", "sub": "en 3 monedas",          "icon": "ti-trending-up",       "bg": "#FEF3C7", "color": "#D97706"},
            {"label": "Cajas abiertas",    "value": "6 / 8",   "sub": "2 pendientes",          "icon": "ti-cash",     "bg": "#EDE9FE", "color": "#7C3AED"},
        ],
        "Analista Cambiario": [
            {"label": "Tasa USD/PYG",      "value": "7.620",   "sub": "Actualizada hace 3min", "icon": "ti-currency-dollar",   "bg": "#DBEAFE", "color": "#2563EB"},
            {"label": "Tasa EUR/PYG",      "value": "8.310",   "sub": "Actualizada hace 3min", "icon": "ti-currency-euro",     "bg": "#D1FAE5", "color": "#059669"},
            {"label": "Clientes vinculados", "value": str(len(associated_clients)), "sub": "Cuentas asociadas", "icon": "ti-address-book", "bg": "#FEF3C7", "color": "#D97706"},
            {"label": "Transacciones",     "value": "142",     "sub": "Procesadas hoy",        "icon": "ti-arrows-right-left", "bg": "#EDE9FE", "color": "#7C3AED"},
        ],
        "Cajero": [
            {"label": "Mi caja",           "value": "Abierta", "sub": "Desde las 08:00",       "icon": "ti-lock-open",         "bg": "#D1FAE5", "color": "#059669"},
            {"label": "Stock USD",         "value": "$ 12.400","sub": "En caja",               "icon": "ti-currency-dollar",   "bg": "#DBEAFE", "color": "#2563EB"},
            {"label": "Transacciones",     "value": "38",      "sub": "En tu turno",           "icon": "ti-arrows-right-left", "bg": "#FEF3C7", "color": "#D97706"},
            {"label": "Diferencia",        "value": "G. 0",    "sub": "Sin discrepancias",     "icon": "ti-check",             "bg": "#D1FAE5", "color": "#059669"},
            {"label": "Clientes vinculados", "value": str(len(associated_clients)), "sub": "En tu cuenta", "icon": "ti-address-book", "bg": "#D1FAE5", "color": "#059669"},
        ],
        "Sin Rol": [],
    }

    default_cards = [
        {"label": "Clientes asociados", "value": str(len(associated_clients)), "sub": "Cuentas vinculadas a tu usuario", "icon": "ti-address-book", "bg": "#DBEAFE", "color": "#2563EB"},
        {"label": "USD/PYG hoy",       "value": "7.620",   "sub": "Tasa de venta",         "icon": "ti-currency-dollar",   "bg": "#D1FAE5", "color": "#059669"},
    ]

    if not is_auth:
        summary_cards = []
    elif role == "Sin Rol" and active_client:
        # Cliente particular sin rol global de Keycloak.
        summary_cards = default_cards
    else:
        summary_cards = cards_by_role.get(role, [])

    # ── Notificación inicial del dashboard ──
    notificacion_inicio = None

    if is_auth:

        ultima_no_leida = (
            request.user.notificaciones
            .filter(leida=False)
            .select_related('notificacion')
            .order_by('-notificacion__fecha_creacion')
            .first()
        )

        if ultima_no_leida:

            ultima_mostrada_id = request.session.get(
                'ge_ultima_notificacion_mostrada'
            )

            if str(ultima_no_leida.id) != ultima_mostrada_id:

                notificacion_inicio = ultima_no_leida

                request.session[
                    'ge_ultima_notificacion_mostrada'
                ] = str(ultima_no_leida.id)



    context = {
        "summary_cards": summary_cards,
        "user_role": role,
        "user_role_label": user_role_label,
        "menu_sections": get_menu_sections(
            role,
            active_client,
            is_authenticated=is_auth,
            roles=resolve_user_roles(request),
        ),
        "associated_clients": associated_clients,
        "active_client": active_client,
    }

    return render(request, 'dashboard.html', context)


# Endpoint AJAX para cambiar de cliente activo (RF9)
@login_required
def select_client(request):
    """Endpoint AJAX para cambiar el cliente activo del usuario.

    Espera un POST con JSON `{"client_id": "<uuid>"}`. Solo permite
    seleccionar clientes asociados al usuario.

    Args:
        request: Petición HTTP (POST con cuerpo JSON).

    Returns:
        JsonResponse: `{"status": "ok"}`, 403 si el cliente no le pertenece
        o 400 si el método no es POST.
    """
    if request.method == "POST":
        data = json.loads(request.body)
        client_id = data.get("client_id")
        if Cliente.objects.filter(id=client_id, usuarios_asociados__usuario=request.user).exists():
            request.session['ge_active_client'] = client_id
            return JsonResponse({"status": "ok"})
        return JsonResponse({"status": "forbidden", "message": "No tiene permisos sobre este cliente"}, status=403)
    return JsonResponse({"status": "error"}, status=400)


# Solo para desarrollo — simular roles sin Keycloak
def set_role(request, role):
    """Cambia el rol simulado del usuario (solo en desarrollo).

    Guarda el rol en la sesión (`ge_role`) para probar el sistema sin
    Keycloak. Devuelve 403 si `DEBUG` está desactivado.

    Args:
        request: Petición HTTP. Acepta `?next=` para la redirección.
        role: Slug del rol (`admin`, `analista`, `cajero` o `sinrol`).

    Returns:
        HttpResponse: Redirección a `next` o a `/dashboard/`.
    """
    if not django_settings.DEBUG:
        return HttpResponseForbidden()

    internal_role = ROLE_SLUGS.get(role)
    if internal_role:
        request.session['ge_role'] = internal_role
    return redirect(request.GET.get('next', '/dashboard/'))