from django.contrib import admin
from pfc_core.admin_widgets import PermissionAwareAutocompleteMixin
from django.utils.html import format_html
from .models import (
    TournamentScenario,
    TournamentScenarioTranslation,
    VoucherCode,
    VenueVoucher,
    SimpleTournament,
    ScenarioStage,
)


class ScenarioDisplayTranslationInline(admin.TabularInline):
    model = TournamentScenarioTranslation
    extra = 0
    fields = ['language_code', 'display_name', 'description']
    verbose_name = 'Display translation'
    verbose_name_plural = 'Display translations'


class ScenarioStageInline(admin.TabularInline):
    model = ScenarioStage
    extra = 1
    fields = ['stage_number', 'name', 'format', 'num_rounds_in_stage', 'num_qualifiers', 'num_matches_per_team', 'third_place_playoff']
    ordering = ['stage_number']


@admin.register(TournamentScenario)
class TournamentScenarioAdmin(PermissionAwareAutocompleteMixin, admin.ModelAdmin):
    autocomplete_fields = ('default_court_complex',)
    list_display = ['display_name', 'name', 'scenario_mode', 'is_free', 'tournament_type', 'draft_type', 'max_singles_players', 'max_doubles_players', 'max_triples_players']
    list_filter = ['is_free', 'scenario_mode', 'tournament_type', 'draft_type']
    search_fields = ['name', 'display_name']
    readonly_fields = ['created_at']
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'display_name', 'description', 'image'),
            'description': (
                'The optional Scenario image is displayed in the Simple Tournament Creator card. '
                'Leave it blank to keep the current text-only card layout.'
            )
        }),
        ('Access Control', {
            'fields': ('is_free', 'requires_voucher')
        }),
        ('Supported Formats', {
            'fields': ('supports_singles', 'supports_doubles', 'supports_triples'),
            'description': (
                'Controls which format cards appear in the user-facing Easy Tournament creator. '
                'Singles / Tête-à-tête uses individual registration with temporary one-player teams — '
                'NOT normal permanent one-player teams. Doubles and Triples use Mêlée-style team shuffling.'
            )
        }),
        ('Player Limits', {
            'fields': ('max_singles_players', 'max_doubles_players', 'max_triples_players'),
            'description': 'Maximum number of individual players allowed per format.'
        }),
        ('Court Configuration', {
            'fields': ('default_court_complex', 'max_courts', 'recommended_courts'),
            'description': 'Max and Recommended Courts still control the Scenario. The default complex is retained for legacy compatibility only; the live Simple Creator selects its own venue.'
        }),
        ('Scenario Mode', {
            'fields': ('scenario_mode', 'vs_default_num_matches'),
            'description': (
                'VS Mode uses the Independent Games generator: exactly two teams and a configurable '
                'Number of Games. Each game is created as an independent pending Match and its format '
                'is chosen only when equal lineups are selected. Historical fixed-composition data is '
                'preserved internally but is not part of new VS configuration.'
            )
        }),
        ('Tournament Configuration', {
            'fields': ('tournament_type', 'num_rounds', 'matches_per_team', 'draft_type'),
            'description': (
                'Choose Independent Games only for VS Mode. It creates no stages, rounds, brackets, '
                'pairings, or progression algorithm.'
            )
        }),
        ('Certification', {
            'fields': ('certifying_entity',),
            'description': (
                'Optional: the selected existing Certifying Entity is assigned to every tournament '
                'created from this Scenario. Leave blank for no certification.'
            )
        }),
        ('Timing Configuration', {
            'fields': ('default_time_limit_minutes', 'lineup_selection_seconds', 'pregame_countdown_minutes'),
            'description': (
                'Match time limit, lineup / position selection window, and pre-game court countdown. '
                'A lineup value of 0 freezes valid defaults immediately; leave pregame blank to use '
                'the system default (3 minutes).'
            )
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        })
    )
    
    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        from .venue_policy import resolve_venue
        virtual = resolve_venue(None)
        if virtual is not None:
            initial.setdefault('default_court_complex', virtual.pk)
        return initial

    inlines = [ScenarioDisplayTranslationInline, ScenarioStageInline]


@admin.register(VoucherCode)
class VoucherCodeAdmin(admin.ModelAdmin):
    list_display = ['code', 'scenario', 'is_used', 'used_at', 'used_for_tournament_link']
    list_filter = ['is_used', 'scenario', 'used_at']
    search_fields = ['code']
    readonly_fields = ['used_at', 'used_for_tournament', 'created_at']
    
    def used_for_tournament_link(self, obj):
        if obj.used_for_tournament:
            return format_html(
                '<a href="/admin/tournaments/tournament/{}/change/">{}</a>',
                obj.used_for_tournament.id,
                obj.used_for_tournament.name
            )
        return '-'
    used_for_tournament_link.short_description = 'Tournament'
    
    fieldsets = (
        ('Voucher Information', {
            'fields': ('code', 'scenario')
        }),
        ('Usage Information', {
            'fields': ('is_used', 'used_at', 'used_for_tournament')
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        })
    )
    
    actions = ['generate_vouchers']
    
    def generate_vouchers(self, request, queryset):
        """Admin action to generate multiple vouchers"""
        # This could be enhanced to bulk generate vouchers
        pass
    generate_vouchers.short_description = "Generate vouchers for selected scenarios"


@admin.register(VenueVoucher)
class VenueVoucherAdmin(PermissionAwareAutocompleteMixin, admin.ModelAdmin):
    autocomplete_fields = ('court_complex',)
    list_display = ['code', 'court_complex', 'is_used', 'used_at', 'used_for_tournament']
    list_filter = ['court_complex', 'is_used']
    search_fields = ['code']
    readonly_fields = ['is_used', 'used_at', 'used_for_tournament', 'created_at']

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return [*fields, 'code', 'court_complex'] if obj and obj.is_used else fields


@admin.register(SimpleTournament)
class SimpleTournamentAdmin(PermissionAwareAutocompleteMixin, admin.ModelAdmin):
    autocomplete_fields = ('court_complex',)
    list_display = ['tournament_link', 'scenario', 'format_type', 'court_complex', 'is_completed', 'created_at']
    list_filter = ['scenario', 'format_type', 'is_completed', 'created_at']
    search_fields = ['tournament__name']
    readonly_fields = ['tournament', 'auto_start_date', 'auto_end_date', 'created_at']
    
    def tournament_link(self, obj):
        return format_html(
            '<a href="/admin/tournaments/tournament/{}/change/">{}</a>',
            obj.tournament.id,
            obj.tournament.name
        )
    tournament_link.short_description = 'Tournament'
    
    fieldsets = (
        ('Tournament Information', {
            'fields': ('tournament', 'scenario', 'format_type', 'court_complex')
        }),
        ('Voucher Information', {
            'fields': ('voucher_used',)
        }),
        ('Auto-Generated Settings', {
            'fields': ('auto_start_date', 'auto_end_date', 'team_pins_generated')
        }),
        ('Completion Status', {
            'fields': ('is_completed', 'badges_assigned', 'players_restored', 'mele_teams_deleted')
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        })
    )
    
    actions = ['trigger_cleanup']
    
    def trigger_cleanup(self, request, queryset):
        """Admin action to manually trigger cleanup for completed tournaments"""
        for simple_tournament in queryset:
            if simple_tournament.is_completed:
                simple_tournament.auto_cleanup()
        self.message_user(request, f"Cleanup triggered for {queryset.count()} tournaments.")
    trigger_cleanup.short_description = "Trigger cleanup for selected tournaments"
