import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('operaciones', '0007_merge_20261012_0136'),
    ]

    operations = [
        migrations.AddField(
            model_name='transaccion',
            name='moneda_destino_codigo',
            field=models.CharField(blank=True, default='', max_length=3),
        ),
        migrations.AddField(
            model_name='transaccion',
            name='moneda_origen_codigo',
            field=models.CharField(blank=True, default='', max_length=3),
        ),
        migrations.AddField(
            model_name='transaccion',
            name='tasa_referencia_destino',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='transacciones_destino',
                to='operaciones.tasadecambio',
            ),
        ),
        migrations.AlterField(
            model_name='transaccion',
            name='tipo',
            field=models.CharField(
                choices=[
                    ('COMPRA', 'Compra'),
                    ('VENTA', 'Venta'),
                    ('CAMBIO', 'Cambio de divisas'),
                ],
                max_length=10,
            ),
        ),
    ]