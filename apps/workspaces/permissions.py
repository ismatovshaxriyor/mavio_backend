"""Which role may do what, following the role table of the plan."""

from apps.workspaces.models import Role

_EVERYONE = frozenset(Role.values)
_EDITORS = frozenset({Role.OWNER, Role.ADMIN, Role.EDITOR})
_MANAGERS = frozenset({Role.OWNER, Role.ADMIN})
_OWNER = frozenset({Role.OWNER})

PERMISSIONS = {
    "workspace.view": _EVERYONE,
    "workspace.manage": _MANAGERS,
    "members.manage": _MANAGERS,
    "audit.view": _MANAGERS,
    "content.edit": _EDITORS,
    "product.manage": _MANAGERS,
    "content.approve": _MANAGERS,
    "strategy.approve": _MANAGERS,
    "integrations.manage": _MANAGERS,
    "agent.pause": _MANAGERS,
    "budget.manage": _OWNER,
    "product.delete": _OWNER,
    "ownership.transfer": _OWNER,
}


def has_permission(role: str, permission: str) -> bool:
    return role in PERMISSIONS[permission]


def permissions_of(role: str) -> list[str]:
    return sorted(name for name, roles in PERMISSIONS.items() if role in roles)
