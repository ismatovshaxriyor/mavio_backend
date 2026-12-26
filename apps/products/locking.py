"""Every write under a product goes through here.

The product row is locked first, so writes of one product are applied one after the other and
none can slip in after it was archived.
"""

from contextlib import contextmanager

from django.db import transaction
from django.http import Http404
from rest_framework import status

from apps.core.errors import APIError
from apps.products.models import Product, ProductStatus
from apps.workspaces.access import get_product_or_404, require


def lock_product(product_id, *, allow_archived=False, for_delete=False) -> Product:
    """Call inside a transaction. Jobs without a user use this; requests use `product_write`."""
    product = Product.objects.select_for_update(no_key=not for_delete).filter(pk=product_id).first()
    if product is None:
        raise Http404
    if product.status == ProductStatus.ARCHIVED and not allow_archived:
        raise APIError(
            "product_archived",
            "This product is archived and read-only. Restore it to make changes.",
            status.HTTP_409_CONFLICT,
        )
    return product


@contextmanager
def product_write(user, product_id, permission, *, allow_archived=False):
    """The locked product with the user's membership, both as they are under the lock."""
    with transaction.atomic():
        lock_product(product_id, allow_archived=allow_archived)
        product = get_product_or_404(user, product_id)
        require(product.membership, permission)
        yield product
