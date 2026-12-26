"""`/lk/<slug>`, public. The destination comes from the database and from nowhere else.

No session, no cookie, no sign-in. A reader is redirected whatever happens to the counting.
"""

import logging
import re
import uuid

from django.http import HttpResponse, HttpResponseRedirect
from django.utils import timezone
from django.views.decorators.http import require_safe

from apps.core import ratelimit
from apps.core.client_ip import client_ip
from apps.tracking import clicks
from apps.tracking.models import TrackedLink
from apps.tracking.tasks import record_click

logger = logging.getLogger(__name__)
_SLUG = re.compile(r"[A-Za-z0-9_-]{1,16}")
# Requests of one visitor that are recorded in a minute; more are redirected and not counted.
RECORDED_PER_MINUTE = 60


def _headers(response):
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    response["Cache-Control"] = "no-store"
    return response


def _gone(status):
    return _headers(
        HttpResponse("This link is not available.", "text/plain; charset=utf-8", status)
    )


def _count(request, link) -> None:
    try:
        now = timezone.now()
        agent = request.headers.get("User-Agent", "")[:400]
        who = clicks.visitor(client_ip(request), agent, now)
        ratelimit.hit("click", who, RECORDED_PER_MINUTE, 60)
        purpose = request.headers.get("Sec-Purpose") or request.headers.get("X-Purpose", "")
        kind = clicks.classify(request.method, agent, purpose)
        record_click.apply_async(
            (str(uuid.uuid4()), str(link.pk), str(kind), who, now.isoformat()), retry=False
        )
    except Exception as error:  # counting must never cost a reader the page
        logger.warning("A click was not recorded: %s", type(error).__name__)


@require_safe
def follow(request, slug):
    link = TrackedLink.objects.filter(slug=slug).first() if _SLUG.fullmatch(slug) else None
    if link is None:
        return _gone(404)
    if not link.enabled:
        return _gone(410)
    _count(request, link)
    return _headers(HttpResponseRedirect(link.destination))
