"""Atomic one-time opening ledger. Frozen snapshot; never recalculate at deploy."""
import hashlib
import json

from django.db import transaction
from django.utils import timezone
from .launch_manifest import NPC_IDS, OPENING_UNITS, SNAPSHOT_ROSTER

NPC_NAME_PATTERN = r'(^npc|pfc.?npc)'


def eligible_players(Player, alias="default"):
    return Player.objects.using(alias).exclude(pk__in=NPC_IDS).exclude(
        name__iregex=NPC_NAME_PATTERN)


def bootstrap(apps, alias="default", *, opening=None, expected_roster=None,
              excluded_ids=None):
    """Used by the opt-in migration and explicit recovery command.
    Fail closed if there is any pre-existing ledger or an unexpected roster.
    A committed policy v2 is the atomic launch marker.
    """
    opening = OPENING_UNITS if opening is None else opening
    expected_roster = SNAPSHOT_ROSTER if expected_roster is None else expected_roster
    excluded_ids = NPC_IDS if excluded_ids is None else excluded_ids
    Player = apps.get_model("teams", "Player")
    Wallet = apps.get_model("community", "Wallet")
    Policy = apps.get_model("community", "RewardPolicy")
    Txn = apps.get_model("community", "LedgerTransaction")
    Entry = apps.get_model("community", "LedgerEntry")
    with transaction.atomic(using=alias):
        policies = Policy.objects.using(alias)
        baseline = policies.select_for_update().get(pk=1)
        if policies.filter(pk=2).exists():
            return False
        if policies.count() != 1 or Wallet.objects.using(alias).exists() or Txn.objects.using(alias).exists():
            raise RuntimeError("Historical launch requires an unused economy")
        if not set(opening).issubset(expected_roster) or set(expected_roster) & set(excluded_ids):
            raise RuntimeError("Invalid opening manifest")
        if any(type(n) is not int or n <= 0 for n in opening.values()):
            raise RuntimeError("Invalid opening units")
        ids = set(Player.objects.using(alias).exclude(pk__in=excluded_ids).exclude(
            name__iregex=NPC_NAME_PATTERN).values_list("pk", flat=True))
        if not set(expected_roster).issubset(ids):
            raise RuntimeError("Opening roster does not match the approved database")
        policy = policies.create(version=2, effective_at=timezone.now(), initial_units=0,
            **{f.name: getattr(baseline, f.name) for f in Policy._meta.concrete_fields
               if f.name not in {"version", "effective_at", "initial_units"}})
        issuer = Wallet.objects.using(alias).create(key="issuer", kind="issuer",
            balance_units=-sum(opening.values()))
        for player_id in sorted(ids):
            units = opening.get(player_id, 0)
            wallet = Wallet.objects.using(alias).create(key=f"player:{player_id}", kind="player",
                player_id=player_id, balance_units=units)
            if not units:
                continue
            source_id = str(player_id)
            terms = ["mint", "historical_opening", "historical_2026", source_id,
                     policy.pk, None, sorted([(str(issuer.pk), -units), (str(wallet.pk), units)])]
            fingerprint = hashlib.sha256(json.dumps(terms, separators=(",", ":")).encode()).hexdigest()
            posted = Txn.objects.using(alias).create(event_key=f"historical:2026:player:{player_id}",
                fingerprint=fingerprint, kind="mint", reason="historical_opening",
                source_type="historical_2026", source_id=source_id, policy_id=policy.pk)
            Entry.objects.using(alias).bulk_create([
                Entry(transaction_id=posted.pk, wallet_id=issuer.pk, delta_units=-units),
                Entry(transaction_id=posted.pk, wallet_id=wallet.pk, delta_units=units),
            ])
        return True
