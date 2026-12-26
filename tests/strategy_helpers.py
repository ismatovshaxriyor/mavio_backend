"""A product that is ready for a strategy, and the answers a fake provider gives for it."""

from datetime import date, timedelta

from apps.intelligence.models import Audience
from apps.reports.models import Goal
from apps.strategy.models import StrategyVersion
from tests.agent_helpers import answer, get_run, url, world
from tests.product_helpers import make_fact

START = date(2027, 1, 4)


def day(offset):
    return (START + timedelta(days=offset)).isoformat()


def make_ready(product):
    make_fact(product, value="LaunchKit turns merged pull requests into release notes")
    make_fact(
        product,
        key="value_proposition",
        label="Value proposition",
        value="Release notes without manual writing",
    )
    Audience.objects.create(
        product=product,
        kind="primary",
        name="Early-stage SaaS founders",
        pain_points=["Changelogs fall behind"],
        origin="user",
        status="confirmed",
    )
    return Goal.objects.create(
        product=product,
        objective="other",
        objective_text="Increase qualified website visits",
        kpi="tracked_clicks",
        target=1000,
        cadence="total",
        timeframe="30_days",
        is_primary=True,
    )


def ready_world():
    """(owner, client, product) with everything a generation needs."""
    owner, client, product = world()
    make_ready(product)
    return owner, client, product


def opportunities(**changes):
    return {"angles": [{"title": "Founder education", "why": "Founders lack time."}], **changes}


def pillar(name, weight, **changes):
    return {
        "name": name,
        "weight": weight,
        "description": f"Posts about {name.lower()}.",
        "social_proof": False,
        **changes,
    }


def direction(pillars=None, **changes):
    return {
        "direction": {
            "title": "Founder-led product growth",
            "summary": "Show founders how releases become updates.",
            "rationale": "Founders want release notes without extra work.",
        },
        "pillars": {
            "items": pillars
            or [
                pillar("Founder education", 50),
                pillar("Product awareness", 30),
                pillar("Social proof", 20, social_proof=True),
            ]
        },
        "formats": ["Founder notes"],
        **changes,
    }


def theme(title="Release habits", start=0, end=6, **changes):
    return {
        "title": title,
        "description": "Practical habits for small teams.",
        "pillar": "Founder education",
        "starts_on": day(start),
        "ends_on": day(end),
        **changes,
    }


def recommendations(**changes):
    return {
        "themes": {"items": [theme()]},
        "extra_objectives": [],
        "assumptions": ["Founders read Telegram."],
        "tracking_limits": [],
        "risks": ["The team may post less often than planned."],
        **changes,
    }


def queue_strategy(provider, plan=None, actions=None):
    provider.queue(
        answer(opportunities()),
        answer(plan or direction()),
        answer(actions or recommendations()),
    )


def generate(client, product, deliver, **config):
    """Start a generation, let the worker run, and return the run as it is afterwards."""
    with deliver():
        response = client.post(
            url(product, "/strategies/generate"), {"starts_on": day(0), **config}
        )
    assert response.status_code == 202, response.content
    return get_run(client, response.json()["id"])


def get_version(client, product, version_id):
    response = client.get(url(product, f"/strategies/versions/{version_id}"))
    assert response.status_code == 200, response.content
    return response.json()


def drafted(client, product, provider, deliver, **queue):
    """A complete generated draft, as the API shows it."""
    queue_strategy(provider, **queue)
    run = generate(client, product, deliver)
    assert run["status"] == "completed", run
    return get_version(client, product, StrategyVersion.objects.get(run_id=run["id"]).pk)


def put_section(client, product, version, section, content, revision=None):
    return client.put(
        url(product, f"/strategies/versions/{version['id']}/sections/{section}"),
        {"revision": revision or version["revision"], "content": content},
    )


def approve(client, product, version, **changes):
    return client.post(
        url(product, f"/strategies/versions/{version['id']}/approve"),
        {"number": version["number"], "content_hash": version["content_hash"], **changes},
    )
