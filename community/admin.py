"""Restricted administration of Market roles, never direct wallet editing."""
from django import forms
from django.contrib import admin
from django.urls import reverse
from urllib.parse import urlencode

from teams.models import Player
from .market_permissions import configured_role, legacy_role_ids, Role
from .models import MarketPermission, Sponsor, Wallet
from .services import EconomyError, UNITS_PER_CREDIT, sponsor_wallet
from decimal import Decimal
from django.db import transaction
from .task_services import require_pilot


class MarketPermissionForm(forms.ModelForm):
    class Meta:
        model = MarketPermission
        fields = ("player", "role")

    def clean(self):
        data = super().clean()
        player = self.instance.player if self.instance.pk else data.get("player")
        if player and data.get("role") in (Role.OPERATOR, Role.MANAGER):
            try:
                require_pilot(player.pk)
            except EconomyError:
                self.add_error("role", "This player is not currently eligible for the Community economy.")
        return data


@admin.register(MarketPermission)
class MarketPermissionAdmin(admin.ModelAdmin):
    form = MarketPermissionForm
    fields = ("player", "role", "updated_by", "updated_at")
    readonly_fields = ("updated_by", "updated_at")
    autocomplete_fields = ("player",)
    list_display = ("player", "role", "updated_by", "updated_at")
    list_filter = ("role",)
    list_select_related = ("player", "updated_by")
    search_fields = ("player__name",)
    ordering = ("player__name",)
    actions = None
    change_list_template = "admin/community/marketpermission/change_list.html"

    def get_readonly_fields(self, request, obj=None):
        return (*self.readonly_fields, "player") if obj else self.readonly_fields

    # Staff status and ordinary model permissions are not sufficient to grant
    # a role that can control the community Treasury.
    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        # Deleting an explicit NONE could resurrect an environment grant.
        return False

    def save_model(self, request, obj, form, change):
        if change:
            old = MarketPermission.objects.select_for_update().get(pk=obj.pk)
            before = old.role
        else:
            before = configured_role(obj.player_id)
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
        obj._role_transition = f"Market role: {before} → {obj.role}"

    def log_addition(self, request, obj, message):
        return super().log_addition(request, obj, obj._role_transition)

    def log_change(self, request, obj, message):
        return super().log_change(request, obj, obj._role_transition)

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_permission(request):
            return super().changelist_view(request, extra_context)
        managers = legacy_role_ids("COMMUNITY_MARKET_MANAGER_IDS")
        operators = legacy_role_ids("COMMUNITY_MARKET_OPERATOR_IDS")
        add_url = reverse("admin:community_marketpermission_add")
        legacy = [{
            "name": player.name,
            "role": Role.MANAGER.label if player.pk in managers else Role.OPERATOR.label,
            "url": add_url + "?" + urlencode({"player": player.pk}),
        } for player in Player.objects.filter(pk__in=managers | operators)
             .exclude(market_permission__isnull=False).order_by("name", "pk")]
        context = dict(extra_context or {}, legacy_market_permissions=legacy)
        return super().changelist_view(request, context)


@admin.register(Sponsor)
class SponsorAdmin(admin.ModelAdmin):
    """Create and deactivate partner identities without editing CB balances."""
    fields = ("name", "is_active", "wallet_balance", "created_at", "updated_at")
    readonly_fields = ("wallet_balance", "created_at", "updated_at")
    list_display = ("name", "is_active", "wallet_balance", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("name",)
    actions = None

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("wallet")

    @admin.display(description="Wallet balance (CB)")
    def wallet_balance(self, obj):
        if not obj or not obj.pk:
            return "0"
        try:
            return f"{Decimal(obj.wallet.balance_units) / UNITS_PER_CREDIT:f}"
        except Wallet.DoesNotExist:
            return "Not provisioned"

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        sponsor_wallet(obj.pk)
