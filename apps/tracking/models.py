from django.db import models

from apps.core.models import TimeStampedUUIDModel


class Tracking(TimeStampedUUIDModel):
    """How one product's links are tracked."""

    product = models.OneToOneField("products.Product", models.CASCADE, related_name="tracking")
    enabled = models.BooleanField(default=False)
    destination_url = models.CharField(max_length=500)  # the product's own site
    utm_source = models.CharField(max_length=60, blank=True, default="telegram")
    utm_medium = models.CharField(max_length=60, blank=True, default="social")
    utm_campaign = models.CharField(max_length=60, blank=True)
    utm_content_per_post = models.BooleanField(default=True)

    def __str__(self):
        return f"tracking of {self.product_id}"


class TrackedLink(TimeStampedUUIDModel):
    """A short address. Its slug and destination never change (migration 0002): a person
    approved a post on the strength of them. It outlives its post and its product, so that what
    is already in a channel keeps working."""

    product = models.ForeignKey(
        "products.Product", models.SET_NULL, null=True, related_name="tracked_links"
    )
    content = models.ForeignKey("content.Content", models.SET_NULL, null=True, related_name="+")
    slug = models.CharField(max_length=16, unique=True)
    destination = models.CharField(max_length=2000)  # with the UTM parameters
    source_url = models.CharField(max_length=2000)  # as it was written
    enabled = models.BooleanField(default=True)
    is_test = models.BooleanField(default=False)
    created_by_name = models.CharField(max_length=150)

    def __str__(self):
        return self.slug


class Kind(models.TextChoices):
    CLICK = "click"  # a person, as far as can be told: the only kind that is a click
    REPEAT = "repeat"  # the same visitor again shortly after
    BOT = "bot"
    PREVIEW = "preview"  # a messenger or a site fetching the link to show it
    HEAD = "head"
    EARLY = "early"  # before any post with the link was out: the team trying it
    TEST = "test"


class ClickEvent(models.Model):
    """One request of a link. No address and no user agent, only a hash that changes daily.
    Deleted after `RETENTION`."""

    id = models.UUIDField(primary_key=True)  # made at the redirect: recording twice is once
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    link = models.ForeignKey(TrackedLink, models.CASCADE, related_name="events")
    at = models.DateTimeField()
    kind = models.CharField(max_length=7, choices=Kind)
    visitor = models.CharField(max_length=32)

    class Meta:
        indexes = [
            models.Index(fields=["link", "visitor", "at"], name="click_visitor"),
            models.Index(fields=["at"], name="click_age"),
        ]

    def __str__(self):
        return f"{self.kind} of {self.link_id}"


class ClickDaily(models.Model):
    """Counts of one link on one day of the product's time zone. What reports read."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    link = models.ForeignKey(TrackedLink, models.CASCADE, related_name="days")
    day = models.DateField()
    click = models.PositiveIntegerField(default=0)
    repeat = models.PositiveIntegerField(default=0)
    bot = models.PositiveIntegerField(default=0)
    preview = models.PositiveIntegerField(default=0)
    head = models.PositiveIntegerField(default=0)
    early = models.PositiveIntegerField(default=0)
    test = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["link", "day"], name="click_daily_once")]

    def __str__(self):
        return f"{self.day} of {self.link_id}"
