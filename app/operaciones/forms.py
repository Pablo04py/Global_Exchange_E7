"""Formularios de la aplicación operaciones."""

from decimal import Decimal
import re

from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q
from mpagos.models import MedioPago
from .models import Moneda, TasaDeCambio, Transaccion


def parsear_monto_formateado(valor):
    """Convierte '1.000.000' o '1.000.000,50' a string numérico estándar para DecimalField."""
    if valor is None or isinstance(valor, (int, float, Decimal)):
        return valor

    texto = str(valor).strip().replace(' ', '')
    if not texto:
        return texto

    if ',' in texto:
        texto = texto.replace('.', '').replace(',', '.')
    elif texto.count('.') > 1:
        texto = texto.replace('.', '')
    elif re.match(r'^\d{1,3}\.\d{3}$', texto):
        texto = texto.replace('.', '')

    return texto


class MontoFormateadoField(forms.DecimalField):
    """DecimalField renderizado como texto que acepta separadores de miles con punto."""
    def __init__(self, *args, **kwargs):
        kwargs.setdefault(
            'widget',
            forms.TextInput(attrs={
                'inputmode': 'decimal',
                'autocomplete': 'off',
                'data-format-miles': 'true',
                'placeholder': 'Ej. 1.000.000',
            })
        )
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        return super().to_python(parsear_monto_formateado(value))


def opciones_monedas_operables(incluir_vacio=True):
    """Construye las opciones de monedas disponibles incluyendo PYG."""
    opciones = []
    if incluir_vacio:
        opciones.append(('', 'Seleccione una moneda'))
    opciones.append(('PYG', 'PYG - Guaraní'))
    monedas = Moneda.objects.filter(habilitada=True).exclude(codigo='PYG').order_by('codigo')
    for m in monedas:
        opciones.append((m.codigo, f"{m.codigo} - {m.nombre}"))
    return opciones


class MonedaForm(forms.ModelForm):
    """Formulario de alta y edición de monedas."""
    class Meta:
        model = Moneda
        fields = ['codigo', 'nombre', 'habilitada']


class TasaDeCambioForm(forms.ModelForm):
    """Formulario para registrar una nueva tasa de cambio de una moneda."""
    class Meta:
        model = TasaDeCambio
        fields = ['moneda', 'tasa_base', 'margen_compra', 'margen_venta']


class _MedioPagoChoiceField(forms.ModelChoiceField):
    """Muestra el medio de pago con su número enmascarado (ej. `Tarjeta **** 1234`)."""
    def label_from_instance(self, obj):
        if obj.tipo == 'EFECTIVO':
            return 'Efectivo en caja'

        if obj.tipo == 'TARJETA' and obj.stripe_payment_method_id:
            marca = (obj.marca_tarjeta.title() if obj.marca_tarjeta else 'Tarjeta')
            return f"{marca} {obj.numero_enmascarado}"

        return f"{obj.get_tipo_display()} {obj.numero_enmascarado}"


class _UsuarioChoiceField(forms.ModelChoiceField):
    """Muestra a un usuario por su nombre completo o, si no lo tiene, por su email o `username`."""
    def label_from_instance(self, obj):
        return obj.get_full_name() or obj.email or obj.username


class FiltroHistorialForm(forms.Form):
    """Filtros del historial de transacciones del cliente (solo lectura, vía GET)."""
    SI_NO_CHOICES = [('', 'Todas'), ('si', 'Sí'), ('no', 'No')]

    fecha_desde = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    fecha_hasta = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    hora_desde = forms.TimeField(required=False, widget=forms.TimeInput(attrs={'type': 'time'}))
    hora_hasta = forms.TimeField(required=False, widget=forms.TimeInput(attrs={'type': 'time'}))
    tipo = forms.ChoiceField(choices=[('', 'Todos')] + Transaccion.Tipo.choices, required=False)
    moneda = forms.ChoiceField(choices=[('', 'Todas')], required=False)
    medio_pago = _MedioPagoChoiceField(queryset=MedioPago.objects.none(), required=False, empty_label='Todos')
    monto_pagado_min = forms.DecimalField(required=False, min_value=0)
    monto_pagado_max = forms.DecimalField(required=False, min_value=0)
    monto_recibido_min = forms.DecimalField(required=False, min_value=0)
    monto_recibido_max = forms.DecimalField(required=False, min_value=0)
    facturada = forms.ChoiceField(choices=SI_NO_CHOICES, required=False)
    dispositivo = forms.ChoiceField(choices=[('', 'Todos')] + Transaccion.Dispositivo.choices, required=False)
    cajero = _UsuarioChoiceField(queryset=get_user_model().objects.none(), required=False, empty_label='Todos')
    operado_por = _UsuarioChoiceField(queryset=get_user_model().objects.none(), required=False, empty_label='Todos')
    estado = forms.ChoiceField(choices=[('', 'Todos')] + Transaccion.Estado.choices, required=False)

    RANGOS = [
        ('fecha_desde', 'fecha_hasta'),
        ('hora_desde', 'hora_hasta'),
        ('monto_pagado_min', 'monto_pagado_max'),
        ('monto_recibido_min', 'monto_recibido_max'),
    ]

    def __init__(self, *args, transacciones, **kwargs):
        super().__init__(*args, **kwargs)
        Usuario = get_user_model()

        codigos = set(
            Moneda.objects.filter(transacciones__in=transacciones).values_list('codigo', flat=True)
        )
        codigos.update(
            c for c in transacciones.values_list('moneda_origen_codigo', flat=True) if c
        )
        codigos.update(
            c for c in transacciones.values_list('moneda_destino_codigo', flat=True) if c
        )
        self.fields['moneda'].choices = [('', 'Todas')] + [(c, c) for c in sorted(codigos)]

        self.fields['medio_pago'].queryset = MedioPago.objects.filter(transacciones__in=transacciones).distinct()
        self.fields['cajero'].queryset = Usuario.objects.filter(transacciones_atendidas__in=transacciones).distinct()
        self.fields['operado_por'].queryset = Usuario.objects.filter(
            transacciones_realizadas__in=transacciones
        ).distinct()

    def clean(self):
        cleaned_data = super().clean()
        for campo_desde, campo_hasta in self.RANGOS:
            desde = cleaned_data.get(campo_desde)
            hasta = cleaned_data.get(campo_hasta)
            if desde is not None and hasta is not None and desde > hasta:
                self.add_error(campo_hasta, 'Debe ser mayor o igual que el valor inicial.')
                cleaned_data.pop(campo_desde, None)
        return cleaned_data

    def filtrar(self, transacciones):
        datos = getattr(self, 'cleaned_data', {})
        lookups = {
            'fecha_desde': 'fecha__date__gte',
            'fecha_hasta': 'fecha__date__lte',
            'hora_desde': 'fecha__time__gte',
            'hora_hasta': 'fecha__time__lte',
            'tipo': 'tipo',
            'medio_pago': 'medio_pago',
            'monto_pagado_min': 'monto_pagado__gte',
            'monto_pagado_max': 'monto_pagado__lte',
            'monto_recibido_min': 'monto_recibido__gte',
            'monto_recibido_max': 'monto_recibido__lte',
            'dispositivo': 'dispositivo',
            'cajero': 'cajero',
            'operado_por': 'usuario',
            'estado': 'estado',
        }
        filtros = {
            lookup: datos[campo]
            for campo, lookup in lookups.items()
            if datos.get(campo) not in (None, '')
        }
        if datos.get('facturada'):
            filtros['facturada'] = datos['facturada'] == 'si'

        qs = transacciones.filter(**filtros)

        codigo_moneda = datos.get('moneda')
        if codigo_moneda:
            if codigo_moneda == Transaccion.MONEDA_LOCAL:
                qs = qs.filter(
                    Q(moneda_origen_codigo='PYG')
                    | Q(moneda_destino_codigo='PYG')
                    | Q(moneda_origen_codigo='', tipo__in=[Transaccion.Tipo.COMPRA, Transaccion.Tipo.VENTA])
                )
            else:
                qs = qs.filter(
                    Q(moneda__codigo=codigo_moneda)
                    | Q(moneda_origen_codigo=codigo_moneda)
                    | Q(moneda_destino_codigo=codigo_moneda)
                )
        return qs


class OperacionForm(forms.Form):
    moneda_origen = forms.ChoiceField(
        choices=[],
        label="Moneda que entrega"
    )

    moneda_destino = forms.ChoiceField(
        choices=[],
        label="Moneda que recibe"
    )

    monto = MontoFormateadoField(
        max_digits=18,
        decimal_places=4,
        min_value=Decimal('0.0001'),
        label="Monto a entregar"
    )

    medio_pago = _MedioPagoChoiceField(
        queryset=MedioPago.objects.none(),
        label="Medio de pago",
        empty_label="Seleccione un medio de pago"
    )

    tasa_id_simulada = forms.CharField(
        required=False,
        widget=forms.HiddenInput()
    )

    def __init__(self, *args, cliente=None, **kwargs):
        super().__init__(*args, **kwargs)

        opciones = opciones_monedas_operables(incluir_vacio=True)
        self.fields['moneda_origen'].choices = opciones
        self.fields['moneda_destino'].choices = opciones

        if cliente:
            self.fields['medio_pago'].queryset = (
                MedioPago.objects
                .filter(cliente=cliente, activo=True)
                .filter(
                    Q(tipo__in=['SIPAP', 'EFECTIVO'])
                    | Q(tipo='TARJETA', stripe_payment_method_id__isnull=False)
                )
                .exclude(tipo='TARJETA', stripe_payment_method_id='')
                .order_by('-es_predeterminado', '-creado_en')
            )

    def clean(self):
        cleaned_data = super().clean()
        origen = cleaned_data.get('moneda_origen')
        destino = cleaned_data.get('moneda_destino')
        medio_pago = cleaned_data.get('medio_pago')

        if origen and destino and origen == destino:
            self.add_error('moneda_destino', "La moneda que recibe debe ser distinta a la moneda que entrega.")

        if medio_pago and medio_pago.tipo == 'TARJETA' and origen and origen != Transaccion.MONEDA_LOCAL:
            self.add_error(
                'medio_pago',
                "El pago con tarjeta (Stripe) solo está disponible cuando entrega Guaraníes (PYG). "
                "Para cambiar entre divisas extranjeras seleccione Efectivo o Transferencia SIPAP."
            )

        return cleaned_data


class CajaOperacionForm(OperacionForm):
    """Operación presencial: se selecciona la forma de pago en mostrador."""
    forma_pago = forms.ChoiceField(
        choices=MedioPago.TIPO_CHOICES, initial='EFECTIVO', label="Forma de pago"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        del self.fields['medio_pago']
