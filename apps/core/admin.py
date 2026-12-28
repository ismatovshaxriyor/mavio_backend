"""The nightly backup's copy in Telegram. The token goes in through a write-only field and never
comes out. Only superusers: whoever sets the chat receives the whole database, if encrypted."""

from django import forms
from django.contrib import admin, messages
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters

from apps.core import backup_delivery
from apps.core.models import BackupDelivery

SHOWN = ("bot_name", "token_last4", "chat_name", "last_sent_at", "last_file", "last_error")


class BackupDeliveryForm(forms.ModelForm):
    token = forms.CharField(
        label="Bot token",
        required=False,
        strip=True,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
        help_text="From @BotFather. First open the new bot in Telegram and press Start. "
        "Write-only: leave empty to keep the stored token.",
    )

    class Meta:
        model = BackupDelivery
        fields = ["enabled", "chat_id"]

    def clean(self):
        data = super().clean()
        token = data.get("token")
        if not token and self.instance._state.adding:
            self.add_error("token", "Required.")
        chat = data.get("chat_id", "")
        if chat and not chat.lstrip("-").isdigit():
            self.add_error("chat_id", "A chat id is a number.")
        if token and not self.errors:
            try:
                backup_delivery.set_token(self.instance, token)
            except backup_delivery.DeliveryError as error:
                self.add_error("token", str(error))
            # The one stored belonged to the other bot, unless a new one was typed.
            data["chat_id"] = chat if "chat_id" in self.changed_data else ""
        return data


@admin.register(BackupDelivery)
class BackupDeliveryAdmin(admin.ModelAdmin):
    form = BackupDeliveryForm
    fields = ("token", "enabled", "chat_id", *SHOWN)
    readonly_fields = SHOWN
    list_display = ("__str__", "chat_name", "enabled", "last_sent_at", "last_error")
    actions = ("test",)

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request) and not BackupDelivery.objects.exists()

    @method_decorator(sensitive_post_parameters("token"))
    def changeform_view(self, *args, **kwargs):
        return super().changeform_view(*args, **kwargs)

    def save_model(self, request, obj, form, change):
        if not obj.enabled:
            obj.watched_from = None
        elif obj.watched_from is None:
            obj.watched_from = timezone.now()
        if obj.enabled:
            self._try(request, obj)
        super().save_model(request, obj, form, change)

    @admin.action(description="Send a test message", permissions=["change"])
    def test(self, request, queryset):
        for delivery in queryset:
            self._try(request, delivery)
            delivery.save()

    def _try(self, request, delivery):
        """Said at once whether it works, not first at night."""
        try:
            backup_delivery.find_chat(delivery)
            backup_delivery.send_test(delivery)
        except backup_delivery.DeliveryError as error:
            delivery.last_error = str(error)[:300]
            self.message_user(request, str(error), messages.WARNING)
        except backup_delivery.crypto.DecryptionError:
            self.message_user(request, "Enter the token again.", messages.WARNING)
        else:
            delivery.last_error = ""
            self.message_user(request, f"A test message was sent to {delivery.chat_name}.")
