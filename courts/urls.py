from django.urls import path
from . import views

urlpatterns = [
    path('', views.court_list, name='court_list'),
    path('<int:court_id>/', views.court_detail, name='court_detail'),
    path('assign/<int:match_id>/', views.assign_court, name='assign_court'),
    
    path('nearby/', views.nearby_courts, name='nearby_courts'),
    path('nearby/search/', views.nearby_courts_search, name='nearby_courts_search'),
    # CourtComplex URLs
    path('complexes/', views.court_complex_list, name='court_complex_list'),
    path('complexes/<int:complex_id>/', views.court_complex_detail, name='court_complex_detail'),
    path('complexes/<int:complex_id>/rate/', views.submit_rating, name='submit_rating'),
]
