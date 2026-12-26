from datetime import datetime

from celery import shared_task

from apps.tracking import clicks


@shared_task
def record_click(event_id, link_id, kind, visitor, at):
    clicks.record(event_id, link_id, kind, visitor, datetime.fromisoformat(at))
