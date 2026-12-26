from django.conf import settings
from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.accounts.views import admin_login
from apps.core import views
from apps.core.errors import api_not_found
from apps.tracking import redirect

handler404 = "apps.core.errors.handler404"
handler500 = "apps.core.errors.handler500"

API_APPS = (
    "accounts",
    "workspaces",
    "audit",
    "notifications",
    "products",
    "intelligence",
    "reports",
    "usage",
    "agent",
    "strategy",
    "tasks",
    "content",
    "integrations",
    "publishing",
    "tracking",
    "chat",
)

urlpatterns = [
    # Before the admin's own URLs: its sign-in page is rate limited like the API's.
    path("admin/login/", admin_login),
    path("admin/", admin.site.urls),
    path("healthz", views.healthz),
    path("readyz", views.readyz),
    # Public: the tracked links in published posts.
    path("lk/<str:slug>", redirect.follow),
]

if settings.DEBUG:
    urlpatterns += [
        path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
        path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
        *staticfiles_urlpatterns(),
    ]

urlpatterns += [path("api/v1/", include(f"apps.{name}.urls")) for name in API_APPS]

# Last: unknown API paths answer in the API error format, also when DEBUG is on.
urlpatterns += [re_path(r"^api/", api_not_found)]
