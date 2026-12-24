from django.core.exceptions import ValidationError
from django.test import TestCase
from community.models import Sponsor
from community.admin import SponsorForm
from community.experience import validate_experience

class ExperienceProfileTests(TestCase):
    def test_partial_profile(self):
        sponsor = Sponsor.objects.create(name="Example", experience_profile={"innovation": 3})
        sponsor.full_clean()
        sponsor.refresh_from_db()
        self.assertEqual(sponsor.experience_profile, {"innovation": 3})
        self.assertEqual(SponsorForm(instance=sponsor).fields["experience_innovation"].initial, 3)

    def test_invalid_values(self):
        for value in ([], {"innovation": True}, {"innovation": 0}, {"unknown": 2}):
            with self.assertRaises(ValidationError):
                validate_experience(value)

    def test_default_unknown(self):
        self.assertEqual(Sponsor(name="Example").experience_profile, {})
