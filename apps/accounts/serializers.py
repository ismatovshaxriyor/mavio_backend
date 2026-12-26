from rest_framework import serializers

from apps.accounts.managers import UserManager
from apps.accounts.models import User, UserSession


class EmailAddressField(serializers.EmailField):
    def __init__(self, **kwargs):
        super().__init__(max_length=254, **kwargs)

    def to_internal_value(self, data):
        return UserManager.normalize_email(super().to_internal_value(data))


class PasswordField(serializers.CharField):
    def __init__(self, **kwargs):
        super().__init__(
            max_length=128,
            trim_whitespace=False,
            write_only=True,
            style={"input_type": "password"},
            **kwargs,
        )


class RegisterSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150)
    email = EmailAddressField()
    password = PasswordField()


class LoginSerializer(serializers.Serializer):
    email = EmailAddressField()
    password = PasswordField()


class EmailSerializer(serializers.Serializer):
    email = EmailAddressField()


class TokenSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=200)


class AccountLinkSerializer(TokenSerializer):
    password = PasswordField(required=False)


class ResetPasswordSerializer(TokenSerializer):
    password = PasswordField()


class ChangePasswordSerializer(serializers.Serializer):
    current_password = PasswordField()
    new_password = PasswordField()


class ChangeEmailSerializer(serializers.Serializer):
    new_email = EmailAddressField()
    password = PasswordField()


class MeSerializer(serializers.ModelSerializer):
    email_verified = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "email_verified",
            "full_name",
            "ui_language",
            "timezone",
            "theme",
            "password_changed_at",
        ]
        read_only_fields = ["id", "email", "password_changed_at"]

    def get_email_verified(self, user) -> bool:
        return user.email_verified_at is not None


class LoginResponseSerializer(serializers.Serializer):
    user = MeSerializer()
    csrf_token = serializers.CharField()


class CSRFSerializer(serializers.Serializer):
    csrf_token = serializers.CharField()


class DetailSerializer(serializers.Serializer):
    detail = serializers.CharField()


class SessionSerializer(serializers.ModelSerializer):
    current = serializers.SerializerMethodField()
    signed_in_at = serializers.DateTimeField(source="created_at")

    class Meta:
        model = UserSession
        fields = ["id", "current", "user_agent", "ip", "signed_in_at", "last_seen_at"]

    def get_current(self, session) -> bool:
        return session.session_id == self.context["request"].session.session_key


class RevokedSerializer(serializers.Serializer):
    revoked = serializers.IntegerField()
