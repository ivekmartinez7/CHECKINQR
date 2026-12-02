import json
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, TransactionTestCase, override_settings
from PIL import Image
from django.urls import reverse

from .models import (
    CURRENT_EVENT_NAME,
    LEGACY_EVENT_NAME,
    ChatMessage,
    Event,
    Guest,
    SatisfactionQuestion,
    SatisfactionResponse,
)
from .tickets import whatsapp_phone
from .views import generate_dynamic_token


class CheckInTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('staff', password='safe-password')
        self.user.is_staff = True
        self.user.save(update_fields=['is_staff'])
        self.guest = Guest.objects.create(name='Invitada')
        self.static_url = reverse('api_check_in')
        self.dynamic_url = reverse('api_check_in_dynamic', args=[
            self.guest.uuid, generate_dynamic_token(str(self.guest.uuid))
        ])

    def test_checkin_endpoints_require_a_session_even_with_valid_qr(self):
        self.assertEqual(self.client.post(self.static_url, {'uuid': self.guest.uuid}).status_code, 302)
        self.assertEqual(self.client.post(self.dynamic_url).status_code, 302)
        self.assertEqual(self.client.get(self.dynamic_url).status_code, 302)
        self.assertFalse(Guest.objects.get(pk=self.guest.pk).is_checked_in)

    def test_browser_api_requires_csrf_and_reports_duplicates(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        response = client.post(self.static_url, {'uuid': self.guest.uuid})
        self.assertEqual(response.status_code, 403)
        client.get(reverse('scanner'))
        csrf = client.cookies['csrftoken'].value
        first = client.post(self.static_url, {'uuid': self.guest.uuid}, HTTP_X_CSRFTOKEN=csrf)
        second = client.post(self.static_url, {'uuid': self.guest.uuid}, HTTP_X_CSRFTOKEN=csrf)
        self.assertFalse(first.json()['already_checked'])
        self.assertTrue(second.json()['already_checked'])
        self.assertIsNotNone(Guest.objects.get(pk=self.guest.pk).checked_in_at)

    def test_opening_dynamic_qr_only_previews_and_signed_form_confirms(self):
        self.client.force_login(self.user)
        preview = self.client.get(self.dynamic_url)
        self.assertContains(preview, 'Confirmar llegada')
        self.assertFalse(Guest.objects.get(pk=self.guest.pk).is_checked_in)
        confirmation = preview.context['confirmation_token']
        first = self.client.post(self.dynamic_url, {'confirmation_token': confirmation})
        self.assertFalse(first.context['already_checked'])
        second = self.client.post(self.dynamic_url, {'confirmation_token': confirmation})
        self.assertTrue(second.context['already_checked'])

    def test_signed_confirmation_is_bound_to_staff_and_guest(self):
        other = get_user_model().objects.create_user('other', password='safe-password')
        other.is_staff = True
        other.save(update_fields=['is_staff'])
        self.client.force_login(self.user)
        confirmation = self.client.get(self.dynamic_url).context['confirmation_token']
        self.client.force_login(other)
        invalid_url = reverse('api_check_in_dynamic', args=[self.guest.uuid, 'invalid'])
        result = self.client.post(invalid_url, {'confirmation_token': confirmation})
        self.assertEqual(result.status_code, 400)
        self.assertFalse(Guest.objects.get(pk=self.guest.pk).is_checked_in)

    def test_authenticated_non_staff_cannot_register_an_arrival(self):
        viewer = get_user_model().objects.create_user('viewer', password='safe-password')
        self.client.force_login(viewer)
        self.assertEqual(self.client.post(self.static_url, {'uuid': self.guest.uuid}).status_code, 403)
        self.assertEqual(self.client.post(self.dynamic_url).status_code, 403)
        self.assertEqual(self.client.post(reverse('mobile_checkin'),
                                          json.dumps({'uuid': str(self.guest.uuid)}),
                                          content_type='application/json').status_code, 403)
        self.assertFalse(Guest.objects.get(pk=self.guest.pk).is_checked_in)

    def test_group_post_requires_signed_confirmation(self):
        self.client.force_login(self.user)
        companion = Guest.objects.create(name='Acompañante', parent=self.guest, guest_type='companion')
        url = reverse('group_check_in', args=[self.guest.uuid, generate_dynamic_token(str(self.guest.uuid))])
        self.assertEqual(self.client.post(url, {'guest_id': companion.pk}).status_code, 200)
        self.assertFalse(Guest.objects.get(pk=companion.pk).is_checked_in)
        preview = self.client.get(url)
        token = preview.context['confirmation_token']
        response = self.client.post(url, {'guest_id': companion.pk, 'confirmation_token': token})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Guest.objects.get(pk=companion.pk).is_checked_in)

    def test_mobile_duplicate_response_uses_same_conditional_update(self):
        self.client.force_login(self.user)
        url = reverse('mobile_checkin')
        payload = json.dumps({'uuid': str(self.guest.uuid)})
        first = self.client.post(url, payload, content_type='application/json')
        second = self.client.post(url, payload, content_type='application/json')
        self.assertFalse(first.json()['already_checked'])
        self.assertTrue(second.json()['already_checked'])

    def test_registration_continues_after_first_hundred_raffle_numbers(self):
        Guest.objects.bulk_create([Guest(name=f'Invitado {n}', raffle_number=n)
                                   for n in range(1, 101) if n != self.guest.raffle_number])
        extra = Guest.objects.create(name='Invitada 101')
        self.assertEqual(extra.raffle_number, 101)


@override_settings(PUBLIC_BASE_URL='https://invitaciones.example.org')
class ReleaseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser('admin-test', password='unrelated-test-passphrase')
        cls.staff = User.objects.create_user('staff-test', password='test-passphrase', is_staff=True)
        cls.viewer = User.objects.create_user('viewer-test')
        cls.guest = Guest.objects.create(name='Belén & José', phone='+52 (228) 123-4567', amount_paid=321.04)

    def test_health_robots_and_private_dashboard(self):
        self.assertEqual(self.client.get(reverse('healthz')).json(), {'status': 'ok'})
        self.assertContains(self.client.get(reverse('robots_txt')), 'Disallow: /api/')
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 302)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 403)

    def test_guest_forms_can_save_when_no_roles_exist(self):
        self.client.force_login(self.admin)
        dashboard = reverse('dashboard')
        edit = reverse('edit_guest', args=[self.guest.pk])
        for url in (dashboard, edit):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, '<select id="guest-role" name="role"><option value="">Sin rol</option></select>', html=True)
                self.assertContains(page, 'agregar una etiqueta')

        guest_data = {'name': 'Invitada sin rol', 'role': '', 'passes': '1', 'email': '', 'phone': '', 'school': ''}
        self.assertRedirects(self.client.post(dashboard, guest_data), dashboard)
        self.assertIsNone(Guest.objects.get(name=guest_data['name']).role_id)

        guest_data['name'] = 'Nombre actualizado'
        self.assertRedirects(self.client.post(edit, guest_data), dashboard)
        self.guest.refresh_from_db()
        self.assertEqual(self.guest.name, guest_data['name'])
        self.assertIsNone(self.guest.role_id)

    def test_whatsapp_phone_normalization(self):
        for phone in ('228 123 4567', '+52 (228) 123-4567', '+52 1 228-123-4567'):
            self.assertEqual(whatsapp_phone(phone), '5212281234567')
        self.assertEqual(whatsapp_phone('+1 (212) 555-0100'), '12125550100')
        self.assertEqual(whatsapp_phone('https://example.org'), '')

    def test_dashboard_shares_group_ticket_using_public_origin(self):
        self.guest.passes = 2
        self.guest.save(update_fields=['passes'])
        Guest.objects.create(name='Acompañante', parent=self.guest, guest_type='companion', phone=self.guest.phone)
        self.client.force_login(self.admin)
        response = self.client.get(reverse('dashboard'))
        for guest in response.context['guests']:
            link = urlsplit(guest.whatsapp_link)
            self.assertEqual(link.hostname, 'wa.me')
            self.assertEqual(link.path, '/5212281234567')
            message = parse_qs(link.query)['text'][0]
            self.assertIn('Belén & José', message)
            self.assertIn('Pases del grupo: 2.', message)
            self.assertIn(f'https://invitaciones.example.org/ticket/{self.guest.uuid}/', message)

    def test_wa_preview_is_generic_and_never_marks_attendance(self):
        response = self.client.get(reverse('guest_ticket', args=[self.guest.uuid]), HTTP_USER_AGENT='WhatsApp')
        self.assertContains(response, 'Boleto digital · CheckInQR')
        self.assertNotContains(response, '321.04')
        self.assertIn('noindex', response.headers['X-Robots-Tag'])
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.guest.refresh_from_db()
        self.assertFalse(self.guest.is_checked_in)

    def test_dynamic_qr_is_uncached_square_and_rotates(self):
        url = reverse('qr_code_image', args=[self.guest.uuid])
        with patch('events.views.time.time', return_value=150):
            first = self.client.get(url)
        with patch('events.views.time.time', return_value=165):
            second = self.client.get(url)
        self.assertEqual(first.headers['Content-Type'], 'image/png')
        self.assertIn('no-store', first.headers['Cache-Control'])
        self.assertNotEqual(first.content, second.content)
        image = Image.open(BytesIO(first.content))
        self.assertGreaterEqual(image.width, 240)
        self.assertEqual(image.height, image.width)

    def test_draft_methods_do_not_change_registration(self):
        self.client.force_login(self.admin)
        for name in ('delete_guest', 'reset_checkin', 'resend_email'):
            self.assertEqual(self.client.get(reverse(name, args=[self.guest.pk])).status_code, 405)
        self.assertTrue(Guest.objects.filter(pk=self.guest.pk).exists())

    def test_dashboard_and_ticket_show_only_positive_balances(self):
        self.client.force_login(self.admin)
        dashboard_url = reverse('dashboard')
        ticket_url = reverse('guest_ticket', args=[self.guest.uuid])
        for paid, balance in (('0.00', '350.00'), ('321.04', '28.96'), ('350.00', None), ('375.00', None)):
            with self.subTest(paid=paid):
                self.guest.amount_paid = paid
                self.guest.save(update_fields=['amount_paid'])
                dashboard = self.client.get(dashboard_url)
                ticket = Client().get(ticket_url)
                if balance:
                    self.assertContains(dashboard, f'Saldo pendiente ${balance}', count=1)
                    self.assertContains(ticket, f'Saldo pendiente ${balance} MXN', count=1)
                else:
                    self.assertNotContains(dashboard, 'Saldo pendiente')
                    self.assertNotContains(ticket, 'Saldo pendiente')

    def test_group_ticket_shows_each_outstanding_balance(self):
        Guest.objects.create(name='Pase con anticipo', parent=self.guest, guest_type='companion', amount_paid='175.00')
        Guest.objects.create(name='Pase liquidado', parent=self.guest, guest_type='companion', amount_paid='350.00')

        ticket = self.client.get(reverse('guest_ticket', args=[self.guest.uuid]))
        self.assertContains(ticket, 'Pase liquidado')
        self.assertContains(ticket, 'Saldo pendiente', count=2)
        self.assertContains(ticket, 'Saldo pendiente $28.96 MXN')
        self.assertContains(ticket, 'Saldo pendiente $175.00 MXN')

    def test_staff_chat_protects_writes_and_admin_history(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.staff)
        url = reverse('api_chat_messages')
        self.assertEqual(client.post(url, {'text': '¡Hola!'}).status_code, 403)
        client.get(reverse('scanner'))
        token = client.cookies['csrftoken'].value
        self.assertTrue(client.post(url, {'text': '¡Hola!'}, HTTP_X_CSRFTOKEN=token).json()['success'])
        self.assertEqual(client.delete(url, HTTP_X_CSRFTOKEN=token).status_code, 403)
        self.assertEqual(ChatMessage.objects.count(), 1)

    def test_native_json_and_browser_csrf_are_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        url = reverse('mobile_guest_reset', args=[self.guest.pk])
        self.assertEqual(client.get(url).status_code, 405)
        self.assertEqual(client.post(url).status_code, 415)
        self.assertEqual(client.post(url, '{}', content_type='application/json',
                                     HTTP_ORIGIN='http://testserver').status_code, 403)
        self.assertEqual(client.post(url, '{}', content_type='application/json').status_code, 200)

    def test_invalid_passes_do_not_create_partial_groups(self):
        self.client.force_login(self.admin)
        for passes in ('inválido', '0', '51'):
            response = self.client.post(reverse('dashboard'), {'name': 'Nuevo', 'passes': passes})
            self.assertEqual(response.status_code, 200)
        self.assertEqual(Guest.objects.count(), 1)
        self.assertEqual(self.client.post(reverse('dashboard'), {'name': 'Grupo', 'passes': '2'}).status_code, 302)
        self.assertEqual(Guest.objects.get(name='Grupo').companions.count(), 1)

    def test_invalid_survey_answers_do_not_save_partial_responses(self):
        question = SatisfactionQuestion.objects.filter(question_type='rating').first()
        url = reverse('survey_view', args=[self.guest.uuid])
        self.assertEqual(self.client.post(url, {f'question_{question.pk}': 'fuera de rango'}).status_code, 400)
        self.assertEqual(SatisfactionResponse.objects.count(), 0)

    def test_failed_login_attempts_are_bounded(self):
        cache.clear()
        url = reverse('login')
        for _ in range(12):
            self.assertEqual(self.client.post(url, {'username': 'prueba-ausente', 'password': ''}).status_code, 200)
        self.assertEqual(self.client.post(url, {'username': 'prueba-ausente', 'password': ''}).status_code, 429)
        cache.clear()


class ExecutiveReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('report-admin')

    def setUp(self):
        self.client.force_login(self.admin)

    def test_empty_report_and_json_are_read_only(self):
        SatisfactionQuestion.objects.all().delete()

        page = self.client.get(reverse('executive_report'))
        self.assertContains(page, 'Reporte Ejecutivo')
        self.assertEqual(page.context['summary']['total'], 0)
        data = self.client.get(reverse('executive_report_json')).json()
        self.assertEqual(data['summary']['total_paid'], 0)
        self.assertEqual(data['survey'], [])
        self.assertFalse(SatisfactionQuestion.objects.exists())

    def test_filtered_report_and_export_agree(self):
        Guest.objects.create(name='Invitada', gender='F', school='Escuela de prueba',
                             amount_paid='125.50', is_checked_in=True)
        Guest.objects.create(name='Invitado', gender='M', amount_paid='42.00')
        filters = {'gender': 'F'}

        page = self.client.get(reverse('executive_report'), filters)
        self.assertContains(page, 'Escuela de prueba')
        data = self.client.get(reverse('executive_report_json'), filters).json()
        self.assertEqual(data['filters'], filters)
        self.assertEqual(data['summary'], page.context['summary'])
        self.assertEqual(data['summary']['total'], 1)
        self.assertEqual(data['summary']['attendance_rate'], 100.0)
        self.assertEqual(data['summary']['total_paid'], 125.50)


class FacialCheckInTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('face-admin')
        cls.staff = get_user_model().objects.create_user('face-staff', password='safe-password')
        cls.staff.is_staff = True
        cls.staff.save()

    def _vector(self, base_value):
        return [round(base_value + (i % 5) * 0.001, 6) for i in range(128)]

    def test_guest_face_enrollment_update_and_clear(self):
        self.client.force_login(self.admin)
        descriptor = self._vector(0.1)

        response = self.client.post(reverse('dashboard'), {
            'name': 'Ana Rostro',
            'passes': '1',
            'face_descriptor': json.dumps(descriptor),
        })
        self.assertEqual(response.status_code, 302)
        guest = Guest.objects.get(name='Ana Rostro')
        self.assertTrue(guest.has_face_profile)
        self.assertEqual(len(guest.face_descriptor), 128)

        bad_response = self.client.post(reverse('dashboard'), {
            'name': 'Rostro Invalido',
            'passes': '1',
            'face_descriptor': json.dumps([0.1, 0.2]),
        })
        self.assertEqual(bad_response.status_code, 200)
        self.assertFalse(Guest.objects.filter(name='Rostro Invalido').exists())

        clear_response = self.client.post(reverse('edit_guest', args=[guest.pk]), {
            'name': 'Ana Rostro',
            'passes': '1',
            'clear_face_descriptor': '1',
        })
        self.assertEqual(clear_response.status_code, 302)
        guest.refresh_from_db()
        self.assertFalse(guest.has_face_profile)
        self.assertIsNone(guest.face_descriptor)

    def _vector_at_distance(self, base_vec, distance):
        # Shifting only the first coordinate shifts Euclidean distance by exactly `distance`.
        vec = list(base_vec)
        vec[0] = round(vec[0] + distance, 6)
        return vec

    def test_face_identify_and_checkin_flow(self):
        url = reverse('api_check_in_face')
        target_vec = self._vector(0.25)
        other_vec = self._vector(0.9)
        auto_guest = Guest.objects.create(name='Ana Auto', face_descriptor=target_vec)
        auth_guest = Guest.objects.create(name='Carlos Autorizar', face_descriptor=other_vec)

        # Requires staff auth
        self.assertEqual(
            self.client.post(url, json.dumps({'descriptor': target_vec}), content_type='application/json').status_code,
            302,
        )

        self.client.force_login(self.staff)

        # 1) 90%-100% (d=0.15 -> 97%) auto check-in immediately
        high_probe = self._vector_at_distance(target_vec, 0.15)
        auto_resp = self.client.post(
            url,
            json.dumps({'action': 'identify', 'descriptor': high_probe}),
            content_type='application/json',
        )
        self.assertEqual(auto_resp.status_code, 200)
        auto_data = auto_resp.json()
        self.assertTrue(auto_data['success'])
        self.assertEqual(auto_data['decision'], 'auto_checked_in')
        self.assertGreaterEqual(auto_data['confidence'], 90)
        self.assertFalse(auto_data['already_checked'])
        self.assertEqual(auto_data['guest']['id'], auto_guest.pk)
        auto_guest.refresh_from_db()
        self.assertTrue(auto_guest.is_checked_in)

        # Repeating 90%-100% reports already_checked
        repeat_auto = self.client.post(
            url,
            json.dumps({'action': 'identify', 'descriptor': high_probe}),
            content_type='application/json',
        )
        self.assertEqual(repeat_auto.status_code, 200)
        self.assertTrue(repeat_auto.json()['already_checked'])

        # 2) 75%-89% (d=0.38 -> 83%) requires staff authorization, does NOT auto check-in
        mid_probe = self._vector_at_distance(other_vec, 0.38)
        mid_resp = self.client.post(
            url,
            json.dumps({'action': 'identify', 'descriptor': mid_probe}),
            content_type='application/json',
        )
        self.assertEqual(mid_resp.status_code, 200)
        mid_data = mid_resp.json()
        self.assertTrue(mid_data['success'])
        self.assertEqual(mid_data['decision'], 'require_authorization')
        self.assertGreaterEqual(mid_data['confidence'], 75)
        self.assertLess(mid_data['confidence'], 90)
        self.assertEqual(mid_data['guest']['id'], auth_guest.pk)
        auth_guest.refresh_from_db()
        self.assertFalse(auth_guest.is_checked_in)

        # Authorizing the 75%-89% match checks the guest in
        confirm_resp = self.client.post(
            url,
            json.dumps({'action': 'checkin', 'guest_id': auth_guest.pk, 'descriptor': mid_probe}),
            content_type='application/json',
        )
        self.assertEqual(confirm_resp.status_code, 200)
        self.assertTrue(confirm_resp.json()['success'])
        self.assertFalse(confirm_resp.json()['already_checked'])
        auth_guest.refresh_from_db()
        self.assertTrue(auth_guest.is_checked_in)

        # 3) Below 75% (d=0.52 -> 68%) is rejected and asks to retake image
        low_probe = self._vector_at_distance(other_vec, 0.52)
        low_resp = self.client.post(
            url,
            json.dumps({'action': 'identify', 'descriptor': low_probe}),
            content_type='application/json',
        )
        self.assertEqual(low_resp.status_code, 404)
        low_data = low_resp.json()
        self.assertFalse(low_data['success'])
        self.assertEqual(low_data['decision'], 'retry')
        self.assertLess(low_data['confidence'], 75)

        # Direct checkin attempt with <75% descriptor is rejected with 403
        mismatch = self.client.post(
            url,
            json.dumps({'action': 'checkin', 'guest_id': auth_guest.pk, 'descriptor': low_probe}),
            content_type='application/json',
        )
        self.assertEqual(mismatch.status_code, 403)

    def test_ambiguous_high_confidence_requires_authorization(self):
        self.client.force_login(self.staff)
        url = reverse('api_check_in_face')
        vec_a = self._vector(0.4)
        vec_b = self._vector_at_distance(vec_a, 0.02)
        guest_a = Guest.objects.create(name='Gemelo A', face_descriptor=vec_a)
        Guest.objects.create(name='Gemelo B', face_descriptor=vec_b)

        resp = self.client.post(
            url,
            json.dumps({'action': 'identify', 'descriptor': vec_a}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['decision'], 'require_authorization')
        guest_a.refresh_from_db()
        self.assertFalse(guest_a.is_checked_in)


class MultiEventTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('event-admin', password='safe-password')

    def setUp(self):
        self.client.force_login(self.admin)

    def test_seeded_events_exist_with_expected_defaults(self):
        legacy = Event.objects.get(name=LEGACY_EVENT_NAME)
        current = Event.objects.get(name=CURRENT_EVENT_NAME)
        self.assertTrue(legacy.is_archived)
        self.assertFalse(legacy.is_active)
        self.assertTrue(current.is_active)
        self.assertFalse(current.is_archived)
        self.assertIn('Torre Halcón', current.location_name)
        self.assertEqual(str(current.pass_price), '350.00')

    def test_archived_event_is_strictly_read_only_and_viewable(self):
        legacy = Event.objects.get(name=LEGACY_EVENT_NAME)
        legacy_guest = Guest.objects.create(event=legacy, name='Maestro Histórico', amount_paid='350.00', raffle_number=7)

        # Switch session view to archived Comida del Maestro
        self.assertEqual(
            self.client.post(reverse('switch_event'), {'event_id': str(legacy.pk), 'next': reverse('dashboard')}).status_code,
            302,
        )

        # Viewable in dashboard, report, ticket, and JSON backup
        dash = self.client.get(reverse('dashboard'))
        self.assertContains(dash, 'Maestro Histórico')
        self.assertContains(dash, 'Modo histórico (Solo lectura)')
        self.assertNotContains(dash, 'Agregar Invitado')

        report = self.client.get(reverse('executive_report_json')).json()
        self.assertEqual(report['event']['name'], LEGACY_EVENT_NAME)
        self.assertEqual(report['summary']['total'], 1)

        backup = self.client.get(reverse('export_event_backup_json', args=[legacy.pk]))
        self.assertEqual(backup.status_code, 200)
        backup_data = backup.json()
        self.assertEqual(backup_data['event']['name'], LEGACY_EVENT_NAME)
        self.assertEqual(backup_data['guests_count'], 1)
        self.assertEqual(backup_data['guests'][0]['name'], 'Maestro Histórico')

        # Mutations are blocked on archived event
        self.client.post(reverse('dashboard'), {'name': 'Intruso', 'passes': '1'})
        self.assertFalse(Guest.objects.filter(name='Intruso').exists())

        self.client.post(reverse('edit_guest', args=[legacy_guest.pk]), {'name': 'Modificado', 'passes': '1'})
        legacy_guest.refresh_from_db()
        self.assertEqual(legacy_guest.name, 'Maestro Histórico')

        self.client.post(reverse('delete_guest', args=[legacy_guest.pk]))
        self.assertTrue(Guest.objects.filter(pk=legacy_guest.pk).exists())

        qr_resp = self.client.post(reverse('api_check_in'), {'uuid': str(legacy_guest.uuid)})
        self.assertEqual(qr_resp.status_code, 403)
        legacy_guest.refresh_from_db()
        self.assertFalse(legacy_guest.is_checked_in)

        face_resp = self.client.post(
            reverse('api_check_in_face'),
            json.dumps({'descriptor': [0.1] * 128}),
            content_type='application/json',
        )
        self.assertEqual(face_resp.status_code, 403)

    def test_create_new_clean_event_and_independent_raffle_numbers(self):
        legacy = Event.objects.get(name=LEGACY_EVENT_NAME)
        Guest.objects.create(event=legacy, name='Viejo Rifa 10', raffle_number=10)

        create_resp = self.client.post(reverse('manage_events'), {
            'action': 'create',
            'name': 'Posada D-I-249 2026',
            'date_label': '20 de diciembre, 10:00 h',
            'pass_price': '400.00',
            'location_name': 'Salón Nuevo',
            'location_address': 'Calle Principal 123',
            'set_active': '1',
        })
        self.assertEqual(create_resp.status_code, 302)
        new_event = Event.objects.get(name='Posada D-I-249 2026')
        self.assertTrue(new_event.is_active)
        self.assertEqual(new_event.guests.count(), 0)

        # Dashboard now shows clean event with 0 guests
        dash = self.client.get(reverse('dashboard'))
        self.assertContains(dash, 'Posada D-I-249 2026')
        self.assertNotContains(dash, 'Viejo Rifa 10')

        # Raffle number 10 is allowed again in the new event without colliding with legacy event
        new_guest = Guest.objects.create(event=new_event, name='Nuevo Rifa 10', raffle_number=10, amount_paid='100.00')
        self.assertEqual(new_guest.raffle_number, 10)
        self.assertEqual(str(new_guest.balance_due), '300.00')

    def test_empty_archived_event_allows_one_time_excel_import_without_emails(self):
        legacy = Event.objects.get(name=LEGACY_EVENT_NAME)
        self.assertEqual(legacy.guests.count(), 0)
        self.client.post(reverse('switch_event'), {'event_id': str(legacy.pk), 'next': reverse('dashboard')})

        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Nombre', 'Correo', 'Teléfono', 'Pases', 'Rol', 'Escuela/Servicio', 'Género', 'Monto Pagado'])
        ws.append(['Maestro Respaldo', 'maestro@ejemplo.com', '2281234567', 1, 'Docente', 'Primaria 1', 'M', 350])
        excel_buf = BytesIO()
        wb.save(excel_buf)
        excel_buf.seek(0)
        excel_buf.name = 'respaldo_comida.xlsx'

        with patch('events.views.send_guest_email') as mocked_email:
            resp = self.client.post(reverse('import_excel'), {'excel_file': excel_buf})
        self.assertEqual(resp.status_code, 302)
        mocked_email.assert_not_called()
        self.assertEqual(legacy.guests.count(), 1)
        self.assertEqual(legacy.guests.first().name, 'Maestro Respaldo')

        # Second import into now-populated archived event is blocked
        excel_buf.seek(0)
        excel_buf.name = 'respaldo_comida_2.xlsx'
        self.client.post(reverse('import_excel'), {'excel_file': excel_buf})
        self.assertEqual(legacy.guests.count(), 1)


class EventMigrationTests(TransactionTestCase):
    def test_seed_preserves_existing_guests_in_desayuno_and_leaves_legacy_empty(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate([('events', '0010_guest_face_descriptor')])
        old_apps = executor.loader.project_state([('events', '0010_guest_face_descriptor')]).apps
        OldGuest = old_apps.get_model('events', 'Guest')
        pre_guest = OldGuest.objects.create(name='Invitado Pre-Migracion', amount_paid='350.00')

        executor = MigrationExecutor(connection)
        executor.migrate([('events', '0011_event_and_guest_event')])
        new_apps = executor.loader.project_state([('events', '0011_event_and_guest_event')]).apps
        NewEvent = new_apps.get_model('events', 'Event')
        NewGuest = new_apps.get_model('events', 'Guest')

        current = NewEvent.objects.get(name=CURRENT_EVENT_NAME)
        legacy = NewEvent.objects.get(name=LEGACY_EVENT_NAME)
        migrated_guest = NewGuest.objects.get(pk=pre_guest.pk)
        self.assertEqual(migrated_guest.event_id, current.pk)
        self.assertTrue(current.is_active)
        self.assertFalse(current.is_archived)
        self.assertTrue(legacy.is_archived)
        self.assertEqual(NewGuest.objects.filter(event_id=legacy.pk).count(), 0)


