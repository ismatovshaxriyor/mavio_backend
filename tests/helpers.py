"""Shared builders for API tests."""

import re

from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.products.models import Onboarding, Product
from apps.workspaces.models import Membership, ProductAccess, Role, Workspace

PASSWORD = "correct-horse-battery"
NEW_PASSWORD = "another-long-passphrase"


def make_user(email="owner@example.com", *, verified=True, name=None) -> User:
    return User.objects.create_user(
        email,
        PASSWORD,
        full_name=name or email.split("@")[0].title(),
        email_verified_at=timezone.now() if verified else None,
    )


def client_for(user=None, **kwargs) -> APIClient:
    client = APIClient(**kwargs)
    if user is not None:
        client.force_login(user)
    return client


def make_workspace(owner, name="Acme") -> Workspace:
    workspace = Workspace.objects.create(name=name)
    Membership.objects.create(workspace=workspace, user=owner, role=Role.OWNER, all_products=True)
    return workspace


def add_member(workspace, email, role, *, products=None, user=None) -> Membership:
    """A member with access to `products`, or to all products when None."""
    membership = Membership.objects.create(
        workspace=workspace,
        user=user or make_user(email),
        role=role,
        all_products=products is None,
    )
    for product in products or []:
        ProductAccess.objects.create(membership=membership, product=product)
    return membership


def make_product(workspace, name="LaunchKit") -> Product:
    product = Product.objects.create(workspace=workspace, name=name)
    Onboarding.objects.create(product=product)
    return product


def token_in(message) -> str:
    return re.search(r"#token=([\w-]+)", message.body).group(1)


def request_from(address="198.51.100.7"):
    return RequestFactory().post("/", REMOTE_ADDR=address)


def assert_error(response, status, code):
    assert response.status_code == status, response.content
    error = response.json()["error"]
    assert error["code"] == code, error
    return error
