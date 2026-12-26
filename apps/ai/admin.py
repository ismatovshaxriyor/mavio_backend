"""The only place providers, keys, models and routes are managed.

A key goes in through a write-only field and never comes out: not into a page, the history, a log
or an error.
"""

import json

from django import forms
from django.contrib import admin, messages
from django.db import transaction
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.views.decorators.debug import sensitive_post_parameters

from apps.ai import breaker, services, tasks
from apps.ai.endpoints import is_allowed_base_url
from apps.ai.models import Adapter, AIModel, ModelRoute, ProviderCredential


class CredentialForm(forms.ModelForm):
    api_key = forms.CharField(
        label="API key",
        required=False,
        strip=True,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
        help_text="Write-only. Leave empty to keep the stored key.",
    )

    class Meta:
        model = ProviderCredential
        fields = ["adapter", "name", "base_url", "enabled", "workspace"]

    def clean(self):
        data = super().clean()
        adding = self.instance._state.adding
        adapter = data.get("adapter") or self.instance.adapter
        base_url = data.get("base_url", "").strip().rstrip("/")
        data["base_url"] = base_url
        if adapter != Adapter.OPENAI_COMPATIBLE:
            if base_url:
                self.add_error("base_url", "Only an OpenAI-compatible service has a base URL.")
        elif not base_url:
            self.add_error("base_url", "Required for an OpenAI-compatible service.")
        elif not is_allowed_base_url(base_url):
            self.add_error("base_url", "Use https on a public address.")
        if not data.get("api_key"):
            if adding:
                self.add_error("api_key", "Required.")
            elif "base_url" in self.changed_data:
                # Otherwise the stored key could be sent to any address an editor types.
                self.add_error("api_key", "Enter the key again to change the base URL.")
        return data


@admin.register(ProviderCredential)
class ProviderCredentialAdmin(admin.ModelAdmin):
    form = CredentialForm
    list_display = ("name", "adapter", "base_url", "key_last4", "enabled", "check_status")
    list_filter = ("adapter", "enabled", "check_status")
    raw_id_fields = ("workspace",)
    readonly_fields = ("key_last4", "check_status", "checked_at", "check_report")
    actions = ("run_check", "add_known_models")

    def get_readonly_fields(self, request, obj=None):
        # The models and routes of a credential belong to its adapter.
        return (*self.readonly_fields, "adapter") if obj else self.readonly_fields

    @method_decorator(sensitive_post_parameters("api_key"))
    def changeform_view(self, *args, **kwargs):
        return super().changeform_view(*args, **kwargs)

    def save_model(self, request, obj, form, change):
        key = form.cleaned_data.get("api_key")
        if key:
            services.set_key(obj, key)
        if key or "base_url" in form.changed_data:
            services.clear_check(obj)
        super().save_model(request, obj, form, change)
        breaker.forget_credential(obj)

    @admin.display(description="Check result")
    def check_report(self, obj):
        if not obj.check_result:
            return "-"
        return format_html("<pre>{}</pre>", json.dumps(obj.check_result, indent=2))

    @admin.action(description="Check (sends small paid requests)", permissions=["change"])
    def run_check(self, request, queryset):
        for pk in queryset.values_list("pk", flat=True):
            transaction.on_commit(lambda pk=pk: tasks.check_credential.delay(str(pk)))
        self.message_user(
            request, "The check was queued. Reload to see the result and its cost.", messages.INFO
        )

    @admin.action(description="Add the known models", permissions=["change"])
    def add_known_models(self, request, queryset):
        created = sum(len(services.add_known_models(credential)) for credential in queryset)
        self.message_user(
            request,
            f"Added {created} models, disabled. Enable the ones to be used.",
            messages.INFO,
        )


@admin.register(AIModel)
class AIModelAdmin(admin.ModelAdmin):
    list_display = (
        "display_name",
        "model_id",
        "credential",
        "enabled",
        "input_price",
        "output_price",
        "image_output",
        "image_output_price",
        "price_per_image",
        "structured_output",
        "tools",
        "streaming",
    )
    list_filter = ("enabled", "credential")
    list_select_related = ("credential",)
    actions = ("enable", "disable")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        breaker.succeeded(obj.pk, obj.credential_id)

    @admin.action(description="Enable", permissions=["change"])
    def enable(self, request, queryset):
        priced = queryset.filter(input_price__isnull=False, output_price__isnull=False)
        skipped = queryset.count() - priced.count()
        for model_pk, credential_pk in priced.values_list("pk", "credential_id"):
            breaker.succeeded(model_pk, credential_pk)
        priced.update(enabled=True)
        if skipped:
            self.message_user(request, f"{skipped} without prices stay disabled.", messages.WARNING)

    @admin.action(description="Disable", permissions=["change"])
    def disable(self, request, queryset):
        queryset.update(enabled=False)


@admin.register(ModelRoute)
class ModelRouteAdmin(admin.ModelAdmin):
    list_display = ("alias", "for_job", "position", "model", "model_enabled")
    list_editable = ("position",)
    list_display_links = ("alias",)
    list_filter = ("alias", "job")
    ordering = ("alias", "job", "position")
    list_select_related = ("model", "model__credential")

    @admin.display(description="job", ordering="job")
    def for_job(self, route):
        return route.get_job_display() if route.job else "Any job (general route)"

    @admin.display(boolean=True, description="model enabled")
    def model_enabled(self, route):
        return route.model.enabled and route.model.credential.enabled
