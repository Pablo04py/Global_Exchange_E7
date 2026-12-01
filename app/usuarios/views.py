"""Vistas de la aplicación usuarios (perfil, pruebas de rol y logout de Keycloak)."""

from django.shortcuts import render

from django.http import HttpResponse
from .decorators import requiere_rol
from mozilla_django_oidc.views import OIDCLogoutView
from django.conf import settings

from urllib.parse import urlencode
from django.contrib.auth import logout as django_logout
from django.http import HttpResponseRedirect


def perfil(request):
    """Muestra el nombre de usuario y los roles del usuario autenticado.

    Args:
        request: Petición HTTP.

    Returns:
        HttpResponse: Texto con el usuario y sus roles, o un aviso si no inició sesión.
    """
    if not request.user.is_authenticated:
        return HttpResponse("No estás logueado.")
    return HttpResponse(f"Hola {request.user.username}. Tus roles: {request.user.roles}")


@requiere_rol('Cajero')
def zona_cajero(request):
    """Vista de prueba accesible solo para usuarios con rol `Cajero`.

    Args:
        request: Petición HTTP.

    Returns:
        HttpResponse: Mensaje de bienvenida para el cajero.
    """
    return HttpResponse("Bienvenido, sos Cajero. Esta vista es exclusiva para ese rol.")


class KeycloakOIDCLogoutView(OIDCLogoutView):
    """
    Cierre la sesion local de Django y la sesion SSO de Keycloak
    """

    def get_logout_url(self):
        """Construye la URL de logout de Keycloak.

        Incluye el `id_token_hint` (si existe en la sesión) y la redirección
        de vuelta a la página principal del sistema.

        Returns:
            str: URL del endpoint de logout de Keycloak con sus parámetros.
        """

        #Se obtiene la url configurada en OIDC_OP_LOGOUT_ENDPOINT

        logout_url = settings.OIDC_OP_LOGOUT_ENDPOINT

        # Recuperar el ID Token antes de eliminar la sesion
        id_token = self.request.session.get('oidc_id_token')

        # URL de retorno a Global Exchange
        redirect_uri = self.request.build_absolute_uri('/')

        params = {
            'client_id': settings.OIDC_RP_CLIENT_ID,
            'post_logout_redirect_uri': redirect_uri,
        }

        if id_token:
            params['id_token_hint'] = id_token
        return f"{logout_url}?{urlencode(params)}"

    def post(self, request, *args, **kwargs):
        """
        Procesa el logout mediante POST.
        """

        # 1. Construir la URL mientras la sesión sigue activa.
        keycloak_logout_url = self.get_logout_url()

        # 2. Cerrar la sesión local de Django.
        django_logout(request)

        # 3. Redirigir el navegador para cerrar la sesión SSO.
        return HttpResponseRedirect(keycloak_logout_url)
        