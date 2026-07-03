from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('academic', '0002_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='Grupo',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('nombre', models.CharField(max_length=100)),
                ('descripcion', models.TextField(blank=True)),
                ('materias', models.ManyToManyField(blank=True, related_name='grupos', to='academic.materia')),
            ],
            options={
                'verbose_name_plural': 'Grupos',
                'db_table': 'grupo',
            },
        ),
    ]
