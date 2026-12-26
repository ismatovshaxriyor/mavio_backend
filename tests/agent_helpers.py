"""A small product website, a fake provider and the answers it gives to the analysis."""

import json

from apps.products.models import Product
from tests import ai_fake
from tests.helpers import client_for, make_product, make_user, make_workspace

WIRE = ai_fake.WIRES["openai"]

SUMMARY = "Acme turns merged pull requests into release notes"
PRICE = "The Pro plan costs $29 per month"
FEATURE = "GitHub integration for every repository"
RIVAL = "Unlike Beamer, it reads your pull requests"
AUDIENCE = "Built for small SaaS founders"

PAGES = {
    "/": f"<title>Acme</title><p>{SUMMARY}. {AUDIENCE}.</p>"
    '<a href="/pricing">Pricing</a><a href="/features">Features</a>',
    "/pricing": f"<p>{PRICE}.</p>",
    "/features": f"<p>{FEATURE}. {RIVAL}.</p>",
}


def fill_site(site, **changes):
    for path, body in {**PAGES, **changes}.items():
        site.page(path, body)


def item(value, quote, source=1):
    return {"value": value, "source": source, "quote": quote}


def information(**changes):
    return {
        "summary": item("Turns merged pull requests into release notes", SUMMARY),
        "category": None,
        "pricing": [item("Pro: $29 per month", PRICE)],
        "competitors": [item("Beamer", RIVAL)],
        "disagreements": [],
        **changes,
    }


def features(**changes):
    return {
        "features": [item("GitHub integration", FEATURE)],
        "differentiators": [],
        "value_proposition": None,
        "limitations": [],
        **changes,
    }


def audiences(*names, quote=AUDIENCE):
    return {
        "segments": [
            {
                "name": name,
                "pain_points": ["Writing release notes takes time"],
                "desired_outcomes": [],
                "buying_triggers": [],
                "source": 1,
                "quote": quote,
            }
            for name in names or ["Small SaaS founders"]
        ]
    }


def answer(value):
    return WIRE.text(json.dumps(value))


def queue_answers(provider, info=None, feats=None, people=None):
    provider.queue(
        answer(info or information()),
        answer(feats or features()),
        answer(people or audiences()),
    )


def world(website="", role_email="owner@example.com"):
    """(owner, client, product)."""
    owner = make_user(role_email)
    product = make_product(make_workspace(owner))
    if website:
        Product.objects.filter(pk=product.pk).update(website_url=website)
        product.refresh_from_db()
    return owner, client_for(owner), product


def url(product, path=""):
    return f"/api/v1/products/{product.pk}{path}"


def analyze(client, product, deliver, **body):
    """Start an analysis, let the worker run, and return the run as it is afterwards."""
    with deliver():
        response = client.post(url(product, "/analysis"), body)
    assert response.status_code == 202, response.content
    return get_run(client, response.json()["id"])


def get_run(client, run_id):
    response = client.get(f"/api/v1/runs/{run_id}")
    assert response.status_code == 200, response.content
    return response.json()


def retry(client, run_id, deliver):
    with deliver():
        response = client.post(f"/api/v1/runs/{run_id}/retry")
    assert response.status_code == 202, response.content
    return get_run(client, run_id)


def statuses(run):
    return [stage["status"] for stage in run["stages"]]
