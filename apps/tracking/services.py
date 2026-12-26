"""Settings of tracking, links made by hand, and the test of a link."""

from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.audit.models import Action
from apps.audit.services import record
from apps.core import ratelimit, safe_http
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.tracking import links
from apps.tracking.models import TrackedLink, Tracking

TESTS_PER_HOUR = 10


def _audit(product, target, action, summary, *, user, ip) -> None:
    record(
        product.workspace,
        action,
        actor=user,
        ip=ip,
        target=target,
        target_label=product.name,
        summary=f"{summary} ({product.name})",
        product=product,
    )


def _checked(url: str, field: str) -> str:
    """The rules for an address that need no network."""
    try:
        return safe_http.parse_url(url.strip()).url
    except safe_http.FetchError:
        raise ValidationError({field: ["Enter a public http or https address."]}) from None


def save(user, product_id, *, ip, **fields) -> Tracking:
    fields["destination_url"] = _checked(fields["destination_url"], "destination_url")
    with product_write(user, product_id, "integrations.manage") as product:
        tracking, _ = Tracking.objects.update_or_create(product=product, defaults=fields)
        _audit(product, tracking, Action.TRACKING_SAVED, "Saved link tracking", user=user, ip=ip)
    return tracking


def _set_up(product) -> Tracking:
    tracking = Tracking.objects.filter(product=product, enabled=True).first()
    if tracking is None:
        raise APIError("tracking_off", "Turn link tracking on first.", status.HTTP_409_CONFLICT)
    return tracking


def _on_site(tracking, url: str) -> str:
    url = _checked(url, "url")
    if not links.on_site(tracking, url):
        raise ValidationError({"url": ["Use an address of the destination site."]})
    return url


def create_link(user, product_id, *, url) -> TrackedLink:
    with product_write(user, product_id, "content.edit") as product:
        tracking = _set_up(product)
        if not links.configured():
            raise APIError(
                "tracking_not_configured",
                "Short links are not set up on this server.",
                status.HTTP_409_CONFLICT,
            )
        return links.make(product, tracking, _on_site(tracking, url), name=user.full_name)


def set_enabled(user, product_id, link_id, *, ip, enabled) -> TrackedLink:
    with product_write(user, product_id, "integrations.manage") as product:
        link = TrackedLink.objects.filter(pk=link_id, product=product).first()
        if link is None:
            raise Http404
        if link.enabled != enabled:
            link.enabled = enabled
            link.save(update_fields=["enabled", "updated_at"])
            action = Action.LINK_ENABLED if enabled else Action.LINK_DISABLED
            verb = "Enabled a tracked link" if enabled else "Disabled a tracked link"
            _audit(product, link, action, verb, user=user, ip=ip)
    return link


def test(user, product_id, *, url) -> dict:
    """Fetch the destination with its parameters, and make a link a person can try."""
    with product_write(user, product_id, "integrations.manage") as product:
        tracking = _set_up(product)
        url = _on_site(tracking, url)
    ratelimit.hit("link-test", str(product.pk), TESTS_PER_HOUR, 60 * 60)
    destination = links.with_utm(tracking, url)
    result = {"destination": destination, "reachable": False, "failure_code": None}
    result |= {"http_status": None, "utm_preserved": None, "link": None}
    try:
        answer = safe_http.Fetcher().fetch(destination)
    except safe_http.FetchError as error:
        result |= {"failure_code": error.code, "http_status": error.http_status}
    else:
        final = safe_http.parse_url(answer.url).path.partition("?")[2]
        wanted = destination.partition("?")[2]
        kept = [part for part in wanted.split("&") if part.startswith("utm_")]
        result |= {
            "reachable": True,
            "http_status": answer.status,
            "utm_preserved": all(part in final.split("&") for part in kept),
        }
    if links.configured():
        with product_write(user, product_id, "integrations.manage") as product:
            result["link"] = links.make(product, tracking, url, name=user.full_name, is_test=True)
    return result
