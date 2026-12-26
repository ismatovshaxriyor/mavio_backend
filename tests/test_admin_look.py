import re

import pytest

from tests.helpers import make_user

pytestmark = pytest.mark.django_db

PAGES = (
    "/admin/",
    "/admin/ai/providercredential/",
    "/admin/ai/providercredential/add/",
    "/admin/ai/aimodel/",
    "/admin/ai/modelroute/",
    "/admin/accounts/user/",
    "/admin/usage/spendingreport/",
    "/admin/usage/providerstatement/",
    "/admin/usage/providerstatement/add/",
)


@pytest.mark.parametrize("page", PAGES)
def test_the_admin_opens_and_loads_nothing_from_other_sites(client, page):
    admin = make_user()
    admin.is_staff = admin.is_superuser = True
    admin.save()
    client.force_login(admin)

    response = client.get(page)
    body = response.content.decode()

    assert response.status_code == 200
    assert "jazzmin" in body
    assert not re.findall(r'<(?:script|link|img)[^>]+(?:src|href)="(?:https?:)?//', body)
