import pytest
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.accounts.models import User

pytestmark = pytest.mark.django_db
PASSWORD = "correct-horse-battery"


def make(email="Person@Example.COM", **fields):
    return User.objects.create_user(email, PASSWORD, full_name="Person", **fields)


def test_email_is_stored_lowercased():
    user = make("  Person@Example.COM ")
    user.refresh_from_db()
    assert user.email == "person@example.com"
    user.email = "Other@Example.com"
    user.save()
    user.refresh_from_db()
    assert user.email == "other@example.com"
    assert not user.is_staff and not user.is_superuser


def test_duplicate_in_another_case_is_rejected():
    make("person@example.com")
    with pytest.raises(IntegrityError), transaction.atomic():
        make("PERSON@example.com")


def test_database_rejects_duplicates_that_skip_save():
    make("person@example.com")
    with pytest.raises(IntegrityError, match="accounts_user_email_ci_unique"):
        with transaction.atomic():
            User.objects.bulk_create([User(email="PERSON@EXAMPLE.COM", full_name="Twin")])


def test_validation_reports_the_duplicate():
    make("person@example.com")
    with pytest.raises(ValidationError):
        User(email="PERSON@example.com", full_name="Twin", password="x").full_clean()


def test_login_ignores_case():
    user = make("person@example.com")
    assert authenticate(username="PERSON@Example.com", password=PASSWORD) == user
    assert User.objects.get_by_natural_key("Person@EXAMPLE.com") == user


@pytest.mark.parametrize("email", ["", "   ", None])
def test_email_is_required(email):
    with pytest.raises(ValueError):
        User.objects.create_user(email, PASSWORD, full_name="Person")


def test_superuser():
    admin = User.objects.create_superuser("root@example.com", PASSWORD, full_name="Root")
    assert admin.is_staff and admin.is_superuser and admin.check_password(PASSWORD)
    with pytest.raises(ValueError):
        User.objects.create_superuser("x@example.com", PASSWORD, full_name="X", is_staff=False)


@pytest.mark.parametrize(
    "password", ["Sh0rt-one", "1234567890123", "password123", "person@example.com"]
)
def test_weak_passwords_are_rejected(password):
    with pytest.raises(ValidationError):
        validate_password(password, User(email="person@example.com", full_name="Person"))


def test_admin_can_create_list_and_edit_users(client):
    client.force_login(User.objects.create_superuser("root@example.com", PASSWORD, full_name="R"))
    add = reverse("admin:accounts_user_add")
    assert client.get(add).status_code == 200
    response = client.post(
        add,
        {
            "email": "New@Example.com",
            "full_name": "New Person",
            "usable_password": "true",
            "password1": PASSWORD,
            "password2": PASSWORD,
        },
    )
    assert response.status_code == 302
    user = User.objects.get(email="new@example.com")
    assert user.check_password(PASSWORD)
    assert client.get(reverse("admin:accounts_user_changelist") + "?q=new").status_code == 200
    assert client.get(reverse("admin:accounts_user_change", args=[user.pk])).status_code == 200
