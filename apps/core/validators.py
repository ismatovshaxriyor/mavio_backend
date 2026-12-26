from zoneinfo import available_timezones

from django.core.exceptions import ValidationError


def validate_timezone(value):
    """An IANA zone name such as Europe/Madrid."""
    if value == "localtime" or value not in available_timezones():
        raise ValidationError("Unknown time zone.")
