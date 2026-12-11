from django.urls import path
from . import task_views, market_views, admin_grant_views, partner_views, treasury_views, prize_views, entry_views, collective_views, discount_views

app_name = "community"
urlpatterns = [
    path("partner/<uuid:link_id>/", partner_views.desk, name="partner"),
    path("partner/<uuid:link_id>/preview/", partner_views.preview, name="partner_preview"),
    path("partner/<uuid:link_id>/confirm/", partner_views.confirm, name="partner_confirm"),
    path("entries/", entry_views.plans, name="entry_plans"),
    path("entries/<int:plan_id>/", entry_views.action, name="entry_action"),
    path("prizes/", prize_views.plans, name="prize_plans"),
    path("prizes/<int:plan_id>/", prize_views.action, name="prize_action"),
    path("treasury/", treasury_views.treasury, name="treasury"),
    path("treasury/contribute/", treasury_views.contribute, name="treasury_contribute"),
    path("wallet/", market_views.wallet, name="wallet"),
    path("market/", market_views.market, name="market"),
    path("market/offers/<uuid:offer_id>/buy/", market_views.buy, name="market_buy"),
    path("market/collective/", collective_views.purchase_list, name="collective_list"),
    path("market/collective/<uuid:purchase_id>/", collective_views.purchase_detail, name="collective_detail"),
    path("market/orders/", market_views.orders, name="market_orders"),
    path("market/orders/<uuid:order_id>/collect/", market_views.collection_qr, name="market_collection_qr"),
    path("market/collect/", market_views.collection_desk, name="market_collection_desk"),
    path("market/manage/collect/preview/", market_views.collection_preview, name="market_collection_preview"),
    path("market/manage/collect/confirm/", market_views.collection_confirm, name="market_collection_confirm"),
    path("market/manage/grants/", admin_grant_views.manage_grants, name="manage_grants"),
    path("market/manage/discounts/", discount_views.policies, name="discount_policies"),
    path("market/manage/", market_views.manage, name="market_manage"),
    path("market/manage/offers/new/", market_views.offer_editor, name="offer_create"),
    path("market/manage/offers/<uuid:offer_id>/", market_views.offer_editor, name="offer_edit"),
    path("market/manage/orders/<uuid:order_id>/", market_views.order_action, name="order_action"),
    path("market/treasury/burn/", market_views.burn, name="treasury_burn"),
    path("tasks/", task_views.tasks, name="tasks"),
    path("tasks/<uuid:task_id>/", task_views.task_detail, name="task"),
]
