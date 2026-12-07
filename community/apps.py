from django.apps import AppConfig


class CommunityConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "community"


    def ready(self):
        from django.db.models.signals import pre_delete
        from tournaments.models import MeleePlayer
        from .entry_services import refund_removed_registration
        from .checkin_services import guard_registration_delete

        def refund_entry_on_delete(sender, instance, **kwargs):
            guard_registration_delete(instance)
            refund_removed_registration(instance)

        pre_delete.connect(refund_entry_on_delete, sender=MeleePlayer, weak=False,
                           dispatch_uid="community.refund_removed_paid_entry")
