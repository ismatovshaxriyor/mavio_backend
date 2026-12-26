"""Content and interface languages: Uzbek (Latin), Russian and English."""

from importlib import import_module

import pytest
from django.apps import apps

from apps.accounts.models import User
from apps.agent.models import AgentState
from apps.core.choices import Language, content_language, language_name
from apps.strategy import phrases
from apps.strategy.models import StrategyVersion
from apps.workspaces.models import Workspace
from tests.agent_helpers import answer, url
from tests.helpers import add_member, assert_error, client_for, make_workspace
from tests.strategy_helpers import (
    approve,
    direction,
    drafted,
    put_section,
    ready_world,
    theme,
)

pytestmark = pytest.mark.django_db


def test_the_three_languages():
    assert Language.values == ["uz", "ru", "en-US"]
    assert "never in Cyrillic" in language_name("uz") and "oʻ and gʻ" in language_name("uz")
    assert language_name("ru") == "Russian"


def test_every_language_has_every_sentence():
    keys = [set(texts) for texts in phrases._TEXTS.values()]
    assert set(phrases._TEXTS) == set(Language.values)
    assert keys[0] == keys[1] == keys[2]


@pytest.mark.parametrize("language", ["uz", "ru"])
def test_what_our_code_writes_is_in_the_language_of_the_content(provider, deliver, language):
    _, client, product = ready_world()
    Workspace.objects.filter(pk=product.workspace_id).update(default_language=language)
    version = drafted(client, product, provider, deliver)
    risks = version["sections"]["risks"]
    assert risks["tracking_limits"][0] == phrases.text(language, "no_baseline")
    assert phrases.text(language, "social_proof") in risks["assumptions"]
    target = phrases.text(
        language, "target_note", target=1000, name="Increase qualified website visits"
    )
    assert target in risks["assumptions"]
    # The person's own words stay; what our code names is translated.
    primary = version["sections"]["objectives"]["items"][0]
    assert primary["name"] == "Increase qualified website visits"
    assert primary["kpi"] == phrases.kpi(language, "tracked_clicks")


def test_a_goal_without_own_words_is_named_in_the_language(provider):
    _, client, product = ready_world()
    Workspace.objects.filter(pk=product.workspace_id).update(default_language="ru")
    product.goals.update(objective="grow_signups", objective_text="")
    hand = client.post(url(product, "/strategies/versions"), {}).json()
    primary = hand["sections"]["objectives"]["items"][0]
    assert primary["name"] == "Увеличить число регистраций"


def test_the_interface_language_is_personal(provider):
    owner, client, product = ready_world()
    other = add_member(product.workspace, "other@example.com", "admin").user
    response = client.patch("/api/v1/me", {"lang_id": "uz"})
    assert response.status_code == 200 and response.json()["lang_id"] == "uz"
    other.refresh_from_db()
    assert other.lang_id == "en-US"
    assert Workspace.objects.get(pk=product.workspace_id).default_language == "en-US"
    preferences = client.get(url(product, "/agent/preferences")).json()
    assert preferences["effective_content_language"] == "en-US"
    assert client_for(other).get("/api/v1/me").json()["lang_id"] == "en-US"


def test_the_old_field_name_is_ignored_like_any_unknown_field():
    owner, client, _ = ready_world()
    response = client.patch("/api/v1/me", {"ui_language": "ru", "no_such_field": 1})
    assert response.status_code == 200
    assert "ui_language" not in response.json() and response.json()["lang_id"] == "en-US"


@pytest.mark.parametrize("value", ["es", "fr"])
def test_a_removed_or_unknown_language_is_refused(value):
    owner, client, product = ready_world()
    assert_error(client.patch("/api/v1/me", {"lang_id": value}), 400, "validation_error")
    response = client.post(url(product, "/strategies/generate"), {"language": value})
    assert_error(response, 400, "validation_error")
    response = client.post("/api/v1/workspaces", {"name": "W", "default_language": value})
    assert_error(response, 400, "validation_error")


def test_spanish_settings_are_moved_to_english():
    owner, _, product = ready_world()
    other = make_workspace(owner, "Russian")
    Workspace.objects.filter(pk=product.workspace_id).update(default_language="es")
    Workspace.objects.filter(pk=other.pk).update(default_language="ru")
    User.objects.filter(pk=owner.pk).update(lang_id="es")
    AgentState.objects.create(product=product, content_language="es")
    for name in ("accounts.0003_lang_id", "workspaces.0002_languages", "agent.0003_languages"):
        app, migration = name.split(".")
        import_module(f"apps.{app}.migrations.{migration}").drop_spanish(apps, None)
    owner.refresh_from_db()
    assert owner.lang_id == "en-US"
    assert Workspace.objects.get(pk=product.workspace_id).default_language == "en-US"
    assert Workspace.objects.get(pk=other.pk).default_language == "ru"
    assert AgentState.objects.get(product=product).content_language == "en-US"


@pytest.mark.django_db(transaction=True)
def test_the_rename_keeps_what_users_chose():
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    try:
        before = executor.migrate(
            [("accounts", "0002_user_password_changed_at_user_theme_user_timezone_and_more")]
        )
        old = before.apps.get_model("accounts", "User")
        for email, value in (("a@example.com", "es"), ("b@example.com", "en-US")):
            old.objects.create(email=email, full_name="A", password="x", ui_language=value)
        executor = MigrationExecutor(connection)
        after = executor.migrate([("accounts", "0003_lang_id")])
        new = after.apps.get_model("accounts", "User")
        assert set(new.objects.values_list("lang_id", flat=True)) == {"en-US"}
    finally:
        MigrationExecutor(connection).migrate(latest)


def test_old_spanish_strategy_settings_do_not_break_anything(provider, deliver):
    """Approved versions are immutable, `config` included."""
    _, client, product = ready_world()
    version = drafted(client, product, provider, deliver)
    StrategyVersion.objects.update(config={**version["config"], "language": "es"})
    assert approve(client, product, version).status_code == 200
    path = url(product, f"/strategies/versions/{version['id']}")
    assert client.get(path).json()["config"]["language"] == "es"
    copy = client.post(f"{path}/draft").json()
    Workspace.objects.filter(pk=product.workspace_id).update(default_language="ru")
    provider.queue(answer(direction()["direction"]))
    with deliver():
        response = client.post(
            url(product, f"/strategies/versions/{copy['id']}/revise-section"),
            {"section": "direction", "instructions": "Shorter"},
        )
    assert response.status_code == 202, response.content
    run = client.get(f"/api/v1/runs/{response.json()['run_id']}").json()
    assert run["status"] == "completed", run
    assert "Write every text in Russian" in provider.bodies()[-1]["instructions"]
    assert content_language(Workspace(default_language="es"), "es") == "en-US"


@pytest.mark.parametrize(("language", "title"), [("uz", "1-hafta"), ("ru", "Неделя 1")])
def test_a_weekly_plan_is_named_in_the_language_of_the_content(provider, language, title):
    _, client, product = ready_world()
    Workspace.objects.filter(pk=product.workspace_id).update(default_language=language)
    draft = client.post(url(product, "/strategies/versions"), {"starts_on": "2027-01-04"}).json()
    for section, value in {
        "direction": direction()["direction"],
        "audience_channel": {
            "audience": "Founders",
            "pain_points": [],
            "desired_outcomes": [],
            "channel": "telegram",
            "posts_per_week": 3,
            "formats": [],
        },
        "pillars": direction()["pillars"],
        "themes": {"items": [theme()]},
        "risks": {"assumptions": [], "tracking_limits": [], "risks": []},
    }.items():
        response = put_section(client, product, draft, section, value)
        assert response.status_code == 200, response.content
        draft = response.json()
    assert approve(client, product, draft).status_code == 200
    plan = client.post(url(product, "/weekly-plans"), {}).json()
    assert plan["title"] == title
    assert plan["objective"] == draft["sections"]["objectives"]["items"][0]["name"]
