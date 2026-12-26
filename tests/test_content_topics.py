"""Subjects a person has to have read: one warning per topic, never a block."""

import pytest

from apps.content import checks, services
from apps.content.topics import sensitive
from tests.agent_helpers import url, world
from tests.product_helpers import make_fact


@pytest.mark.parametrize(
    ("topic", "loaded", "everyday"),
    [
        ("health", "Дори ичиш вақтини эслатади.", "Dorixona yonida kutamiz."),
        ("health", "Bu choy bosimni tushiradi.", "Ishni davom ettiramiz."),
        ("health", "Снимает боль в спине.", "Здорово, что вы с нами, дальше больше!"),
        ("health", "Good for your immunity.", "Fresh paint in every colour."),
        ("money", "Oyiga yaxshi daromad qiling.", "Yetkazib berish pulli."),
        ("money", "Кредит без переплат.", "Доставка платная."),
        ("money", "Oyiga sof foyda koʻrasiz.", "Foydali maslahat: choyni salqin joyda saqlang."),
        ("money", "Займ без отказа.", "Заказ займёт пять минут."),
        ("promise", "Мы лучшие в городе.", "Чай всегда горячий, а утром его лучше пить крепким."),
        ("promise", "Natija kafolatlanadi.", "Choyimiz har doim issiq ichiladi."),
        ("promise", "We are the best in town.", "Come and taste it."),
        ("comparison", "Бизники бошқаларникидан яхши.", "Boshqa rangi ham bor."),
        ("comparison", "Unlike other shops, we deliver.", "Bring another cup."),
        ("legal", "Бизда лицензия бор.", "Bizda choy bor."),
    ],
)
def test_a_topic_is_noticed_and_everyday_words_are_not(topic, loaded, everyday):
    assert topic in sensitive(loaded)
    assert sensitive(everyday) == {}


def test_a_competitor_of_the_product_is_a_comparison():
    assert "comparison" in sensitive("Beamer is fine too.", competitors=["Beamer"])


def test_what_a_confirmed_fact_states_is_no_warning():
    fact = ["Choyimiz 100% tabiiy"]
    assert sensitive("Choyimiz 100% tabiiy.", confirmed=fact) == {}
    assert sensitive("Bilasizmi, choyimiz 100% tabiiy!", confirmed=fact) == {}
    assert "promise" in sensitive("100% mamnun qolasiz.", confirmed=fact)
    # Money is read whatever is known.
    assert "money" in sensitive("Daromad oling.", confirmed=["Daromad oling"])


@pytest.mark.django_db
def test_each_topic_is_one_warning_with_its_own_key():
    owner, client, product = world()
    make_fact(product)
    body = "Kafolat beramiz, daromad qilasiz. Yana kafolat. Yozing."
    content = services.create(owner, product.pk, title="x", body=body)
    path = url(product, f"/content/{content.pk}/versions/1/checks")
    items = [i for i in client.get(path).json()["items"] if i["code"] == "sensitive_topic"]
    assert sorted(i["topic"] for i in items) == ["money", "promise"]
    assert {i["level"] for i in items} == {checks.WARNING}
    for item in items:
        assert client.post(f"{path}/acknowledge", {"key": item["key"]}).status_code == 200
    after = client.get(path).json()["items"]
    assert all(i["acknowledged_by"] for i in after if i["code"] == "sensitive_topic")
