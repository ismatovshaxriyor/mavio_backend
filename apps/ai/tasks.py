from celery import shared_task

from apps.ai import check
from apps.ai.models import ProviderCredential


@shared_task
def check_credential(credential_id: str):
    """Only the id travels through the broker."""
    credential = ProviderCredential.objects.filter(pk=credential_id).first()
    if credential is not None:
        check.run(credential)
