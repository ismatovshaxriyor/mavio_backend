"""Every change to products and their onboarding."""

from urllib.parse import urlsplit

from django.db import transaction
from django.utils import timezone
from rest_framework import status

from apps.agent.services import create_state, stop_runs
from apps.audit.models import Action
from apps.audit.services import record
from apps.content import services as content
from apps.core import files
from apps.core.errors import APIError
from apps.intelligence.services import cancel_syncs, stored_files
from apps.products import selectors
from apps.products.images import to_icon
from apps.products.locking import lock_product, product_write
from apps.products.models import Onboarding, OnboardingMode, Product, ProductStatus
from apps.workspaces.access import get_product_or_404, get_workspace_or_404, require
from apps.workspaces.models import ProductAccess, Workspace


def _audit(product, action, summary, *, user, ip, metadata=None):
    record(
        product.workspace,
        action,
        actor=user,
        ip=ip,
        target=product,
        target_label=product.name,
        summary=summary,
        metadata=metadata,
        product=product,
    )


def _domain(url: str) -> str:
    return (urlsplit(url).hostname or "")[:253] if url else ""


def _lock_workspace(workspace_id):
    Workspace.objects.select_for_update(no_key=True).filter(pk=workspace_id).first()


@transaction.atomic
def create_product(user, workspace_id, *, ip, **fields) -> Product:
    _lock_workspace(workspace_id)
    membership = get_workspace_or_404(user, workspace_id).membership
    require(membership, "product.manage")
    fields.setdefault("timezone", membership.workspace.default_timezone)
    website = fields.get("website_url", "")
    product = Product.objects.create(
        workspace=membership.workspace, domain=_domain(website), **fields
    )
    Onboarding.objects.create(
        product=product, mode=OnboardingMode.WEBSITE if website else OnboardingMode.MANUAL
    )
    create_state(product)
    if not membership.all_products:
        ProductAccess.objects.create(membership=membership, product=product)
    product.membership = membership
    _audit(product, Action.PRODUCT_CREATED, f"Created product {product.name}", user=user, ip=ip)
    return product


def update_product(user, product_id, *, ip, **fields) -> Product:
    with product_write(user, product_id, "product.manage") as product:
        changed = sorted(name for name, value in fields.items() if getattr(product, name) != value)
        if changed:
            for name in changed:
                setattr(product, name, fields[name])
            extra = []
            if "website_url" in changed:
                product.domain = _domain(product.website_url)
                extra = ["domain"]
            product.save(update_fields=[*changed, *extra, "updated_at"])
            _audit(
                product,
                Action.PRODUCT_UPDATED,
                f"Updated product {product.name}",
                user=user,
                ip=ip,
                metadata={"fields": changed},
            )
    return product


def archive_product(user, product_id, *, ip) -> Product:
    with product_write(user, product_id, "product.manage", allow_archived=True) as product:
        if product.status != ProductStatus.ARCHIVED:
            product.status = ProductStatus.ARCHIVED
            product.archived_at = timezone.now()
            product.save(update_fields=["status", "archived_at", "updated_at"])
            cancel_syncs(product)
            stop_runs(product, "product_archived")
            _audit(
                product,
                Action.PRODUCT_ARCHIVED,
                f"Archived product {product.name}",
                user=user,
                ip=ip,
            )
    return product


def restore_product(user, product_id, *, ip) -> Product:
    with product_write(user, product_id, "product.manage", allow_archived=True) as product:
        if product.status == ProductStatus.ARCHIVED:
            product.status = ProductStatus.ACTIVE
            product.archived_at = None
            product.save(update_fields=["status", "archived_at", "updated_at"])
            _audit(
                product,
                Action.PRODUCT_RESTORED,
                f"Restored product {product.name}",
                user=user,
                ip=ip,
            )
    return product


@transaction.atomic
def delete_product(user, product_id, *, confirm_name, ip):
    workspace_id = get_product_or_404(user, product_id).workspace_id
    # The workspace first: member and invitation changes hand out access to products under it.
    _lock_workspace(workspace_id)
    lock_product(product_id, allow_archived=True, for_delete=True)
    product = get_product_or_404(user, product_id)
    require(product.membership, "product.delete")
    if confirm_name != product.name:
        raise APIError(
            "confirm_name_mismatch",
            "The name does not match the product name.",
            status.HTTP_400_BAD_REQUEST,
        )
    names = [product.icon, *stored_files(product), *content.stored_files(product)]
    record(
        product.workspace,
        Action.PRODUCT_DELETED,
        actor=user,
        ip=ip,
        target=product,
        target_label=product.name,
        summary=f"Deleted product {product.name}",
        product_scoped=True,
    )
    product.delete()
    files.delete_on_commit(*names)


def _audit_icon(product, *, user, ip):
    _audit(
        product,
        Action.PRODUCT_UPDATED,
        f"Updated product {product.name}",
        user=user,
        ip=ip,
        metadata={"fields": ["icon"]},
    )


@files.discard_on_rollback()
def set_icon(user, product_id, upload, *, ip) -> Product:
    icon = to_icon(upload)
    with product_write(user, product_id, "product.manage") as product:
        old = product.icon
        product.icon = files.save("icons", ".png", icon)
        product.save(update_fields=["icon", "updated_at"])
        _audit_icon(product, user=user, ip=ip)
        files.delete_on_commit(old)
    return product


def remove_icon(user, product_id, *, ip):
    with product_write(user, product_id, "product.manage") as product:
        if product.icon:
            files.delete_on_commit(product.icon)
            product.icon = ""
            product.save(update_fields=["icon", "updated_at"])
            _audit_icon(product, user=user, ip=ip)


def save_onboarding(user, product_id, **fields) -> Product:
    """ "Save & exit": where the user is, not what they typed."""
    with product_write(user, product_id, "product.manage") as product:
        onboarding = product.onboarding
        for name, value in fields.items():
            setattr(onboarding, name, value)
        onboarding.save(update_fields=[*fields, "updated_at"])
    return product


def finish_onboarding(user, product_id, *, ip) -> Product:
    with product_write(user, product_id, "product.manage") as product:
        onboarding = product.onboarding
        if onboarding.completed_at is None:
            missing = [
                {"step": step["step"], "fields": step["missing"]}
                for step in selectors.onboarding_steps(product)[:-1]
                if not step["met"]
            ]
            if missing:
                raise APIError(
                    "onboarding_incomplete",
                    "Some required information is missing.",
                    status.HTTP_409_CONFLICT,
                    details={"missing": missing},
                )
            onboarding.completed_at = timezone.now()
            onboarding.current_step = 7
            onboarding.save(update_fields=["completed_at", "current_step", "updated_at"])
            _audit(
                product,
                Action.ONBOARDING_FINISHED,
                f"Finished the setup of {product.name}",
                user=user,
                ip=ip,
            )
    return product
