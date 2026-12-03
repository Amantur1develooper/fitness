from datetime import date, timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Client, Membership, MembershipType, Visit


class FreezeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('admin', password='pass')
        self.client.force_login(self.user)
        self.person = Client.objects.create(full_name='Тест Клиент', phone='0700')
        mtype = MembershipType.objects.create(name='Месяц', visits_number=12,
                                              validity_days=30, price=1000)
        self.today = date(2026, 12, 1)
        self.m = Membership.objects.create(
            client=self.person, membership_type=mtype,
            start_date=self.today, end_date=self.today + timedelta(days=30),
            remaining_visits=12, original_price=1000, paid_amount=1000,
        )
        self.original_end = self.m.end_date

    def _on(self, day):
        return mock.patch('django.utils.timezone.localdate', return_value=day)

    def test_freeze_then_early_unfreeze_extends_by_used_days(self):
        with self._on(self.today):
            self.client.post(reverse('freeze_membership', args=[self.m.pk]), {'freeze_duration': 10})
        self.m.refresh_from_db()
        self.assertTrue(self.m.is_frozen)
        self.assertEqual(self.m.end_date, self.original_end)

        with self._on(self.today + timedelta(days=4)):
            self.client.post(reverse('unfreeze_membership', args=[self.m.pk]))
        self.m.refresh_from_db()
        self.assertFalse(self.m.is_frozen)
        self.assertEqual(self.m.end_date, self.original_end + timedelta(days=4))
        self.assertIsNone(self.m.freeze_start)
        self.assertEqual(self.m.freeze_days, 0)

    def test_auto_unfreeze_extends_by_full_period_even_if_late(self):
        self.m.freeze(7, today=self.today)
        Membership.unfreeze_expired(today=self.today + timedelta(days=20))
        self.m.refresh_from_db()
        self.assertFalse(self.m.is_frozen)
        self.assertEqual(self.m.end_date, self.original_end + timedelta(days=7))

    def test_auto_unfreeze_does_not_trigger_early(self):
        self.m.freeze(7, today=self.today)
        Membership.unfreeze_expired(today=self.today + timedelta(days=6))
        self.m.refresh_from_db()
        self.assertTrue(self.m.is_frozen)

    def test_refreeze_is_rejected(self):
        self.m.freeze(10, today=self.today)
        with self._on(self.today + timedelta(days=5)):
            self.client.post(reverse('freeze_membership', args=[self.m.pk]), {'freeze_duration': 3})
        self.m.refresh_from_db()
        self.assertEqual(self.m.freeze_start, self.today)
        self.assertEqual(self.m.freeze_days, 10)

    def test_visit_blocked_while_frozen(self):
        self.m.freeze(7, today=self.today)
        with self._on(self.today + timedelta(days=1)):
            self.client.post(reverse('client_detail', args=[self.person.pk]),
                             {'mark_visit': '1', 'membership_id': self.m.pk})
        self.m.refresh_from_db()
        self.assertEqual(self.m.remaining_visits, 12)
        self.assertFalse(Visit.objects.exists())

    def test_other_saves_do_not_extend_end_date(self):
        self.m.freeze(5, today=self.today)
        self.m.unfreeze(today=self.today + timedelta(days=5))
        self.m.refresh_from_db()
        end = self.m.end_date
        self.m.remaining_visits -= 1
        self.m.save()
        self.m.refresh_from_db()
        self.assertEqual(self.m.end_date, end)


class CheckAccessTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('admin', password='pass')
        self.client.force_login(self.user)
        self.person = Client.objects.create(full_name='Тест Клиент', phone='0700', card_id='12345')
        mtype = MembershipType.objects.create(name='Месяц', visits_number=12,
                                              validity_days=30, price=1000)
        self.today = date(2026, 12, 1)
        self.m = Membership.objects.create(
            client=self.person, membership_type=mtype,
            start_date=self.today, end_date=self.today + timedelta(days=30),
            remaining_visits=12, original_price=1000, paid_amount=1000,
        )

    def _scan(self, card='12345', day=None):
        with mock.patch('django.utils.timezone.localdate', return_value=day or self.today):
            return self.client.post(reverse('check_access'), {'card_id': card}, follow=True)

    def _messages(self, resp):
        return [str(m) for m in resp.context['messages']]

    def test_access_granted_redirects_to_main(self):
        resp = self._scan()
        self.assertRedirects(resp, reverse('client_list'))
        self.m.refresh_from_db()
        self.assertEqual(self.m.remaining_visits, 11)
        self.assertTrue(Visit.objects.get().success)
        self.assertIn('Вход разрешён', self._messages(resp)[0])

    def test_unknown_card(self):
        resp = self._scan(card='999')
        self.assertRedirects(resp, reverse('client_list'))
        self.assertIn('клиент не найден', self._messages(resp)[0])

    def test_frozen_membership_denied(self):
        self.m.freeze(7, today=self.today)
        resp = self._scan(day=self.today + timedelta(days=2))
        self.m.refresh_from_db()
        self.assertEqual(self.m.remaining_visits, 12)
        self.assertIn('заморожен', self._messages(resp)[0])
        visit = Visit.objects.get()
        self.assertFalse(visit.success)

    def test_expired_freeze_is_unfrozen_on_scan(self):
        self.m.freeze(7, today=self.today)
        resp = self._scan(day=self.today + timedelta(days=7))
        self.m.refresh_from_db()
        self.assertFalse(self.m.is_frozen)
        self.assertEqual(self.m.end_date, self.today + timedelta(days=37))
        self.assertEqual(self.m.remaining_visits, 11)
        self.assertIn('Вход разрешён', self._messages(resp)[0])

    def test_expired_membership_denied(self):
        resp = self._scan(day=self.today + timedelta(days=31))
        self.assertIn('истёк', self._messages(resp)[0])

    def test_get_redirects_to_main(self):
        self.assertRedirects(self.client.get(reverse('check_access')), reverse('client_list'))


class VisitCancelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('admin', password='pass')
        self.client.force_login(self.user)
        self.person = Client.objects.create(full_name='Тест Клиент', phone='0700')
        mtype = MembershipType.objects.create(name='Месяц', visits_number=12,
                                              validity_days=30, price=1000)
        today = date.today()
        self.m = Membership.objects.create(
            client=self.person, membership_type=mtype,
            start_date=today, end_date=today + timedelta(days=30),
            remaining_visits=12, original_price=1000, paid_amount=1000,
        )
        self.url = reverse('client_detail', args=[self.person.pk])

    def _mark(self):
        return self.client.post(self.url, {'mark_visit': '1', 'membership_id': self.m.pk})

    def test_double_click_counts_once(self):
        self._mark()
        self._mark()
        self.m.refresh_from_db()
        self.assertEqual(self.m.remaining_visits, 11)
        self.assertEqual(Visit.objects.count(), 1)

    def test_cancel_visit_returns_lesson(self):
        self._mark()
        visit = Visit.objects.get()
        self.client.post(self.url, {'cancel_visit': '1', 'visit_id': visit.pk})
        self.m.refresh_from_db()
        self.assertEqual(self.m.remaining_visits, 12)
        self.assertFalse(Visit.objects.exists())

    def test_cancel_other_clients_visit_is_ignored(self):
        other = Client.objects.create(full_name='Другой', phone='0701')
        self._mark()
        visit = Visit.objects.get()
        self.client.post(reverse('client_detail', args=[other.pk]),
                         {'cancel_visit': '1', 'visit_id': visit.pk})
        self.assertTrue(Visit.objects.filter(pk=visit.pk).exists())

    def test_history_page_shows_cancel_button(self):
        self._mark()
        resp = self.client.get(self.url)
        self.assertContains(resp, 'name="cancel_visit"')
