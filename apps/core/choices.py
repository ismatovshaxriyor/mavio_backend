from django.db import models


class Language(models.TextChoices):
    EN_US = "en-US", "English (US)"
    ES = "es", "Spanish"
