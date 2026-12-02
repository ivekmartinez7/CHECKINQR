# Generated manually for safe zero-data-loss multi-event migration.

from decimal import Decimal

import django.db.models.deletion
from django.db import migrations, models
import events.models


def seed_events_and_preserve_existing_guests(apps, schema_editor):
    Event = apps.get_model('events', 'Event')
    Guest = apps.get_model('events', 'Guest')

    current_event, _ = Event.objects.get_or_create(
        name=events.models.CURRENT_EVENT_NAME,
        defaults={
            'date_label': '',
            'location_name': events.models.DEFAULT_TORRE_HALCON_NAME,
            'location_address': events.models.DEFAULT_TORRE_HALCON_ADDRESS,
            'location_map_url': events.models.DEFAULT_TORRE_HALCON_MAP_URL,
            'pass_price': Decimal('350.00'),
            'is_active': True,
            'is_archived': False,
        },
    )
    if not current_event.is_active or current_event.is_archived:
        current_event.is_active = True
        current_event.is_archived = False
        current_event.save(update_fields=['is_active', 'is_archived'])

    # Keep all existing live guests (e.g. the 6 records in Render) in the active Desayuno decembrino event.
    Guest.objects.filter(event__isnull=True).update(event=current_event)

    Event.objects.get_or_create(
        name=events.models.LEGACY_EVENT_NAME,
        defaults={
            'date_label': '18 de junio, 13:00 h',
            'location_name': events.models.DEFAULT_TORRE_HALCON_NAME,
            'location_address': events.models.DEFAULT_TORRE_HALCON_ADDRESS,
            'location_map_url': events.models.DEFAULT_TORRE_HALCON_MAP_URL,
            'pass_price': Decimal('350.00'),
            'is_active': False,
            'is_archived': True,
        },
    )


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0010_guest_face_descriptor'),
    ]

    operations = [
        migrations.CreateModel(
            name='Event',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=255, unique=True, verbose_name='Nombre del Evento')),
                ('date_label', models.CharField(blank=True, default='', max_length=255, verbose_name='Fecha y Hora')),
                ('location_name', models.CharField(blank=True, default='', max_length=255, verbose_name='Lugar')),
                ('location_address', models.TextField(blank=True, default='', verbose_name='Dirección')),
                ('location_map_url', models.URLField(blank=True, default='', max_length=500, verbose_name='Enlace de Google Maps')),
                ('pass_price', models.DecimalField(decimal_places=2, default=Decimal('350.00'), max_digits=10, verbose_name='Precio del Pase')),
                ('is_active', models.BooleanField(default=False, verbose_name='Evento Actual')),
                ('is_archived', models.BooleanField(default=False, verbose_name='Histórico (Solo lectura)')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'ordering': ['-is_active', 'is_archived', '-created_at', '-id'],
            },
        ),
        migrations.AlterField(
            model_name='guest',
            name='raffle_number',
            field=models.IntegerField(blank=True, null=True, verbose_name='Número de Rifa'),
        ),
        migrations.AddField(
            model_name='guest',
            name='event',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='guests',
                to='events.event',
                verbose_name='Evento',
            ),
        ),
        migrations.RunPython(seed_events_and_preserve_existing_guests, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='guest',
            name='event',
            field=models.ForeignKey(
                default=events.models.get_default_event_id,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='guests',
                to='events.event',
                verbose_name='Evento',
            ),
        ),
        migrations.AddConstraint(
            model_name='guest',
            constraint=models.UniqueConstraint(
                condition=models.Q(('raffle_number__isnull', False)),
                fields=('event', 'raffle_number'),
                name='unique_event_raffle_number',
            ),
        ),
    ]
