from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('annotations', '0004_migrar_estados'),
    ]

    operations = [
        migrations.AlterField(
            model_name='notacomentario',
            name='x',
            field=models.DecimalField(decimal_places=6, max_digits=12),
        ),
        migrations.AlterField(
            model_name='notacomentario',
            name='y',
            field=models.DecimalField(decimal_places=6, max_digits=12),
        ),
        migrations.AlterField(
            model_name='notacomentario',
            name='ancho',
            field=models.DecimalField(decimal_places=6, max_digits=12),
        ),
        migrations.AlterField(
            model_name='notacomentario',
            name='alto',
            field=models.DecimalField(decimal_places=6, max_digits=12),
        ),
    ]
