from datetime import date

import pytest

from tests import report_helpers
from tests.helpers import client_for, make_product, make_user, make_workspace

pytestmark = pytest.mark.django_db


def test_a_page_of_links_takes_no_query_for_each_link(django_assert_max_num_queries):
    owner = make_user()
    product = make_product(make_workspace(owner))
    client = client_for(owner)
    for number in range(12):
        a_link = report_helpers.link(product, slug=f"slug{number:04}")
        report_helpers.clicks(a_link, date(2026, 12, 1), number)
        report_helpers.clicks(a_link, date(2026, 12, 2), number)

    with django_assert_max_num_queries(8):
        found = client.get(f"/api/v1/products/{product.pk}/links").json()["results"]

    assert sorted(row["clicks"]["value"] or 0 for row in found) == [2 * n for n in range(12)]
