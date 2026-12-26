from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.serializers import EmailAddressField, PasswordField
from apps.workspaces.access import accessible_products
from apps.workspaces.models import (
    ASSIGNABLE_ROLES,
    Invitation,
    InvitationStatus,
    Membership,
    Role,
    Workspace,
)
from apps.workspaces.permissions import permissions_of


class ProductRefSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class PersonSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    full_name = serializers.CharField()
    email = serializers.EmailField()


class MyMembershipSerializer(serializers.ModelSerializer):
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = Membership
        fields = ["id", "role", "all_products", "permissions"]

    def get_permissions(self, membership) -> list[str]:
        return permissions_of(membership.role)


class WorkspaceWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Workspace
        fields = ["name", "default_language", "default_timezone"]


class WorkspaceSerializer(serializers.ModelSerializer):
    """Serializes the user's membership: the workspace as that member sees it."""

    id = serializers.UUIDField(source="workspace.id")
    name = serializers.CharField(source="workspace.name")
    default_language = serializers.ChoiceField(
        source="workspace.default_language",
        choices=Workspace._meta.get_field("default_language").choices,
    )
    default_timezone = serializers.CharField(source="workspace.default_timezone")
    created_at = serializers.DateTimeField(source="workspace.created_at")
    owner = serializers.SerializerMethodField()
    membership = MyMembershipSerializer(source="*")

    class Meta:
        model = Membership
        fields = [
            "id",
            "name",
            "default_language",
            "default_timezone",
            "created_at",
            "owner",
            "membership",
        ]

    @extend_schema_field(PersonSerializer)
    def get_owner(self, membership):
        owners = getattr(membership.workspace, "owners", None)
        if owners is None:
            owners = membership.workspace.memberships.filter(role=Role.OWNER).select_related("user")
        return PersonSerializer(owners[0].user).data


def _visible_ids(context) -> set | None:
    """Product ids the requester may see; None means all of them."""
    if "visible" not in context:
        viewer = context["viewer"]
        context["visible"] = (
            None
            if viewer.all_products
            else set(accessible_products(viewer).values_list("pk", flat=True))
        )
    return context["visible"]


def _product_refs(products, context):
    visible = _visible_ids(context)
    shown = [p for p in products if visible is None or p.pk in visible]
    return ProductRefSerializer(sorted(shown, key=lambda p: (p.name, str(p.pk))), many=True).data


class MemberSerializer(serializers.ModelSerializer):
    user = PersonSerializer()
    products = serializers.SerializerMethodField()
    is_you = serializers.SerializerMethodField()

    class Meta:
        model = Membership
        fields = ["id", "user", "role", "all_products", "products", "joined_at", "is_you"]

    @extend_schema_field(ProductRefSerializer(many=True))
    def get_products(self, membership):
        return _product_refs([a.product for a in membership.accesses.all()], self.context)

    def get_is_you(self, membership) -> bool:
        return membership.pk == self.context["viewer"].pk


class MemberUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=ASSIGNABLE_ROLES, required=False)
    all_products = serializers.BooleanField(required=False)
    product_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, max_length=200
    )


class TransferOwnershipSerializer(serializers.Serializer):
    member_id = serializers.UUIDField()
    password = PasswordField()


class InvitationCreateSerializer(serializers.Serializer):
    email = EmailAddressField()
    role = serializers.ChoiceField(choices=ASSIGNABLE_ROLES)
    all_products = serializers.BooleanField(default=False)
    product_ids = serializers.ListField(child=serializers.UUIDField(), default=list, max_length=200)


class InvitationSerializer(serializers.ModelSerializer):
    status = serializers.ChoiceField(source="effective_status", choices=InvitationStatus.choices)
    products = serializers.SerializerMethodField()
    invited_by = serializers.CharField(source="invited_by.full_name", default=None, allow_null=True)

    class Meta:
        model = Invitation
        fields = [
            "id",
            "email",
            "role",
            "all_products",
            "products",
            "status",
            "invited_by",
            "sent_at",
            "expires_at",
        ]

    @extend_schema_field(ProductRefSerializer(many=True))
    def get_products(self, invitation):
        return _product_refs(invitation.products.all(), self.context)


class InvitationFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=InvitationStatus.choices, required=False)


class WorkspaceRefSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class MyInvitationSerializer(serializers.ModelSerializer):
    workspace = WorkspaceRefSerializer()
    products = ProductRefSerializer(many=True)
    invited_by = serializers.CharField(source="invited_by.full_name", default=None, allow_null=True)

    class Meta:
        model = Invitation
        fields = ["id", "workspace", "role", "all_products", "products", "invited_by", "expires_at"]
