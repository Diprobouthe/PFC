from django.urls import path
from . import task_views

app_name = "community"
urlpatterns = [
    path("tasks/", task_views.tasks, name="tasks"),
    path("tasks/<uuid:task_id>/", task_views.task_detail, name="task"),
]
