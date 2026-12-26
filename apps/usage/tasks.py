from celery import shared_task

from apps.usage import services


@shared_task
def settle_expired_reservations():
    services.settle_expired()
