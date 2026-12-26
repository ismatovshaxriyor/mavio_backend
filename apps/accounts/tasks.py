from smtplib import SMTPException

from celery import shared_task
from django.core.mail import send_mail
from django.views.decorators.debug import sensitive_variables

from apps.core import crypto


@shared_task(autoretry_for=(OSError, SMTPException), retry_backoff=True, max_retries=5)
@sensitive_variables()
def send_email(kind, recipient, sealed_token=None, context=None):
    from apps.accounts.emails import render

    token = crypto.decrypt(sealed_token) if sealed_token else None
    subject, plain, html = render(kind, token, context)
    send_mail(subject, plain, None, [recipient], html_message=html)
