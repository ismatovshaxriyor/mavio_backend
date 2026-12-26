from celery import shared_task

from apps.content import factcheck


@shared_task(soft_time_limit=120, time_limit=150)
def check_facts(check_id):
    factcheck.run(check_id)
