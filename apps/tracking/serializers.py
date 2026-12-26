from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.metrics import MetricSerializer
from apps.tracking import links, selectors
from apps.tracking.models import TrackedLink

_UTM = r"^[A-Za-z0-9_.-]{0,60}$"
STATUSES = ("active", "disabled", "not_configured")


class TrackingInputSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    destination_url = serializers.CharField(max_length=500)
    utm_source = serializers.RegexField(_UTM, default="telegram", allow_blank=True)
    utm_medium = serializers.RegexField(_UTM, default="social", allow_blank=True)
    utm_campaign = serializers.RegexField(_UTM, default="", allow_blank=True)
    utm_content_per_post = serializers.BooleanField(default=True)


class TrackingSerializer(serializers.Serializer):
    status = serializers.ChoiceField(STATUSES)
    short_links = serializers.BooleanField(help_text="False while no short domain is set.")
    enabled = serializers.BooleanField()
    destination_url = serializers.CharField(allow_null=True)
    utm_source = serializers.CharField(allow_blank=True)
    utm_medium = serializers.CharField(allow_blank=True)
    utm_campaign = serializers.CharField(allow_blank=True)
    utm_content_per_post = serializers.BooleanField()
    preview_url = serializers.CharField(allow_null=True)
    clicks = MetricSerializer(help_text="All time.")


class LinkDaySerializer(serializers.Serializer):
    day = serializers.DateField()
    clicks = serializers.IntegerField(source="click")
    repeats = serializers.IntegerField(source="repeat")
    bots = serializers.IntegerField(source="bot")
    previews = serializers.IntegerField(source="preview")
    heads = serializers.IntegerField(source="head")
    before_publication = serializers.IntegerField(source="early")
    tests = serializers.IntegerField(source="test")


class LinkSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    content_id = serializers.UUIDField(allow_null=True)
    clicks = serializers.SerializerMethodField()

    class Meta:
        model = TrackedLink
        fields = ["id", "url", "destination", "content_id", "enabled", "clicks", "created_at"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_url(self, link):
        return links.short_url(link)

    @extend_schema_field(MetricSerializer)
    def get_clicks(self, link):
        return selectors.link_clicks(link)


class LinkDetailSerializer(LinkSerializer):
    days = serializers.SerializerMethodField()

    class Meta(LinkSerializer.Meta):
        fields = [*LinkSerializer.Meta.fields, "days"]

    @extend_schema_field(LinkDaySerializer(many=True))
    def get_days(self, link):
        return LinkDaySerializer(selectors.days(link), many=True).data


class LinkCreateSerializer(serializers.Serializer):
    url = serializers.CharField(max_length=1000)


class LinkUpdateSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()


class LinkTestSerializer(serializers.Serializer):
    destination = serializers.CharField()
    reachable = serializers.BooleanField()
    http_status = serializers.IntegerField(allow_null=True)
    failure_code = serializers.CharField(allow_null=True)
    utm_preserved = serializers.BooleanField(allow_null=True)
    link = LinkSerializer(allow_null=True, help_text="Open it, then read it for the click.")
