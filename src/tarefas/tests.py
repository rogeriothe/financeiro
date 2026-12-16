from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from tarefas.models import Task, TaskList


class TaskApiTests(TestCase):
    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user("u")
        self.client.force_login(self.user)
        self.a = TaskList.objects.create(name="A")
        self.b = TaskList.objects.create(name="B")
        self.tasks = [
            Task.objects.create(task_list=self.a, title=str(i), order=i)
            for i in range(3)
        ]

    def _titles(self, task_list: TaskList) -> list[tuple[str, int]]:
        tasks = Task.objects.filter(task_list=task_list).order_by("order")
        return list(tasks.values_list("title", "order"))

    def _reorder(self, task: Task, task_list: TaskList, order: int):
        return self.client.post(
            "/api/tarefas/tasks/reorder",
            {"task_id": task.pk, "task_list_id": task_list.pk, "new_order": order},
            content_type="application/json",
        )

    def test_api_requires_login_and_csrf(self) -> None:
        self.assertEqual(Client().get("/api/tarefas/tasks").status_code, 401)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post("/api/tarefas/lists?name=x").status_code, 403)

    def test_reorder_within_list(self) -> None:
        self._reorder(self.tasks[2], self.a, 0)
        self.assertEqual(self._titles(self.a), [("2", 0), ("0", 1), ("1", 2)])

    def test_move_to_another_list_renumbers_both(self) -> None:
        self._reorder(self.tasks[0], self.b, 99)
        self.assertEqual(self._titles(self.a), [("1", 0), ("2", 1)])
        self.assertEqual(self._titles(self.b), [("0", 0)])
