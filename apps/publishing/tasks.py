from celery import shared_task

from apps.publishing import dispatch


@shared_task
def tick():
    dispatch.tick()


@shared_task
def send_publication(publication_id):
    # Safe to deliver twice: only a row still `validating` is sent.
    dispatch.send(publication_id)
