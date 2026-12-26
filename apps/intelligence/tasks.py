import logging

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded

from apps.intelligence import services, sync
from apps.intelligence.models import KnowledgeSource, SourceStatus

logger = logging.getLogger(__name__)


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
    try:
        result = sync.read(source["type"], source["url"], source["file"])
    except SoftTimeLimitExceeded:
        result = sync.Result(SourceStatus.FAILED, error_code="sync_timeout")
    except Exception as error:
        # The message can quote the content, so only the type is logged.
        logger.error("Sync of source %s failed: %s", source_id, type(error).__name__)
        result = sync.Result(SourceStatus.FAILED, error_code="sync_failed")
    services.apply_sync(source_id, sync_id, result)


@shared_task
def fail_stale_syncs():
    services.fail_stale_syncs()
