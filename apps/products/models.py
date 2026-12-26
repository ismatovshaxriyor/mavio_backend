from django.db import models

from apps.core.models import TimeStampedUUIDModel


class ProductStatus(models.TextChoices):
    ACTIVE = "active"
    ARCHIVED = "archived"


class Product(TimeStampedUUIDModel):
    workspace = models.ForeignKey("workspaces.Workspace", models.CASCADE, related_name="products")
    name = models.CharField(max_length=150)
    website_url = models.URLField(blank=True)
    status = models.CharField(max_length=10, choices=ProductStatus, default=ProductStatus.ACTIVE)

    def __str__(self):
        return self.name
