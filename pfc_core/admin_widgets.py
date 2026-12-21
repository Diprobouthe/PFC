"""Presentation-only improvements for existing Django relationship fields."""
from django.contrib.admin.sites import NotRegistered


class PermissionAwareAutocompleteMixin:
    """Keep the original select when a limited staff user cannot query the target.

    Django's native autocomplete endpoint requires view/change permission on the
    related model. Existing forms did not require that extra permission to choose
    a related object; falling back to the original widget preserves that workflow.
    No queryset, validation, or permission is changed.
    """

    def get_autocomplete_fields(self, request):
        available = []
        for field in super().get_autocomplete_fields(request):
            related = self.model._meta.get_field(field).remote_field.model
            try:
                target = self.admin_site.get_model_admin(related)
            except NotRegistered:
                continue
            if target.has_view_permission(request):
                available.append(field)
        return available

    class Media:
        css = {"all": ("css/pfc_admin_controls.css",)}
