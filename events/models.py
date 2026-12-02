import uuid
import random
from decimal import Decimal
from urllib.parse import quote, urlencode

from django.db import models
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max, Q


DEFAULT_TORRE_HALCON_NAME = 'Salón de eventos de la Torre Halcón'
DEFAULT_TORRE_HALCON_ADDRESS = (
    'Av. de los Álamos núm. 9, entre Av. de los Laureles y Av. de las Aralias, '
    'Fracc. La Pradera, Emiliano Zapata, Veracruz'
)
DEFAULT_TORRE_HALCON_MAP_URL = (
    'https://www.google.com/maps/search/?'
    + urlencode({'api': '1', 'query': 'Av. de los Álamos 9, La Pradera, Emiliano Zapata, Veracruz'}, quote_via=quote)
)
LEGACY_EVENT_NAME = 'Comida del Maestro'
CURRENT_EVENT_NAME = 'Desayuno decembrino de la delegación D-I-249'


class Event(models.Model):
    name = models.CharField(max_length=255, unique=True, verbose_name="Nombre del Evento")
    date_label = models.CharField(max_length=255, blank=True, default='', verbose_name="Fecha y Hora")
    location_name = models.CharField(max_length=255, blank=True, default='', verbose_name="Lugar")
    location_address = models.TextField(blank=True, default='', verbose_name="Dirección")
    location_map_url = models.URLField(max_length=500, blank=True, default='', verbose_name="Enlace de Google Maps")
    pass_price = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('350.00'), verbose_name="Precio del Pase")
    is_active = models.BooleanField(default=False, verbose_name="Evento Actual")
    is_archived = models.BooleanField(default=False, verbose_name="Histórico (Solo lectura)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_active', 'is_archived', '-created_at', '-id']

    @classmethod
    def get_active(cls):
        active = (
            cls.objects.filter(is_active=True, is_archived=False).order_by('-id').first()
            or cls.objects.filter(is_archived=False).order_by('-id').first()
            or cls.objects.order_by('-id').first()
        )
        if active is not None:
            return active
        event, _ = cls.objects.get_or_create(
            name=CURRENT_EVENT_NAME,
            defaults={
                'date_label': '',
                'location_name': DEFAULT_TORRE_HALCON_NAME,
                'location_address': DEFAULT_TORRE_HALCON_ADDRESS,
                'location_map_url': DEFAULT_TORRE_HALCON_MAP_URL,
                'pass_price': settings.EVENT_PASS_PRICE,
                'is_active': True,
                'is_archived': False,
            },
        )
        return event

    def effective_map_url(self):
        if self.location_map_url:
            return self.location_map_url
        query = ', '.join(part.strip() for part in (self.location_name, self.location_address) if part and part.strip())
        if not query:
            return ''
        return 'https://www.google.com/maps/search/?' + urlencode({'api': '1', 'query': query}, quote_via=quote)

    def __str__(self):
        suffix = ' (Histórico)' if self.is_archived else (' (Actual)' if self.is_active else '')
        return f"{self.name}{suffix}"


def get_default_event_id():
    return Event.get_active().pk


class GuestRole(models.Model):
    name = models.CharField(max_length=100, unique=True, verbose_name="Nombre del Rol")

    def __str__(self):
        return self.name


class ChatMessage(models.Model):
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, verbose_name="Remitente")
    text = models.TextField(blank=True, null=True, verbose_name="Texto del Mensaje")
    audio_file = models.FileField(upload_to='chat_audios/', blank=True, null=True, verbose_name="Archivo de Audio")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Enviado el")

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.sender.username}: {self.text[:20] if self.text else 'Nota de Audio'}"


class Guest(models.Model):
    GENDER_CHOICES = [
        ('', 'Sin especificar'),
        ('M', 'Hombre'),
        ('F', 'Mujer'),
        ('O', 'Otro'),
    ]
    TYPE_CHOICES = [
        ('holder', 'Titular'),
        ('companion', 'Invitado'),
    ]

    event = models.ForeignKey(
        Event,
        on_delete=models.PROTECT,
        related_name='guests',
        default=get_default_event_id,
        verbose_name="Evento",
    )
    parent = models.ForeignKey('self', on_delete=models.CASCADE, related_name='companions', blank=True, null=True, verbose_name="Titular")
    guest_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='holder', verbose_name="Tipo")
    name = models.CharField(max_length=255, verbose_name="Nombre")
    email = models.EmailField(blank=True, null=True, verbose_name="Correo Electrónico")
    phone = models.CharField(max_length=20, blank=True, null=True, verbose_name="Teléfono")
    passes = models.IntegerField(default=1, verbose_name="Cantidad de Pases")
    role = models.ForeignKey(GuestRole, on_delete=models.PROTECT, null=True, blank=True, verbose_name="Rol/Etiqueta")
    school = models.CharField(max_length=255, blank=True, null=True, verbose_name="Escuela/Servicio")
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, blank=True, default='', verbose_name="Género")
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="Monto Pagado")
    raffle_number = models.IntegerField(blank=True, null=True, verbose_name="Número de Rifa")

    uuid = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    face_descriptor = models.JSONField(blank=True, null=True, verbose_name="Descriptor Facial")
    is_checked_in = models.BooleanField(default=False, verbose_name="¿Asistió?")
    checked_in_at = models.DateTimeField(blank=True, null=True, verbose_name="Fecha de Ingreso")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['event', 'raffle_number'],
                condition=Q(raffle_number__isnull=False),
                name='unique_event_raffle_number',
            ),
        ]

    @property
    def has_face_profile(self):
        return isinstance(self.face_descriptor, list) and len(self.face_descriptor) == 128

    @property
    def balance_due(self):
        pass_price = self.event.pass_price if self.event_id else settings.EVENT_PASS_PRICE
        return max(Decimal(str(pass_price)) - Decimal(str(self.amount_paid)), Decimal('0.00'))

    def save(self, *args, **kwargs):
        if self.event_id is None:
            if self.parent_id is not None:
                self.event_id = self.parent.event_id
            else:
                self.event = Event.get_active()

        if self.raffle_number is not None:
            return super().save(*args, **kwargs)

        # Keep the existing random 1–100 tickets per event, then continue past 100.
        # A unique constraint plus a fresh transaction handles competing inserts.
        for attempt in range(10):
            event_guests = Guest.objects.filter(event_id=self.event_id)
            assigned = set(event_guests.filter(raffle_number__lte=100)
                           .values_list('raffle_number', flat=True))
            available = list(set(range(1, 101)) - assigned)
            self.raffle_number = (random.choice(available) if available else
                                  (event_guests.aggregate(Max('raffle_number'))['raffle_number__max'] or 100) + 1)
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError:
                self.raffle_number = None
                if attempt == 9:
                    raise

    def __str__(self):
        role_name = self.role.name if self.role else "Sin Rol"
        return f"{self.name} - {role_name} (#{self.raffle_number})"


class SatisfactionQuestion(models.Model):
    QUESTION_TYPES = [
        ('rating', 'Calificación 1-5'),
        ('text', 'Respuesta abierta'),
        ('yes_no', 'Sí/No'),
    ]

    text = models.CharField(max_length=255, verbose_name="Pregunta")
    question_type = models.CharField(max_length=20, choices=QUESTION_TYPES, default='rating', verbose_name="Tipo")
    is_active = models.BooleanField(default=True, verbose_name="Activa")
    order = models.PositiveIntegerField(default=0, verbose_name="Orden")

    class Meta:
        ordering = ['order', 'id']

    def __str__(self):
        return self.text


class SatisfactionResponse(models.Model):
    guest = models.ForeignKey(Guest, on_delete=models.CASCADE, related_name='survey_responses', verbose_name="Invitado")
    question = models.ForeignKey(SatisfactionQuestion, on_delete=models.CASCADE, related_name='responses', verbose_name="Pregunta")
    rating = models.PositiveSmallIntegerField(blank=True, null=True, verbose_name="Calificación")
    answer_text = models.TextField(blank=True, verbose_name="Respuesta")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Fecha")

    class Meta:
        unique_together = ('guest', 'question')
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.guest.name} - {self.question.text[:40]}"
