from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from billboard.community_presence import CommunityPresenceReport
from billboard.models import BillboardEntry
from courts.models import Court, CourtComplex


class CourtComplexDetailLiveContextTests(TestCase):
    def setUp(self):
        self.physical = CourtComplex.objects.create(
            name='Ioannina Courts',
            description='A physical venue for focused detail-page tests.',
            latitude='39.665000',
            longitude='20.853000',
        )
        self.virtual = CourtComplex.objects.create(
            name='Online venue',
            description='A non-geolocated venue for focused detail-page tests.',
        )
        self.court = Court.objects.create(number=9071, name='Ioannina Court 1')
        self.physical.courts.add(self.court)

    def test_physical_complex_uses_current_billboard_data_for_that_complex(self):
        here = BillboardEntry.objects.create(
            codename='HERE01',
            action_type='AT_COURTS',
            court_complex=self.physical,
            presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
        )
        arrival = timezone.now() + timedelta(minutes=20)
        going = BillboardEntry.objects.create(
            codename='GOING1',
            action_type='GOING_TO_COURTS',
            court_complex=self.physical,
            scheduled_date=arrival.astimezone(self.physical.get_timezone()).date(),
            arrival_at=arrival,
        )
        CommunityPresenceReport.objects.create(
            court_complex=self.physical,
            reported_count=11,
            confirmation_count=3,
            last_reporter_codename='HERE01',
            confirming_codenames='HERE01,GOING1,OTHER1',
        )
        other_complex = CourtComplex.objects.create(
            name='Other physical venue',
            description='Separate source-isolation test venue.',
            latitude='37.983000',
            longitude='23.727000',
        )
        BillboardEntry.objects.create(
            codename='OTHER1',
            action_type='AT_COURTS',
            court_complex=other_complex,
            presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
        )

        response = self.client.get(reverse('court_complex_detail', args=[self.physical.id]))

        self.assertEqual(response.status_code, 200)
        live = response.context['live_venue']
        self.assertTrue(live['is_physical'])
        self.assertEqual([entry.pk for entry in live['now_here']], [here.pk])
        self.assertEqual([entry.pk for entry in live['going']], [going.pk])
        self.assertEqual(live['community_report'].reported_count, 11)
        self.assertContains(response, 'Players at the courts')
        self.assertContains(response, 'When People Play')
        self.assertContains(response, f'/billboard/api/analytics/court/{self.physical.id}/')
        self.assertContains(response, 'venue-usage-hourly')
        self.assertContains(response, '~11')
        self.assertContains(response, 'Ioannina Court 1')
        self.assertNotContains(response, 'Other physical venue')

    def test_virtual_complex_does_not_receive_the_live_physical_venue_ui(self):
        BillboardEntry.objects.create(
            codename='VIRT01',
            action_type='AT_COURTS',
            court_complex=self.virtual,
            presence_source=BillboardEntry.PRESENCE_SOURCE_MANUAL,
        )

        response = self.client.get(reverse('court_complex_detail', args=[self.virtual.id]))

        self.assertEqual(response.status_code, 200)
        live = response.context['live_venue']
        self.assertFalse(live['is_physical'])
        self.assertEqual(live['now_here'], [])
        self.assertEqual(live['going'], [])
        self.assertContains(response, 'Live physical-presence information is available only')
        self.assertNotContains(response, 'Players at the courts')
        self.assertNotContains(response, 'When People Play')


    def test_legacy_court_list_redirects_to_complex_directory(self):
        self.assertRedirects(self.client.get(reverse('court_list')), reverse('court_complex_list'))

    def test_court_detail_redirect_opens_exact_court_with_description(self):
        self.court.location_description = 'Coarse gravel and deep shade'
        self.court.is_available = False
        self.court.save()
        url = reverse('court_complex_detail', args=[self.physical.pk])
        expected = f'{url}?court={self.court.pk}#court-{self.court.pk}'
        self.assertRedirects(self.client.get(reverse('court_detail', args=[self.court.pk])), expected, fetch_redirect_response=False)
        response = self.client.get(url, {'court': self.court.pk})
        self.assertContains(response, f'id="court-{self.court.pk}" open')
        self.assertContains(response, 'Coarse gravel and deep shade')
        self.assertContains(response, 'Occupied')
        self.assertContains(response, str(self.court.number))

    def test_unassigned_court_is_not_listed_but_old_direct_link_preserves_details(self):
        court = Court.objects.create(number=9072, name='Unassigned legacy court', location_description='Legacy gravel')
        directory = self.client.get(reverse('court_complex_list'))
        self.assertNotContains(directory, court.name)
        page = self.client.get(reverse('court_detail', args=[court.pk]))
        self.assertContains(page, court.name)
        self.assertContains(page, court.location_description)

    def test_shared_court_preserves_links_to_both_complexes(self):
        self.virtual.courts.add(self.court)
        response = self.client.get(reverse('court_detail', args=[self.court.pk]))
        self.assertContains(response, reverse('court_complex_detail', args=[self.physical.pk]))
        self.assertContains(response, reverse('court_complex_detail', args=[self.virtual.pk]))
