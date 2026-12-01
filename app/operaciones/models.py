"""Modelos de la aplicación operaciones (monedas, tasas de cambio y transacciones)."""

import uuid
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from clientes.models import Cliente


class Moneda(models.Model):
    """Moneda extranjera operada por la casa de cambios."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    codigo = models.CharField(max_length=3, unique=True)  # ISO 4217
    nombre = models.CharField(max_length=50)
    habilitada = models.BooleanField(default=True)

    def __str__(self):
        return self.codigo

    class Meta:
        verbose_name = "Moneda"
        verbose_name_plural = "Monedas"
        ordering = ['codigo']


class TasaDeCambio(models.Model):
    """Tasa de cambio de una moneda respecto al guaraní (PYG)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    moneda = models.ForeignKey(Moneda, on_delete=models.CASCADE, related_name='tasas')
    tasa_base = models.DecimalField(max_digits=12, decimal_places=4)
    margen_compra = models.DecimalField(max_digits=12, decimal_places=4)
    margen_venta = models.DecimalField(max_digits=12, decimal_places=4)
    fecha_vigencia = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Tasa de Cambio"
        verbose_name_plural = "Tasas de Cambio"
        ordering = ['-fecha_vigencia']

    def __str__(self):
        return f"{self.moneda.codigo} @ {self.fecha_vigencia:%d/%m/%Y %H:%M}"

    def calcular_precio_compra(self):
        return self.tasa_base - self.margen_compra

    def calcular_precio_venta(self):
        return self.tasa_base + self.margen_venta


class ConfiguracionComision(models.Model):
    """Comisión vigente según la categoría del cliente."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    categoria = models.CharField(max_length=20, choices=Cliente.Categoria.choices, unique=True)
    porcentaje = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    actualizado_en = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.get_categoria_display()} - {self.porcentaje}%"


class Transaccion(models.Model):
    """Operación de compra, venta o cambio entre divisas realizada en nombre de un cliente."""

    class Tipo(models.TextChoices):
        COMPRA = 'COMPRA', 'Compra'
        VENTA = 'VENTA', 'Venta'
        CAMBIO = 'CAMBIO', 'Cambio de divisas'

    class Dispositivo(models.TextChoices):
        IPHONE = 'IPHONE', 'iPhone'
        IPAD = 'IPAD', 'iPad'
        ANDROID = 'ANDROID', 'Android'
        WINDOWS = 'WINDOWS', 'PC (Windows)'
        MAC = 'MAC', 'Mac'
        LINUX = 'LINUX', 'PC (Linux)'
        OTRO = 'OTRO', 'Otro'

    class Estado(models.TextChoices):
        PENDIENTE = 'PENDIENTE', 'Pendiente'
        PAGADA = 'PAGADA', 'Pagada'
        CANCELADA = 'CANCELADA', 'Cancelada'

    MONEDA_LOCAL = 'PYG'

    class Canal(models.TextChoices):
        WEB = 'WEB', 'Web'
        CAJA = 'CAJA', 'Caja (presencial)'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name='transacciones')
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='transacciones_realizadas'
    )
    cajero = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='transacciones_atendidas'
    )
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    moneda = models.ForeignKey(Moneda, on_delete=models.PROTECT, related_name='transacciones')
    moneda_origen_codigo = models.CharField(max_length=3, blank=True, default='')
    moneda_destino_codigo = models.CharField(max_length=3, blank=True, default='')
    medio_pago = models.ForeignKey('mpagos.MedioPago', on_delete=models.PROTECT, related_name='transacciones')
    monto_pagado = models.DecimalField(max_digits=18, decimal_places=2)
    monto_recibido = models.DecimalField(max_digits=18, decimal_places=2)
    tasa_referencia = models.ForeignKey(TasaDeCambio, on_delete=models.PROTECT, related_name='transacciones')
    tasa_referencia_destino = models.ForeignKey(
        TasaDeCambio, on_delete=models.PROTECT, related_name='transacciones_destino',
        null=True, blank=True
    )
    tasa_aplicada = models.DecimalField(max_digits=18, decimal_places=4)
    categoria_cliente_aplicada = models.CharField(max_length=20, choices=Cliente.Categoria.choices)
    porcentaje_comision = models.DecimalField(max_digits=5, decimal_places=2)
    monto_comision = models.DecimalField(max_digits=18, decimal_places=4)
    moneda_comision = models.CharField(max_length=3)
    facturada = models.BooleanField(default=False)
    dispositivo = models.CharField(max_length=10, choices=Dispositivo.choices, default=Dispositivo.OTRO)
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.PENDIENTE)
    fecha = models.DateTimeField(default=timezone.now)
    canal = models.CharField(max_length=10, choices=Canal.choices, default=Canal.WEB)

    class Meta:
        verbose_name = "Transacción"
        verbose_name_plural = "Transacciones"
        ordering = ['-fecha']
        indexes = [models.Index(fields=['cliente', '-fecha'])]

    def __str__(self):
        return f"{self.descripcion_operacion} - {self.cliente} ({self.fecha:%d/%m/%Y %H:%M})"

    @property
    def moneda_pagada(self):
        if self.moneda_origen_codigo:
            return self.moneda_origen_codigo
        return self.MONEDA_LOCAL if self.tipo == self.Tipo.COMPRA else self.moneda.codigo

    @property
    def moneda_recibida(self):
        if self.moneda_destino_codigo:
            return self.moneda_destino_codigo
        return self.moneda.codigo if self.tipo == self.Tipo.COMPRA else self.MONEDA_LOCAL

    @property
    def descripcion_operacion(self):
        if self.tipo == self.Tipo.CAMBIO:
            return f"Cambio {self.moneda_pagada} → {self.moneda_recibida}"
        return f"{self.get_tipo_display()} {self.moneda.codigo}"


class LogTransaccion(models.Model):
    """Tabla de auditoría inmutable (RNF15)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    transaccion = models.ForeignKey(
        Transaccion,
        on_delete=models.CASCADE,
        related_name='logs'
    )
    estado_anterior = models.CharField(max_length=20)
    estado_nuevo = models.CharField(max_length=20)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='logs_transacciones'
    )
    fecha_hora = models.DateTimeField(auto_now_add=True)
    motivo = models.CharField(max_length=255, blank=True, null=True)

    class Meta:
        verbose_name = "Log de Transacción"
        verbose_name_plural = "Logs de Transacciones"
        ordering = ['-fecha_hora']

    def __str__(self):
        return f"Log {self.transaccion.id}: {self.estado_anterior} -> {self.estado_nuevo}"