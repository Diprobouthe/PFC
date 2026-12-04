from django.urls import path
from . import task_views, market_views, admin_grant_views

app_name = "community"
urlpatterns = [
    path("wallet/", market_views.wallet, name="wallet"),
    path("market/", market_views.market, name="market"),
    path("market/offers/<uuid:offer_id>/buy/", market_views.buy, name="market_buy"),
    path("market/orders/", market_views.orders, name="market_orders"),
    path("market/manage/grants/", admin_grant_views.manage_grants, name="manage_grants"),
    path("market/manage/", market_views.manage, name="market_manage"),
    path("market/manage/offers/new/", market_views.offer_editor, name="offer_create"),
    path("market/manage/offers/<uuid:offer_id>/", market_views.offer_editor, name="offer_edit"),
    path("market/manage/orders/<uuid:order_id>/", market_views.order_action, name="order_action"),
    path("market/treasury/burn/", market_views.burn, name="treasury_burn"),
    path("tasks/", task_views.tasks, name="tasks"),
    path("tasks/<uuid:task_id>/", task_views.task_detail, name="task"),
]
