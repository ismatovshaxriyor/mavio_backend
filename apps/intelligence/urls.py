from django.urls import path

from apps.intelligence import views

P = "products/<uuid:product_id>"

urlpatterns = [
    path(f"{P}/intelligence", views.OverviewView.as_view()),
    path(f"{P}/sources", views.SourceListView.as_view()),
    path(f"{P}/sources/<uuid:source_id>", views.SourceDetailView.as_view()),
    path(f"{P}/sources/<uuid:source_id>/resync", views.SourceResyncView.as_view()),
    path(f"{P}/sources/<uuid:source_id>/file", views.SourceFileView.as_view()),
    path(f"{P}/facts", views.FactListView.as_view()),
    path(f"{P}/facts/<uuid:fact_id>", views.FactDetailView.as_view()),
    path(f"{P}/facts/<uuid:fact_id>/confirm", views.FactConfirmView.as_view()),
    path(f"{P}/conflicts", views.ConflictListView.as_view()),
    path(f"{P}/conflicts/<uuid:conflict_id>/resolve", views.ConflictResolveView.as_view()),
    path(f"{P}/audiences", views.AudienceListView.as_view()),
    path(f"{P}/audiences/<uuid:audience_id>", views.AudienceDetailView.as_view()),
    path(f"{P}/competitors", views.CompetitorListView.as_view()),
    path(f"{P}/competitors/<uuid:competitor_id>", views.CompetitorDetailView.as_view()),
    path(f"{P}/brand", views.BrandView.as_view()),
]
