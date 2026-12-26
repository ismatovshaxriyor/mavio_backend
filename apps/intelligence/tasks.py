from celery import shared_task

from apps.intelligence import services, sync
from apps.intelligence.models import KnowledgeSource, SourceStatus


# Parsing an untrusted document must end: the hard limit kills the process if need be.
@shared_task(soft_time_limit=150, time_limit=180)
def sync_source(source_id, sync_id):
    source = (
        KnowledgeSource.objects.filter(
            pk=source_id, sync_id=sync_id, status=SourceStatus.PROCESSING
        )
        .values("type", "url", "file")
        .first()
    )
    if source is None:
        return
    result = sync.read_safely(source_id, source["type"], source["url"], source["file"])
    services.apply_sync(source_id, sync_id, result)


@shared_task
def fail_stale_syncs():
    services.fail_stale_syncs()
