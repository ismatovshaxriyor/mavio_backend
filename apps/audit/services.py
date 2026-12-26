from apps.audit.models import ActorType, AuditEvent

SECRET_KEY_PARTS = ("token", "password", "secret", "key")


def _refuse_secrets(value):
    if isinstance(value, dict):
        for name, item in value.items():
            if any(part in str(name).lower() for part in SECRET_KEY_PARTS):
                raise ValueError(f"Audit metadata must not hold secrets: {name}")
            _refuse_secrets(item)
    elif isinstance(value, list | tuple):
        for item in value:
            _refuse_secrets(item)


def record(
    workspace,
    action,
    *,
    actor=None,
    actor_type=ActorType.HUMAN,
    target,
    target_label,
    summary,
    metadata=None,
    product=None,
    product_scoped=False,
    ip=None,
) -> AuditEvent:
    """Write one event in the caller's transaction: if it fails, the action fails with it."""
    metadata = metadata or {}
    _refuse_secrets(metadata)
    return AuditEvent.objects.create(
        workspace=workspace,
        action=action,
        actor=actor,
        actor_type=actor_type,
        actor_label=(actor.full_name if actor else actor_type.label)[:150],
        target_type=target._meta.model_name,
        target_id=str(target.pk),
        target_label=target_label[:254],
        summary=summary[:500],
        metadata=metadata,
        product=product,
        product_scoped=product_scoped or product is not None,
        ip=ip,
    )
