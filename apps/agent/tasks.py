from celery import shared_task

from apps.agent import automation, engine, services


# The time limits end a worker that hangs; its run is then taken as lost.
@shared_task(soft_time_limit=900, time_limit=960)
def execute_run(run_id: str):
    """Only the id travels through the broker."""
    engine.execute(run_id)


@shared_task
def automate():
    automation.make_due()


@shared_task
def recover_runs():
    services.recover_runs()
