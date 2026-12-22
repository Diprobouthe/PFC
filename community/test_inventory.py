import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from django.conf import settings

from . import inventory_services as stock, discount_redemption as qr
from .models import InventoryItem, InventoryMovement, LedgerTransaction, RewardPolicy, Sponsor, MarketOrder
from .partner_access import configure_access, SESSION_KEY, OWNER_SESSION_KEY
from .services import EconomyError
from .test_market import MarketFixture
from .test_discount_redemption import RedemptionFixture
from .collective_services import start_purchase, respond_invite, contribute
from .tests import award, balance


class InventoryFixture(MarketFixture):
    def setup_inventory(self):
        self.setup_market()
        self.item = stock.create_item(sponsor_id=None, name="Hoodie", variant="L",
            quantity=12, actor_id=self.a.pk)
        stock.link_offer(sponsor_id=None, item_id=self.item.pk, offer_id=self.offer.pk)
        self.offer.refresh_from_db()

    def quantities(self):
        self.item.refresh_from_db()
        self.offer.refresh_from_db()
        return self.item.quantity, self.offer.available_quantity

    def change(self, delta, event_id=None):
        return stock.adjust(sponsor_id=None, item_id=self.item.pk,
            event_id=event_id or uuid.uuid4(), delta=delta, actor_id=self.a.pk)


class InventoryTests(InventoryFixture, TestCase):
    def setUp(self):
        self.setup_inventory()

    def test_purchase_refund_and_delivery_do_not_double_deduct(self):
        ref = uuid.uuid4()
        order = self.buy(order_id=ref)
        self.buy(order_id=ref)
        self.assertEqual(self.quantities(), (11, 1))
        self.close(order, "refund")
        self.close(order, "refund")
        self.assertEqual(self.quantities(), (12, 2))
        self.assertEqual(list(self.item.movements.order_by("created_at").values_list("delta", flat=True)), [12, -1, 1])
        order = self.buy()
        self.close(order)
        self.assertEqual(self.quantities(), (11, 1))

    def test_manual_changes_clamp_allocation_only_when_needed(self):
        event = uuid.uuid4()
        self.change(-1, event)
        self.change(-1, event)
        self.assertEqual(self.quantities(), (11, 2))
        self.change(-10)
        self.assertEqual(self.quantities(), (1, 1))
        self.change(3)
        self.assertEqual(self.quantities(), (4, 1))
        with self.assertRaises(EconomyError):
            self.change(-5)
        with self.assertRaises(EconomyError):
            stock.adjust(sponsor_id=None, item_id=self.item.pk, event_id=uuid.uuid4(), quantity=3, expected=9)
        self.assertEqual(self.quantities(), (4, 1))
        with self.assertRaises(EconomyError):
            stock.allocate(sponsor_id=None, item_id=self.item.pk, quantity=5, expected=1)
        stock.allocate(sponsor_id=None, item_id=self.item.pk, quantity=3, expected=1)
        self.assertEqual(self.quantities(), (4, 3))

    def test_collective_checkout_and_refund(self):
        self.offer.collective_enabled = True
        self.offer.save()
        group, invites = start_purchase(actor_id=self.a.pk, purchase_id=uuid.uuid4(),
            offer_id=self.offer.pk, revision=self.offer.updated_at, recipients=[self.b.pk])
        respond_invite(token=invites[0].token, actor_id=self.b.pk, accept=True)
        contribute(purchase_id=group.pk, actor_id=self.a.pk, units=15000)
        self.assertEqual(self.quantities(), (12, 2))
        group = contribute(purchase_id=group.pk, actor_id=self.b.pk, units=25000)
        self.assertEqual(self.quantities(), (11, 1))
        self.close(group.order, "refund")
        self.assertEqual(self.quantities(), (12, 2))

    def test_allocation_owner_and_offer_editor_guard(self):
        other = Sponsor.objects.create(name="Other stock")
        item = stock.create_item(sponsor_id=other.pk, name="Other", variant="", quantity=9)
        with self.assertRaises(EconomyError):
            stock.link_offer(sponsor_id=None, item_id=item.pk, offer_id=self.offer.pk)
        with self.assertRaises(EconomyError):
            stock.allocate(sponsor_id=other.pk, item_id=self.item.pk, quantity=2, expected=2)
        with self.assertRaises(EconomyError):
            stock.validate_allocation(self.offer, None, 13, "product")
        with self.assertRaises(EconomyError):
            stock.validate_allocation(self.offer, other.pk, 2, "product")
        self.assertEqual(self.quantities(), (12, 2))

    def test_legacy_offer_unchanged_until_linked(self):
        self.offer.inventory_item = None
        self.offer.save()
        self.buy()
        self.assertEqual(self.quantities(), (12, 1))

    def test_private_desk_staff_permissions_and_csrf(self):
        sponsor = Sponsor.objects.create(name="Shop", plan=Sponsor.Plan.ADVANCED)
        configure_access(sponsor, pin="12345678", owner_pin="87654321")
        access = sponsor.partner_access
        private = stock.create_item(sponsor_id=sponsor.pk, name="Private jacket", variant="M", quantity=5,
            image=b"private-photo")
        def login(client, code):
            session = client.session
            session["player_codename"] = code
            session.save()
        manager = Client()
        login(manager, self.ca)
        manager.cookies[settings.LANGUAGE_COOKIE_NAME] = "el"
        page = manager.get(reverse("community:inventory"))
        self.assertContains(page, "Η αποθήκη μου")
        self.assertContains(page, "Hoodie")
        self.assertNotContains(page, "Private jacket")
        self.assertEqual(manager.get(reverse("community:inventory_photo", args=[private.pk])).status_code, 404)
        player = Client()
        login(player, self.cb)
        self.assertEqual(player.get(reverse("community:inventory")).status_code, 404)
        staff = Client()
        url = reverse("community:partner_inventory", args=[access.link_id])
        photo = reverse("community:partner_inventory_photo", args=[access.link_id, private.pk])
        self.assertEqual(staff.get(url).status_code, 404)
        self.assertEqual(staff.get(photo).status_code, 404)
        session = staff.session
        session[SESSION_KEY] = {"link": str(access.link_id), "version": access.version,
            "expires": timezone.now().timestamp()+3600}
        session.save()
        self.assertContains(staff.get(url), "Private jacket")
        self.assertNotContains(staff.get(url), "Hoodie")
        self.assertEqual(staff.get(photo).content, b"private-photo")
        self.assertEqual(staff.post(url, {"action":"create"}).status_code, 404)
        self.assertEqual(staff.post(url, {"action":"adjust","item":str(private.pk),
            "event_id":str(uuid.uuid4()),"delta":-1}).status_code, 302)
        private.refresh_from_db()
        self.assertEqual(private.quantity, 4)
        session = staff.session
        session[OWNER_SESSION_KEY] = {"link": str(access.link_id), "version": access.owner_version,
            "expires": timezone.now().timestamp()+3600}
        session.save()
        self.assertEqual(staff.post(url, {"action":"create","name":"Owner item","variant":"XL",
            "event_id":str(uuid.uuid4()),"quantity":3}).status_code, 302)
        self.assertTrue(InventoryItem.objects.filter(sponsor=sponsor,name="Owner item").exists())
        sponsor.plan = Sponsor.Plan.BASIC
        sponsor.save(update_fields=["plan"])
        self.assertEqual(staff.get(url).status_code, 404)
        self.assertEqual(staff.get(photo).status_code, 404)
        self.assertEqual(staff.post(url, {"action":"adjust","item":str(private.pk),
            "event_id":str(uuid.uuid4()),"delta":-1}).status_code, 404)
        self.assertEqual(staff.post(url, {"action":"create","name":"Blocked",
            "event_id":str(uuid.uuid4()),"quantity":3}).status_code, 404)
        private.refresh_from_db()
        self.assertEqual(private.quantity, 4)
        self.assertNotContains(staff.get(reverse("community:partner", args=[access.link_id])), url)
        self.assertEqual(Sponsor.objects.create(name="New partner").plan, Sponsor.Plan.BASIC)
        strict = Client(enforce_csrf_checks=True)
        login(strict, self.ca)
        self.assertEqual(strict.post(reverse("community:inventory"), {"action":"adjust"}).status_code, 403)


class InventoryDiscountTests(RedemptionFixture, TestCase):
    def setUp(self):
        self.setup_redemption()
        self.item = stock.create_item(sponsor_id=self.sponsors[0].pk, name="Discount item",
            variant="", quantity=5)
        stock.link_offer(sponsor_id=self.sponsors[0].pk, item_id=self.item.pk, offer_id=self.offer.pk)
        self.offer.refresh_from_db()

    def test_selected_offer_signed_and_stock_deducted_once(self):
        access = self.accesses[0]
        token = self.issue()
        with self.assertRaises(EconomyError):
            qr.preview(access_id=access.pk, version=access.version,
                token=qr.token_for(token), offer_id=self.offer2.pk)
        confirmation = qr.preview(access_id=access.pk, version=access.version,
            token=qr.token_for(token), offer_id=self.offer.pk)[3]
        ledger = LedgerTransaction.objects.count()
        self.redeem(confirmation)
        with self.assertRaises(EconomyError):
            self.redeem(confirmation)
        self.item.refresh_from_db()
        self.offer.refresh_from_db()
        self.assertEqual((self.item.quantity, self.offer.available_quantity), (4, 1))
        self.assertEqual(LedgerTransaction.objects.count(), ledger)
        self.assertEqual(self.item.movements.filter(reason="discount").count(), 1)

    def test_staff_price_selection_preserves_linked_stock_redemption(self):
        staff = Client()
        self.staff_login(staff)
        access = self.accesses[0]
        token = self.issue()
        url = reverse("community:partner_discount_preview", args=[access.link_id])
        response = staff.post(url, json.dumps({"token": qr.token_for(token),
            "price_offer_id": str(self.offer.pk)}), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["price_selected"])
        self.assertEqual(data["price_rows"][0]["final"], "6.00")
        self.redeem(data["confirmation"])
        self.item.refresh_from_db()
        self.offer.refresh_from_db()
        self.assertEqual((self.item.quantity, self.offer.available_quantity), (4, 1))

    def test_general_privilege_does_not_invent_sale(self):
        self.use()
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 5)


class InventoryConcurrencyTests(InventoryFixture, TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL required for stock row locks")
        from datetime import timedelta
        RewardPolicy.objects.get_or_create(version=1, defaults={
            "effective_at":timezone.now()-timedelta(days=1)})
        self.setup_inventory()
        stock.adjust(sponsor_id=None, item_id=self.item.pk, event_id=uuid.uuid4(),
            quantity=1, expected=12, actor_id=self.a.pk)

    def test_last_item_manual_sale_and_market_purchase_serialize(self):
        barrier = Barrier(2)
        def run(action):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                action()
                return True
            except EconomyError:
                return False
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(run, [lambda:self.change(-1), lambda:self.buy()]))
        self.assertEqual(sorted(outcomes), [False, True])
        self.assertEqual(self.quantities(), (0, 0))
        self.assertEqual(MarketOrder.objects.count(), int(outcomes[1]))


class InventoryPrizeTests(MarketFixture, TestCase):
    def setUp(self):
        self.setup_market()
        from datetime import timedelta
        from tournaments.models import Tournament, Stage
        self.t = Tournament.objects.create(id=2099, name="Inventory prize fixture",
            format="multi_stage", play_format="doublets", is_melee=True,
            melee_format="doublets", shuffle_players_after_round=True,
            start_date=timezone.now(), end_date=timezone.now()+timedelta(hours=3))
        Stage.objects.create(tournament=self.t, stage_number=1, format="swiss",
            num_qualifiers=1, num_rounds_in_stage=1)
        self.sponsor = Sponsor.objects.create(name="Prize inventory partner")
        configure_access(self.sponsor, pin="82197463")
        self.offer.sponsor = self.sponsor
        self.offer.price_units = 10000
        self.offer.save()
        self.item = stock.create_item(sponsor_id=self.sponsor.pk, name="Prize jacket",
            variant="", quantity=7)
        stock.link_offer(sponsor_id=self.sponsor.pk, item_id=self.item.pk, offer_id=self.offer.pk)
        self.offer.refresh_from_db()

    def test_prize_reservation_and_cancellation(self):
        from .prize_services import reserve_prize, cancel_prize
        award(self.b)
        reserve_prize(tournament=self.t, actor_id=self.b.pk, funding="wallet",
            pool_units=30000, offer_id=self.offer.pk, offer_revision=self.offer.updated_at)
        self.item.refresh_from_db()
        self.offer.refresh_from_db()
        self.assertEqual((self.item.quantity, self.offer.available_quantity), (6, 1))
        # Cancellation must preserve the existing sporting archive guard.
        with self.assertRaises(EconomyError):
            cancel_prize(tournament_id=self.t.pk, actor_id=self.b.pk)
        from tournaments.models import Tournament
        Tournament.objects.filter(pk=self.t.pk).update(is_active=False, is_archived=True)
        cancel_prize(tournament_id=self.t.pk, actor_id=self.b.pk)
        cancel_prize(tournament_id=self.t.pk, actor_id=self.b.pk)
        self.item.refresh_from_db()
        self.offer.refresh_from_db()
        self.assertEqual((self.item.quantity, self.offer.available_quantity), (7, 2))
