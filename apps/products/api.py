"""What every product-scoped view shares. Access is checked before anything else."""

from apps.workspaces.access import get_product_or_404, require

READ_ERRORS = {401: "not_authenticated", 403: "email_not_verified", 404: "not_found"}
WRITE_ERRORS = {
    400: "validation_error",
    401: "not_authenticated",
    403: "permission_denied, email_not_verified, csrf_failed",
    404: "not_found",
    409: "product_archived",
}


def write_errors(**extra):
    """WRITE_ERRORS with more codes per status: write_errors(c409="version_conflict")."""
    errors = dict(WRITE_ERRORS)
    for name, codes in extra.items():
        status = int(name[1:])
        errors[status] = f"{errors[status]}, {codes}" if status in errors else codes
    return errors


def product_for(request, product_id, permission="workspace.view"):
    product = get_product_or_404(request.user, product_id)
    require(product.membership, permission)
    return product


def validated(serializer_class, data, **kwargs):
    serializer = serializer_class(data=data, **kwargs)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data
