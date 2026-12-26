from datetime import timedelta

from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from apps.integrations import services
from apps.integrations.models import TelegramConnection
from apps.products.models import ProductStatus

CHECK_EVERY = timedelta(minutes=10)


@shared_task
def check_connections():
    due = Q(checked_at=None) | Q(checked_at__lt=timezone.now() - CHECK_EVERY)
    ids = (
        TelegramConnection.objects.filter(due, product__status=ProductStatus.ACTIVE)
        .exclude(token_encrypted="")
        .values_list("pk", flat=True)
    )
    for connection_id in ids:
        check_connection.delay(str(connection_id))


@shared_task
def check_connection(connection_id):
    services.check_health(connection_id)
