"""Every change to accounts: sign-up, sign-in, tokens, passwords, email addresses."""

from datetime import timedelta

from django.conf import settings
from django.contrib import auth
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.accounts import emails, sessions
from apps.accounts.models import AccountToken, TokenPurpose, User, UserSession
from apps.core import ratelimit
from apps.core.client_ip import client_ip
from apps.core.errors import APIError
from apps.core.tokens import hash_token, new_token

TOKEN_LIFETIME = {
    TokenPurpose.VERIFY_EMAIL: timedelta(hours=24),
    TokenPurpose.RESET_PASSWORD: timedelta(hours=1),
    TokenPurpose.CHANGE_EMAIL: timedelta(hours=1),
}
QUARTER_HOUR = 15 * 60
HOUR = 60 * 60


def limit_login(request, email):
    address = client_ip(request)
    # Narrowest first: a blocked client must not use up the allowance shared by the email.
    ratelimit.hit("login-ip", address, 50, QUARTER_HOUR)
    ratelimit.hit("login-email-ip", f"{email} {address}", 10, QUARTER_HOUR)
    ratelimit.hit("login-email", email, 100, HOUR)


def limit_token_use(request):
    ratelimit.hit("token-ip", client_ip(request), 30, HOUR)


def _limit_mail_request(scope, request, email):
    ratelimit.hit(f"{scope}-ip", client_ip(request), 20, HOUR)
    ratelimit.hit(f"{scope}-email", email, 3, HOUR)


@sensitive_variables()
def check_new_password(password, user, field="password"):
    try:
        validate_password(password, user)
    except DjangoValidationError as error:
        raise ValidationError({field: error.messages}) from None


@sensitive_variables()
def check_current_password(user, password):
    """For actions of a signed-in user that need the password again."""
    ratelimit.hit("password-check", str(user.pk), 10, QUARTER_HOUR)
    if not user.check_password(password):
        raise APIError("invalid_password", "The current password is wrong.")


@sensitive_variables()
def issue_token(user, purpose, new_email="") -> str:
    """A new token replaces any earlier one of the same purpose."""
    with transaction.atomic():
        User.objects.select_for_update(no_key=True).get(pk=user.pk)
        AccountToken.objects.filter(user=user, purpose=purpose, used_at=None).update(
            used_at=timezone.now()
        )
        raw = new_token()
        AccountToken.objects.create(
            user=user,
            purpose=purpose,
            token_hash=hash_token(raw),
            new_email=new_email,
            expires_at=timezone.now() + TOKEN_LIFETIME[purpose],
        )
    return raw


def _invalid_token():
    return APIError("invalid_token", "This link is invalid or has expired.")


@sensitive_variables()
def _consume_token(raw, purpose) -> AccountToken:
    """Call inside a transaction. A later failure in it gives the token back."""
    lookup = {"token_hash": hash_token(raw), "purpose": purpose}
    found = AccountToken.objects.filter(**lookup).values("user_id").first()
    if found is None:
        raise _invalid_token()
    # User before token, the same order as issue_token.
    user = User.objects.select_for_update(no_key=True).get(pk=found["user_id"])
    token = AccountToken.objects.select_for_update().get(**lookup)
    if token.used_at or token.expires_at <= timezone.now() or not user.is_active:
        raise _invalid_token()
    token.used_at = timezone.now()
    token.save(update_fields=["used_at", "updated_at"])
    token.user = user
    return token


@sensitive_variables()
def _require_account_holder(request, user, password):
    """For mailed links that activate an address: receiving the link must not be enough.

    The account may have been set up by someone else than the person who reads the mail. Call
    inside the transaction that consumed the token: raising here gives the token back.
    """
    if request.user.is_authenticated and request.user.pk == user.pk:
        return
    if password is None:
        raise APIError("password_required", "Enter the password of this account.")
    check_current_password(user, password)


@sensitive_variables()
def register(request, *, full_name, email, password):
    """Looks the same to the caller whether or not the address already has an account."""
    check_new_password(password, User(email=email, full_name=full_name))
    ratelimit.hit("register-ip", client_ip(request), 10, HOUR)
    with transaction.atomic():
        if not User.objects.filter(email=email).exists():
            try:
                with transaction.atomic():
                    user = User.objects.create_user(email, password, full_name=full_name)
            except IntegrityError:
                pass  # registered a moment ago by a concurrent request
            else:
                if settings.AUTO_VERIFY_EMAIL:
                    user.email_verified_at = timezone.now()
                    user.save(update_fields=["email_verified_at"])
                    return
                token = issue_token(user, TokenPurpose.VERIFY_EMAIL)
                emails.queue("verify_email", email, token=token)
                return
        else:
            make_password(password)  # as slow as creating an account
        emails.queue("account_exists", email)


@sensitive_variables()
def login(request, *, email, password) -> User:
    limit_login(request, email)
    # ModelBackend hashes the password for unknown addresses too.
    user = auth.authenticate(request, username=email, password=password)
    if user is None:
        raise APIError("invalid_credentials", "The email or password is wrong.")
    if request.user.is_authenticated:
        auth.logout(request)
    auth.login(request, user)
    return user


@sensitive_variables()
def verify_email(request, *, token, password=None):
    limit_token_use(request)
    with transaction.atomic():
        user = _consume_token(token, TokenPurpose.VERIFY_EMAIL).user
        _require_account_holder(request, user, password)
        if user.email_verified_at is None:
            user.email_verified_at = timezone.now()
            user.save(update_fields=["email_verified_at"])


def resend_verification(request, *, email):
    _limit_mail_request("resend", request, email)
    with transaction.atomic():
        user = User.objects.filter(email=email, is_active=True, email_verified_at=None).first()
        if user:
            token = issue_token(user, TokenPurpose.VERIFY_EMAIL)
            emails.queue("verify_email", email, token=token)


def forgot_password(request, *, email):
    _limit_mail_request("forgot", request, email)
    with transaction.atomic():
        user = User.objects.filter(email=email, is_active=True).first()
        if user:
            token = issue_token(user, TokenPurpose.RESET_PASSWORD)
            emails.queue("reset_password", email, token=token)


@sensitive_variables()
def _set_password(user, password):
    user.set_password(password)
    user.password_changed_at = timezone.now()
    # Following the reset link proves ownership of the address as well.
    user.email_verified_at = user.email_verified_at or timezone.now()
    user.save(update_fields=["password", "password_changed_at", "email_verified_at"])


def _discard_tokens(user, *purposes):
    AccountToken.objects.filter(user=user, purpose__in=purposes, used_at=None).update(
        used_at=timezone.now()
    )


@sensitive_variables()
def reset_password(request, *, token, password):
    limit_token_use(request)
    with transaction.atomic():
        user = _consume_token(token, TokenPurpose.RESET_PASSWORD).user
        check_new_password(password, user)
        _set_password(user, password)
        _discard_tokens(user, TokenPurpose.VERIFY_EMAIL, TokenPurpose.CHANGE_EMAIL)
        sessions.revoke_all(user)


@sensitive_variables()
def change_password(request, *, current_password, new_password):
    user = request.user
    check_current_password(user, current_password)
    check_new_password(new_password, user, field="new_password")
    with transaction.atomic():
        _set_password(user, new_password)
        _discard_tokens(user, TokenPurpose.RESET_PASSWORD, TokenPurpose.CHANGE_EMAIL)
        sessions.revoke_all(user, keep_key=request.session.session_key)
        # The current session gets a new key; keep its row across the change.
        current = UserSession.objects.get(user=user, session_id=request.session.session_key)
        UserSession.objects.filter(pk=current.pk).update(session=None)
        auth.update_session_auth_hash(request._request, user)
        UserSession.objects.filter(pk=current.pk).update(session_id=request.session.session_key)


@sensitive_variables()
def request_email_change(user, *, new_email, password):
    check_current_password(user, password)
    if new_email == user.email:
        raise ValidationError({"new_email": ["This is already your email address."]})
    ratelimit.hit("email-change", str(user.pk), 3, HOUR)
    with transaction.atomic():
        if User.objects.filter(email=new_email).exists():
            # Same answer to the requester; only the owner of the address learns anything.
            _discard_tokens(user, TokenPurpose.CHANGE_EMAIL)
            emails.queue("email_in_use", new_email)
        else:
            token = issue_token(user, TokenPurpose.CHANGE_EMAIL, new_email=new_email)
            emails.queue("change_email", new_email, token=token)


@sensitive_variables()
def confirm_email_change(request, *, token, password=None):
    limit_token_use(request)
    with transaction.atomic():
        record = _consume_token(token, TokenPurpose.CHANGE_EMAIL)
        user = record.user
        # Before anything that depends on whether the new address is still free.
        _require_account_holder(request, user, password)
        old_email = user.email
        user.email = record.new_email
        user.email_verified_at = timezone.now()
        try:
            with transaction.atomic():
                user.save(update_fields=["email", "email_verified_at"])
        except IntegrityError:
            raise _invalid_token() from None
        # Links mailed to the old address must stop working.
        _discard_tokens(user, TokenPurpose.VERIFY_EMAIL, TokenPurpose.RESET_PASSWORD)
        emails.queue("email_changed", old_email)


def update_profile(user, **fields):
    for name, value in fields.items():
        setattr(user, name, value)
    if fields:
        user.save(update_fields=list(fields))


def revoke_session(request, session_id):
    queryset = sessions.active_sessions(request.user).filter(pk=session_id)
    session = queryset.first()
    if session is None:
        raise APIError("not_found", "Not found.", status.HTTP_404_NOT_FOUND)
    if session.session_id == request.session.session_key:
        auth.logout(request)
    else:
        sessions.delete_sessions(queryset)
