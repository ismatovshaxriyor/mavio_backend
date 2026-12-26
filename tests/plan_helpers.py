"""A product with an approved strategy, and what the model answers for a week of it."""

from apps.strategy.models import WeeklyPlan
from tests.agent_helpers import answer, get_run, url
from tests.strategy_helpers import START, approve, day, drafted, ready_world

WEEK = START.isoformat()  # 2027-01-04, a Monday


def strategy_world(provider, deliver):
    """(owner, client, product, the approved strategy version)."""
    owner, client, product = ready_world()
    version = drafted(client, product, provider, deliver)
    assert approve(client, product, version).status_code == 200
    provider.requests.clear()
    return owner, client, product, version


def planned(key, title, type="research", offset=0, *, time=None, depends_on=()):
    return {
        "key": key,
        "title": title,
        "description": "What has to be done.",
        "type": type,
        "priority": "medium",
        "day": offset,
        "time": time,
        "expected_output": "A short note.",
        "pillar": "",
        "depends_on": list(depends_on),
    }


def week_plan(**changes):
    return {
        "summary": "Research first, then one post.",
        "rationale": "The strategy starts with learning what the audience asks.",
        "tasks": [
            planned("t1", "Collect questions of the audience"),
            planned("t2", "Write the announcement post", "content_creation", 1, depends_on=["t1"]),
            planned(
                "t3",
                "Publish the announcement post",
                "publishing",
                2,
                time="10:00",
                depends_on=["t2"],
            ),
        ],
    } | changes


def generate_week(client, product, deliver, **config):
    with deliver():
        response = client.post(url(product, "/weekly-plans/generate"), config)
    assert response.status_code == 202, response.content
    return get_run(client, response.json()["id"])


def get_plan(client, product, plan_id):
    response = client.get(url(product, f"/weekly-plans/{plan_id}"))
    assert response.status_code == 200, response.content
    return response.json()


def proposed_plan(client, product, provider, deliver, **config):
    provider.queue(answer(week_plan()))
    run = generate_week(client, product, deliver, **config)
    assert run["status"] == "completed", run
    return get_plan(client, product, WeeklyPlan.objects.order_by("-number").first().pk)


def approve_plan(client, product, plan):
    return client.post(
        url(product, f"/weekly-plans/{plan['id']}/approve"),
        {"number": plan["number"], "content_hash": plan["content_hash"]},
    )


def content(*tasks, title="Week 1"):
    """A plan as a person writes it. A task is (key, type, date, extra fields)."""
    return {
        "title": title,
        "tasks": [
            {"key": key, "title": f"Task {key}", "type": kind, "date": date, **extra}
            for key, kind, date, extra in tasks
        ],
    }


def manual_plan(client, product, *tasks, week_start=WEEK):
    tasks = tasks or [("a", "manual_action", day(0), {})]
    response = client.post(
        url(product, "/weekly-plans"),
        {"week_start": week_start, "content": content(*tasks)},
    )
    assert response.status_code == 201, response.content
    return response.json()


def new_task(client, product, **fields):
    body = {"title": "A task", "type": "manual_action", "assignee_type": "user"} | fields
    response = client.post(url(product, "/tasks"), body)
    assert response.status_code == 201, response.content
    return response.json()


def act(client, product, task, action, **body):
    return client.post(
        url(product, f"/tasks/{task['id']}/{action}"), {"version": task["version"], **body}
    )


def get_task(client, product, task_id):
    response = client.get(url(product, f"/tasks/{task_id}"))
    assert response.status_code == 200, response.content
    return response.json()
