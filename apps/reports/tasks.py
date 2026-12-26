from celery import shared_task

from apps.reports import weekly


@shared_task
def weekly_reports():
    weekly.make_due()
