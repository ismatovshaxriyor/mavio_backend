"""Every change to workspaces, members and invitations.

All of them lock the workspace row first and read the actor's membership under that lock, so
concurrent requests are applied one after the other and see each other's results.
"""

from datetime import timedelta

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.accounts import emails
from apps.accounts.services import check_current_password
from apps.audit.models import Action
from apps.audit.services import record
from apps.core import ratelimit
from apps.core.errors import APIError
from apps.core.tokens import hash_token, new_token
from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.usage.services import create_budget
from apps.workspaces.access import (
    accessible_products,
    get_workspace_or_404,
    permission_denied,
    require,
)
from apps.workspaces.models import (
    Invitation,
    InvitationStatus,
    Membership,
    ProductAccess,
    Role,
    Workspace,
)
from apps.workspaces.permissions import has_permission

INVITATION_LIFETIME = timedelta(days=7)
_RANK = {Role.VIEWER: 0, Role.EDITOR: 1, Role.ADMIN: 2, Role.OWNER: 3}


def _conflict(code, message):
    return APIError(code, message, status.HTTP_409_CONFLICT)


def _lock(workspace_id):
    Workspace.objects.select_for_update(no_key=True).filter(pk=workspace_id).first()


def _locked_actor(user, workspace_id, permission) -> Membership:
    """Call inside a transaction."""
    _lock(workspace_id)
    membership = get_workspace_or_404(user, workspace_id).membership
    require(membership, permission)
    return membership


def _target(actor, member_id) -> Membership:
    target = (
        Membership.objects.select_related("user")
        .filter(pk=member_id, workspace_id=actor.workspace_id)
        .first()
    )
    if target is None:
        raise Http404
    if target.user_id == actor.user_id:
        raise APIError(
            "cannot_modify_self",
            "You cannot change or remove your own membership.",
            status.HTTP_403_FORBIDDEN,
        )
    if target.role == Role.OWNER:
        raise APIError(
            "owner_protected",
            "The owner can only change through an ownership transfer.",
            status.HTTP_403_FORBIDDEN,
        )
    return target


def _grantable_products(actor, all_products, product_ids) -> list:
    """The products to assign, all of them within the actor's own access."""
    if all_products:
        if not actor.all_products:
            raise permission_denied("You cannot grant access to all products.")
        if product_ids:
            raise ValidationError({"product_ids": ["Leave empty when all_products is true."]})
        return []
    products = list(accessible_products(actor).filter(pk__in=product_ids))
    if len(products) != len(set(product_ids)):
        # The same answer for a product of another workspace and for one hidden from the actor.
        raise ValidationError({"product_ids": ["Unknown product."]})
    return products


def _limit_invitation_mail(user, workspace_id):
    ratelimit.hit("invite-user", str(user.pk), 20, 60 * 60)
    ratelimit.hit("invite-workspace", str(workspace_id), 100, 24 * 60 * 60)


def _revoke_sent_invitations(workspace, sender, *, actor, ip):
    """Someone who may no longer invite leaves no open invitations behind."""
    sent = Invitation.objects.filter(
        workspace=workspace,
        invited_by=sender,
        status=InvitationStatus.PENDING,
        expires_at__gt=timezone.now(),
    )
    for invitation in sent:
        invitation.status = InvitationStatus.REVOKED
        invitation.save(update_fields=["status", "updated_at"])
        record(
            workspace,
            Action.INVITATION_REVOKED,
            actor=actor,
            ip=ip,
            target=invitation,
            target_label=invitation.email,
            summary=f"Revoked the invitation for {invitation.email}: the sender lost that right",
        )


def _member_name(membership):
    return membership.user.full_name


@transaction.atomic
def create_workspace(user, *, ip, **fields) -> Membership:
    workspace = Workspace.objects.create(**fields)
    create_budget(workspace)
    membership = Membership.objects.create(
        workspace=workspace, user=user, role=Role.OWNER, all_products=True
    )
    record(
        workspace,
        Action.WORKSPACE_CREATED,
        actor=user,
        ip=ip,
        target=workspace,
        target_label=workspace.name,
        summary=f"Created workspace {workspace.name}",
    )
    workspace.membership = membership
    return membership


@transaction.atomic
def update_workspace(user, workspace_id, *, ip, **fields) -> Membership:
    actor = _locked_actor(user, workspace_id, "workspace.manage")
    workspace = actor.workspace
    changed = sorted(name for name, value in fields.items() if getattr(workspace, name) != value)
    if changed:
        for name in changed:
            setattr(workspace, name, fields[name])
        workspace.save(update_fields=[*changed, "updated_at"])
        record(
            workspace,
            Action.WORKSPACE_UPDATED,
            actor=user,
            ip=ip,
            target=workspace,
            target_label=workspace.name,
            summary="Updated workspace settings",
            metadata={"fields": changed},
        )
    return actor


@transaction.atomic
def update_member(
    user, workspace_id, member_id, *, ip, role=None, all_products=None, product_ids=None
) -> tuple[Membership, Membership]:
    """Returns (actor, changed member)."""
    actor = _locked_actor(user, workspace_id, "members.manage")
    target = _target(actor, member_id)
    old_role = target.role
    new_role = role or old_role
    access_requested = all_products is not None or product_ids is not None
    new_all = target.all_products if all_products is None else all_products

    old_ids = set(target.accesses.values_list("product_id", flat=True))
    visible = set(accessible_products(actor).values_list("pk", flat=True))
    new_ids = old_ids
    if access_requested:
        if not actor.all_products and target.all_products:
            raise permission_denied("You cannot change the access of this member.")
        if new_all:
            _grantable_products(actor, True, product_ids)
            new_ids = set()
        else:
            requested = old_ids & visible if product_ids is None else set(product_ids)
            _grantable_products(actor, False, requested)
            # Products the actor cannot see stay as they are.
            new_ids = requested | (old_ids - visible)
    if not actor.all_products and _RANK[new_role] > _RANK[old_role]:
        if new_all or new_ids - visible:
            raise permission_denied("This member has access to products you do not.")

    access_changed = new_all != target.all_products or new_ids != old_ids
    target.role = new_role
    target.all_products = new_all
    target.save(update_fields=["role", "all_products", "updated_at"])
    if access_changed:
        target.accesses.exclude(product_id__in=new_ids).delete()
        ProductAccess.objects.bulk_create(
            ProductAccess(membership=target, product_id=pk) for pk in new_ids - old_ids
        )
        record(
            actor.workspace,
            Action.MEMBER_ACCESS_CHANGED,
            actor=user,
            ip=ip,
            target=target,
            target_label=target.user.email,
            summary=f"Changed product access of {_member_name(target)}",
            metadata={"all_products": new_all, "product_ids": sorted(map(str, new_ids))},
        )
    if new_role != old_role:
        event = record(
            actor.workspace,
            Action.MEMBER_ROLE_CHANGED,
            actor=user,
            ip=ip,
            target=target,
            target_label=target.user.email,
            summary=f"Changed role of {_member_name(target)} from {old_role} to {new_role}",
            metadata={"from": old_role, "to": new_role},
        )
        _notify_role(actor.workspace, target, new_role, event)
        if not has_permission(new_role, "members.manage"):
            _revoke_sent_invitations(actor.workspace, target.user, actor=user, ip=ip)
    return actor, target


def _notify_role(workspace, membership, role, event):
    notify(
        workspace,
        Category.TEAM,
        "Your role changed",
        f"You are now {role} in {workspace.name}.",
        users=[membership.user],
        target_type="membership",
        target_id=membership.pk,
        dedupe_key=f"role_changed:{event.pk}",
    )


@transaction.atomic
def remove_member(user, workspace_id, member_id, *, ip):
    actor = _locked_actor(user, workspace_id, "members.manage")
    target = _target(actor, member_id)
    record(
        actor.workspace,
        Action.MEMBER_REMOVED,
        actor=user,
        ip=ip,
        target=target,
        target_label=target.user.email,
        summary=f"Removed {_member_name(target)} from the workspace",
    )
    _revoke_sent_invitations(actor.workspace, target.user, actor=user, ip=ip)
    target.delete()


@transaction.atomic
def leave(user, workspace_id, *, ip):
    membership = _locked_actor(user, workspace_id, "workspace.view")
    if membership.role == Role.OWNER:
        raise _conflict("owner_cannot_leave", "Transfer ownership before leaving.")
    record(
        membership.workspace,
        Action.MEMBER_LEFT,
        actor=user,
        ip=ip,
        target=membership,
        target_label=user.email,
        summary=f"{user.full_name} left the workspace",
    )
    _revoke_sent_invitations(membership.workspace, user, actor=user, ip=ip)
    membership.delete()


@sensitive_variables()
def transfer_ownership(user, workspace_id, *, member_id, password, ip) -> Membership:
    require(get_workspace_or_404(user, workspace_id).membership, "ownership.transfer")
    check_current_password(user, password)
    with transaction.atomic():
        actor = _locked_actor(user, workspace_id, "ownership.transfer")
        target = (
            Membership.objects.select_related("user")
            .filter(pk=member_id, workspace_id=actor.workspace_id)
            .first()
        )
        if target is None:
            raise Http404
        if target.pk == actor.pk:
            raise ValidationError({"member_id": ["You already own this workspace."]})
        # Demote first: the database allows only one owner at any moment.
        actor.role = Role.ADMIN
        actor.save(update_fields=["role", "updated_at"])
        target.role = Role.OWNER
        target.all_products = True
        target.save(update_fields=["role", "all_products", "updated_at"])
        target.accesses.all().delete()
        event = record(
            actor.workspace,
            Action.OWNERSHIP_TRANSFERRED,
            actor=user,
            ip=ip,
            target=target,
            target_label=target.user.email,
            summary=f"Transferred ownership to {_member_name(target)}",
        )
        _notify_role(actor.workspace, target, Role.OWNER, event)
    return actor


def _check_not_member(workspace_id, email):
    if Membership.objects.filter(workspace_id=workspace_id, user__email=email).exists():
        raise _conflict("already_member", "This person is already a member.")


@sensitive_variables()
def _send_invitation(invitation, user, raw):
    emails.queue(
        "invitation",
        invitation.email,
        token=raw,
        context={
            "inviter": user.full_name,
            "workspace": invitation.workspace.name,
            "role": invitation.role,
        },
    )


@transaction.atomic
@sensitive_variables()
def invite(user, workspace_id, *, ip, email, role, all_products=False, product_ids=()):
    """Returns (actor, invitation)."""
    actor = _locked_actor(user, workspace_id, "members.manage")
    _check_not_member(workspace_id, email)
    products = _grantable_products(actor, all_products, product_ids)
    pending = Invitation.objects.filter(
        workspace_id=workspace_id, email=email, status=InvitationStatus.PENDING
    )
    pending.filter(expires_at__lte=timezone.now()).update(status=InvitationStatus.EXPIRED)
    if pending.exists():
        raise _conflict("invitation_pending", "An invitation for this email is already pending.")
    _limit_invitation_mail(user, workspace_id)
    raw = new_token()
    invitation = Invitation.objects.create(
        workspace=actor.workspace,
        email=email,
        role=role,
        all_products=all_products,
        token_hash=hash_token(raw),
        invited_by=user,
        expires_at=timezone.now() + INVITATION_LIFETIME,
    )
    invitation.products.set(products)
    record(
        actor.workspace,
        Action.MEMBER_INVITED,
        actor=user,
        ip=ip,
        target=invitation,
        target_label=email,
        summary=f"Invited {email} as {role}",
        metadata={"role": role, "all_products": all_products},
    )
    _send_invitation(invitation, user, raw)
    return actor, invitation


def _invitation(actor, invitation_id) -> Invitation:
    invitation = (
        Invitation.objects.select_related("workspace", "invited_by")
        .filter(pk=invitation_id, workspace_id=actor.workspace_id)
        .first()
    )
    if invitation is None:
        raise Http404
    return invitation


def _not_pending():
    return _conflict("invitation_not_pending", "This invitation can no longer be used.")


@transaction.atomic
@sensitive_variables()
def resend_invitation(user, workspace_id, invitation_id, *, ip):
    actor = _locked_actor(user, workspace_id, "members.manage")
    invitation = _invitation(actor, invitation_id)
    if invitation.status not in (InvitationStatus.PENDING, InvitationStatus.EXPIRED):
        raise _not_pending()
    _check_not_member(workspace_id, invitation.email)
    # Sending again grants the access again, so the sender must be able to grant it.
    product_ids = list(invitation.products.values_list("pk", flat=True))
    if not actor.all_products and (
        invitation.all_products
        or accessible_products(actor).filter(pk__in=product_ids).count() != len(product_ids)
    ):
        raise permission_denied("This invitation grants access you do not have.")
    others = Invitation.objects.filter(
        workspace_id=workspace_id, email=invitation.email, status=InvitationStatus.PENDING
    ).exclude(pk=invitation.pk)
    others.filter(expires_at__lte=timezone.now()).update(status=InvitationStatus.EXPIRED)
    if others.exists():
        raise _conflict("invitation_pending", "An invitation for this email is already pending.")
    ratelimit.hit("invite-resend", str(invitation.pk), 3, 60 * 60)
    _limit_invitation_mail(user, workspace_id)
    raw = new_token()
    invitation.token_hash = hash_token(raw)
    invitation.status = InvitationStatus.PENDING
    invitation.invited_by = user
    invitation.sent_at = timezone.now()
    invitation.expires_at = invitation.sent_at + INVITATION_LIFETIME
    invitation.save()
    record(
        actor.workspace,
        Action.INVITATION_RESENT,
        actor=user,
        ip=ip,
        target=invitation,
        target_label=invitation.email,
        summary=f"Sent the invitation for {invitation.email} again",
    )
    _send_invitation(invitation, user, raw)
    return actor, invitation


@transaction.atomic
def revoke_invitation(user, workspace_id, invitation_id, *, ip):
    actor = _locked_actor(user, workspace_id, "members.manage")
    invitation = _invitation(actor, invitation_id)
    if invitation.status not in (InvitationStatus.PENDING, InvitationStatus.EXPIRED):
        raise _not_pending()
    invitation.status = InvitationStatus.REVOKED
    invitation.save(update_fields=["status", "updated_at"])
    record(
        actor.workspace,
        Action.INVITATION_REVOKED,
        actor=user,
        ip=ip,
        target=invitation,
        target_label=invitation.email,
        summary=f"Revoked the invitation for {invitation.email}",
    )
    return actor, invitation


def _accept(user, invitation, *, ip) -> Membership:
    """Call inside a transaction, with the workspace locked and the invitation re-read."""
    if invitation.effective_status == InvitationStatus.EXPIRED:
        raise _conflict("invitation_expired", "This invitation has expired.")
    if invitation.status != InvitationStatus.PENDING:
        raise _not_pending()
    _check_not_member(invitation.workspace_id, user.email)
    workspace = invitation.workspace
    membership = Membership.objects.create(
        workspace=workspace,
        user=user,
        role=invitation.role,
        all_products=invitation.all_products,
    )
    ProductAccess.objects.bulk_create(
        ProductAccess(membership=membership, product=product)
        for product in invitation.products.filter(workspace=workspace)
    )
    invitation.status = InvitationStatus.ACCEPTED
    invitation.save(update_fields=["status", "updated_at"])
    record(
        workspace,
        Action.MEMBER_JOINED,
        actor=user,
        ip=ip,
        target=membership,
        target_label=user.email,
        summary=f"{user.full_name} joined as {membership.role}",
        metadata={"role": membership.role},
    )
    notify(
        workspace,
        Category.TEAM,
        "Invitation accepted",
        f"{user.full_name} joined {workspace.name} as {membership.role}.",
        permission="members.manage",
        exclude_user=user,
        target_type="membership",
        target_id=membership.pk,
        dedupe_key=f"invitation_accepted:{invitation.pk}",
    )
    workspace.membership = membership
    return membership


def _reread(invitation_id, workspace_id) -> Invitation:
    _lock(workspace_id)
    return Invitation.objects.select_related("workspace").get(pk=invitation_id)


@transaction.atomic
def accept_invitation(user, invitation_id, *, ip) -> Membership:
    found = Invitation.objects.filter(pk=invitation_id, email=user.email).first()
    if found is None:
        raise Http404
    return _accept(user, _reread(found.pk, found.workspace_id), ip=ip)


@transaction.atomic
@sensitive_variables()
def accept_invitation_token(user, *, token, ip) -> Membership:
    invalid = APIError("invalid_token", "This link is invalid or has expired.")
    token_hash = hash_token(token)
    found = Invitation.objects.filter(token_hash=token_hash).first()
    if found is None:
        raise invalid
    invitation = _reread(found.pk, found.workspace_id)
    if invitation.token_hash != token_hash:
        raise invalid  # sent again in the meantime
    if invitation.email != user.email:
        raise APIError(
            "invitation_email_mismatch",
            "This invitation was sent to a different email address.",
            status.HTTP_403_FORBIDDEN,
        )
    return _accept(user, invitation, ip=ip)
