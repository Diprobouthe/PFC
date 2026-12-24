from types import SimpleNamespace
from django.test import SimpleTestCase
from .smart_learning import estimate, effective_preferences

class SmartLearningTests(SimpleTestCase):
    def test_requires_variation(self):
        rows = [SimpleNamespace(category_key="food", answers={"clean":"yes"}, personal_score=5)] * 10
        self.assertEqual(estimate(rows), {})

    def test_association_and_shrinkage(self):
        rows = [SimpleNamespace(category_key="food", answers={"clean":"yes"}, personal_score=5)] * 3
        rows += [SimpleNamespace(category_key="food", answers={"clean":"no"}, personal_score=1)] * 3
        learned = estimate(rows)
        self.assertEqual(learned["clean"], {"estimate":3.0,"n":3})
        self.assertEqual(effective_preferences({"clean":1}, learned)["clean"], 1.75)
