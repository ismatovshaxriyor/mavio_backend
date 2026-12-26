"""The only way to reach a workspace or a product. What you may not see does not exist."""

from django.http import Http404
from rest_framework import status

from apps.core.errors import APIError
from apps.products.models import Product
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.permissions import has_permission


def get_workspace_or_404(user, workspace_id) -> Workspace:
    """The workspace, with the user's membership as `.membership`."""
    membership = (
        Membership.objects.select_related("workspace", "user")
        .filter(user=user, workspace_id=workspace_id)
        .first()
    )
    if membership is None:
        raise Http404
    workspace = membership.workspace
    workspace.membership = membership
    return workspace


def accessible_products(membership):
    """Products of the workspace this member may see."""
    queryset = Product.objects.filter(workspace_id=membership.workspace_id)
    if not membership.all_products:
        queryset = queryset.filter(accesses__membership=membership)
    return queryset


def get_product_or_404(user, product_id) -> Product:
    """The product, with the user's membership as `.membership`."""
    product = Product.objects.filter(pk=product_id, workspace__memberships__user=user).first()
    if product is None:
        raise Http404
    membership = get_workspace_or_404(user, product.workspace_id).membership
    if not accessible_products(membership).filter(pk=product.pk).exists():
        raise Http404
    product.membership = membership
    return product


def permission_denied(message="Your role does not allow this action.") -> APIError:
    return APIError("permission_denied", message, status.HTTP_403_FORBIDDEN)


def require(membership, permission: str) -> None:
    if not has_permission(membership.role, permission):
        raise permission_denied()
