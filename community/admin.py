"""Restricted administration of Market roles, never direct wallet editing."""
from django import forms
from django.contrib import admin
from django.contrib.auth.hashers import check_password
from django.core.files.uploadedfile import UploadedFile
from django.urls import reverse, path
from django.core.exceptions import PermissionDenied, ValidationError
from django.template.response import TemplateResponse
from .pick_import import import_picks
from urllib.parse import urlencode

from pfc_core.media_uploads import normalize_market_photo
from teams.models import Player
from .market_permissions import configured_role, legacy_role_ids, Role
from .models import BusinessRating, MarketPermission, Sponsor, SponsorAccess, Wallet
from .partner_access import configure_access
from django.utils.html import format_html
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


from .experience import DIMENSIONS

class SponsorForm(forms.ModelForm):
    for _key, _label in DIMENSIONS:
        locals()["experience_" + _key] = forms.TypedChoiceField(
            label=_label, required=False, coerce=int, empty_value=None,
            choices=(("", "Unknown / Άγνωστο"), (1, "Low / Λίγο"),
                     (2, "Medium / Μέτρια"), (3, "High / Πολύ")),
        )
    del _key, _label

    partner_pin = forms.RegexField(regex=r"^[0-9]{8}$", required=False,
        widget=forms.PasswordInput(render_value=False),
        label="Set / change Staff PIN",
        help_text="Eight digits; choose a random PIN. Leave blank to keep current access.")
    revoke_partner_access = forms.BooleanField(required=False,
        help_text="Disable partner login and revoke every existing partner session.")

    owner_pin = forms.RegexField(regex=r"^[0-9]{8}$", required=False,
        widget=forms.PasswordInput(render_value=False), label="Set / change Owner PIN",
        help_text="Separate random eight-digit PIN. Leave blank to keep current access.")
    revoke_owner_access = forms.BooleanField(required=False,
        help_text="Revoke owner access without disabling staff QR redemption.")
    player_sponsorship_enabled = forms.BooleanField(required=False,
        label="Enable General Purpose player sponsorship",
        help_text="Off by default; enable only after approval of the partner's participation.")

    class Meta:
        model = Sponsor
        fields = (
            "name", "is_active", "public_address", "public_description", "public_url", "public_photo",
            "latitude", "longitude", "timezone_name", "discoverable", "presence_enabled", "pick_expires_at", "categories", "plan", "corporate_discount_tier", "corporate_discount_enabled",
        )
        widgets = {"public_description": forms.Textarea(attrs={"rows": 3})}

    def clean_categories(self):
        categories = self.cleaned_data['categories']
        from .evidence_review_views import enabled
        if enabled() and self.cleaned_data.get('discoverable') and len(categories) != 1:
            raise forms.ValidationError('Select exactly one business category.')
        return categories

    def clean_public_photo(self):
        photo = self.cleaned_data["public_photo"]
        if isinstance(photo, UploadedFile):
            return normalize_market_photo(photo, filename="business.jpg")
        return photo

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key, _label in DIMENSIONS:
            self.fields["experience_" + key].initial = self.instance.experience_profile.get(key)
        # Older administrative clients may omit the new plan field.
        self.fields["plan"].required = False
        self.fields["corporate_discount_tier"].required = False
        self.fields["corporate_discount_enabled"].help_text = "Enable monthly corporate discount passes for the accepted representative. No CB or payments."
        self.fields["plan"].help_text = "Basic is free; Advanced enables inventory. No billing is activated."
        if self.instance.pk:
            access = SponsorAccess.objects.filter(sponsor=self.instance).first()
            if access:
                self.fields["player_sponsorship_enabled"].initial = access.player_sponsorship_enabled

    def clean_corporate_discount_tier(self):
        return self.cleaned_data["corporate_discount_tier"] or self.instance.corporate_discount_tier

    def clean_plan(self):
        return self.cleaned_data["plan"] or self.instance.plan

    def clean(self):
        data = super().clean()
        profile = dict(self.instance.experience_profile)
        for key, _label in DIMENSIONS:
            field = "experience_" + key
            if field in self.data and field in data:
                if data[field] is None:
                    profile.pop(key, None)
                else:
                    profile[key] = data[field]
        self.instance.experience_profile = profile
        staff, owner = data.get("partner_pin"), data.get("owner_pin")
        if data.get("pick_expires_at") and (staff or owner or data.get("player_sponsorship_enabled")):
            raise forms.ValidationError("PFC Picks cannot receive partner access.")
        if data.get("pick_expires_at") and self.instance.pk and not self.instance.pick_expires_at:
            raise forms.ValidationError("Existing partner records cannot be converted into Picks.")
        if staff and data.get("revoke_partner_access") or owner and data.get("revoke_owner_access"):
            raise forms.ValidationError("Choose either a new PIN or revoke its access.")
        access = SponsorAccess.objects.filter(sponsor=self.instance).first() if self.instance.pk else None
        if ((staff and owner and staff == owner) or
                (staff and not owner and access and access.owner_pin_hash and check_password(staff, access.owner_pin_hash)) or
                (owner and not staff and access and access.pin_hash and check_password(owner, access.pin_hash))):
            raise forms.ValidationError("Staff and Owner PINs must be different.")
        if owner and not staff and (not access or not access.pin_hash):
            raise forms.ValidationError("Set the Staff PIN before setting the Owner PIN.")
        if data.get("player_sponsorship_enabled") and not (owner or (access and access.owner_pin_hash)):
            raise forms.ValidationError("Configure an Owner PIN before enabling player sponsorship.")
        if data.get("player_sponsorship_enabled") and (data.get("revoke_owner_access") or data.get("revoke_partner_access")):
            # Revocation takes precedence over an existing checked opt-in.
            data["player_sponsorship_enabled"] = False
        return data


@admin.register(Sponsor)
class SponsorAdmin(admin.ModelAdmin):
    """Create and deactivate partner identities without editing CB balances."""
    form = SponsorForm
    fields = ("name", "is_active", "plan", "corporate_discount_tier", "corporate_discount_enabled", "public_address", "public_description", "public_url", "public_photo",
              "latitude", "longitude", "timezone_name", "discoverable", "presence_enabled", "pick_expires_at", "categories", "messaging_representative",
              "wallet_balance", "partner_link", "partner_pin",
              "revoke_partner_access", "owner_pin", "revoke_owner_access",
              "player_sponsorship_enabled", "created_at", "updated_at") + tuple("experience_" + key for key, _label in DIMENSIONS)
    readonly_fields = ("wallet_balance", "partner_link", "created_at", "updated_at", "messaging_representative")
    list_display = ("name", "is_active", "plan", "discoverable", "presence_enabled", "pick_expires_at", "wallet_balance", "updated_at")
    list_filter = ("is_active", "plan", "corporate_discount_enabled", "discoverable", "presence_enabled")
    search_fields = ("name",)
    actions = None

    change_list_template = "admin/community/sponsor/change_list.html"

    def get_urls(self):
        return [path("import-picks/", self.admin_site.admin_view(self.import_picks_view),
                     name="community_sponsor_import_picks")] + super().get_urls()

    def import_picks_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        class UploadForm(forms.Form):
            file = forms.FileField()
        form = UploadForm(request.POST or None, request.FILES or None)
        result = None
        if request.method == "POST" and form.is_valid():
            try:
                result = import_picks(form.cleaned_data["file"], apply=request.POST.get("mode") == "import")
            except ValidationError as exc:
                form.add_error("file", exc)
        return TemplateResponse(request, "admin/community/sponsor/import_picks.html", {
            **self.admin_site.each_context(request), "opts": self.model._meta,
            "title": "Import PFC Picks", "form": form, "result": result,
        })

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("wallet")

    @admin.display(description="Partner link")
    def partner_link(self, obj):
        if not obj or not obj.pk:
            return "Save with a PIN to create the link."
        try:
            access = obj.partner_access
        except SponsorAccess.DoesNotExist:
            return "Set a PIN to create the link."
        url = reverse("community:partner", args=[access.link_id])
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>{}',
                           url, url, "" if access.pin_hash else " (disabled)")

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
        if change:
            SponsorAccess.objects.select_for_update().filter(sponsor_id=obj.pk).first()
            current = Sponsor.objects.select_for_update().get(pk=obj.pk)
            old_active = current.is_active
            obj.messaging_representative_id = current.messaging_representative_id
        else:
            old_active = obj.is_active
        super().save_model(request, obj, form, change)
        if obj.pick_expires_at:
            return
        sponsor_wallet(obj.pk)
        configure_access(obj, pin=form.cleaned_data.get("partner_pin", ""),
            revoke=form.cleaned_data.get("revoke_partner_access", False),
            invalidate=old_active != obj.is_active,
            owner_pin=form.cleaned_data.get("owner_pin", ""),
            revoke_owner=form.cleaned_data.get("revoke_owner_access", False),
            player_sponsorship_enabled=form.cleaned_data.get("player_sponsorship_enabled", False))


@admin.register(BusinessRating)
class BusinessRatingAdmin(admin.ModelAdmin):
    list_display = ("sponsor", "stars", "updated_at")
    list_filter = ("stars",)
    search_fields = ("sponsor__name", "comment")
    list_select_related = ("sponsor", "player")
    readonly_fields = ("sponsor", "player", "stars", "comment", "updated_at")

    def has_add_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return self.has_view_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return False


from .models import EvidenceReviewRollout


@admin.register(EvidenceReviewRollout)
class EvidenceReviewRolloutAdmin(admin.ModelAdmin):
    fields = ("enabled", "changed_at")
    readonly_fields = ("changed_at",)
    list_display = ("__str__", "enabled", "changed_at")
    actions = None

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request) and not EvidenceReviewRollout.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


from django.db.models import Count, Q
from .models import PlaceDiscovery, ExplorerDecision
from .explorer_moderation import decide, settle_discovery


@admin.register(PlaceDiscovery)
class ExplorerProposalAdmin(admin.ModelAdmin):
    list_display = ("sponsor", "player", "proposed_at", "confirmations", "decision")
    list_select_related = ("sponsor", "player")
    readonly_fields = ("sponsor", "player", "proposed_at", "category_key", "questionnaire_version", "answers")
    fields = readonly_fields
    actions = ("approve_places", "reject_places", "settle_rewards")

    def get_queryset(self, request):
        return super().get_queryset(request).filter(proposed_at__isnull=False).annotate(
            proposal_count=Count("sponsor__discoveries", filter=Q(sponsor__discoveries__proposed_at__isnull=False), distinct=True))

    @admin.display(description="Confirmations", ordering="proposal_count")
    def confirmations(self, obj):
        return obj.proposal_count

    @admin.display(description="Decision")
    def decision(self, obj):
        decision = ExplorerDecision.objects.filter(sponsor=obj.sponsor).first()
        return ("Approved" if decision.approved else "Rejected") if decision else "Pending"

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    has_view_permission = lambda self, request, obj=None: self.has_module_permission(request)
    has_change_permission = has_view_permission
    has_add_permission = lambda self, request: False
    has_delete_permission = lambda self, request, obj=None: False

    def _decide(self, request, queryset, approved):
        if not self.has_module_permission(request):
            raise PermissionDenied
        for sponsor_id in set(queryset.values_list("sponsor_id", flat=True)):
            try:
                decide(sponsor_id, approved=approved, administrator=request.user)
            except ValidationError as exc:
                self.message_user(request, str(exc), level="error")
            else:
                self.message_user(request, "Editorial decision saved.")

    @admin.action(description="Approve as PFC Pick (30 days)")
    def approve_places(self, request, queryset):
        self._decide(request, queryset, True)

    @admin.action(description="Reject proposal")
    def reject_places(self, request, queryset):
        self._decide(request, queryset, False)

    @admin.action(description="Issue pending Explorer rewards")
    def settle_rewards(self, request, queryset):
        if not self.has_module_permission(request):
            raise PermissionDenied
        for decision_id in ExplorerDecision.objects.filter(
                approved=True, sponsor_id__in=queryset.values("sponsor_id")).values_list("pk", flat=True):
            try:
                settle_discovery(decision_id, administrator=request.user)
            except ValidationError as exc:
                self.message_user(request, str(exc), level="error")
            else:
                self.message_user(request, "Explorer reward recorded (once per decision).")


from .models import PartnerIntroduction
from .introduction_services import settle_introduction

@admin.register(PartnerIntroduction)
class PartnerIntroductionAdmin(admin.ModelAdmin):
    list_display = ("sponsor", "player", "confirmed_at")
    list_select_related = ("sponsor", "player")
    readonly_fields = ("sponsor", "player", "confirmed_at")
    actions = ("settle_rewards",)
    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser
    has_view_permission = lambda self, request, obj=None: self.has_module_permission(request)
    has_change_permission = has_view_permission
    has_add_permission = lambda self, request: False
    has_delete_permission = lambda self, request, obj=None: False

    @admin.action(description="Validate and issue introduction rewards")
    def settle_rewards(self, request, queryset):
        if not self.has_module_permission(request):
            raise PermissionDenied
        for row in queryset:
            try:
                settle_introduction(row.pk, administrator=request.user)
            except ValidationError as exc:
                self.message_user(request, str(exc), level="error")
            else:
                self.message_user(request, "Introduction reward recorded once.")
