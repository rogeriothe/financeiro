
from django.db import transaction
from django.shortcuts import get_object_or_404
from ninja import Router

from .models import Task, TaskList
from .schemas import (
    TaskCreateSchema,
    TaskListSchema,
    TaskListUpdateSchema,
    TaskReorderSchema,
    TaskSchema,
    TaskUpdateSchema,
)

router = Router()

@router.get("/lists", response=list[TaskListSchema])
def get_lists(request):
    return TaskList.objects.all().order_by("created_at")

@router.post("/lists", response=TaskListSchema)
def create_list(request, name: str):
    task_list = TaskList.objects.create(name=name)
    return task_list

@router.put("/lists/{int:list_id}", response=TaskListSchema)
def update_list(request, list_id: int, data: TaskListUpdateSchema):
    task_list = get_object_or_404(TaskList, id=list_id)
    task_list.name = data.name
    task_list.save()
    return task_list

@router.delete("/lists/{int:list_id}")
def delete_list(request, list_id: int):
    task_list = get_object_or_404(TaskList, id=list_id)
    task_list.delete()
    return {"success": True}

@router.get("/tasks", response=list[TaskSchema])
def get_tasks(request):
    return Task.objects.all()

@router.post("/tasks", response=TaskSchema)
def create_task(request, data: TaskCreateSchema):
    task_list = get_object_or_404(TaskList, id=data.task_list_id)
    # Put natural order at the bottom
    last_task = Task.objects.filter(task_list=task_list).order_by("-order").first()
    new_order = last_task.order + 1 if last_task else 0
    task = Task.objects.create(
        task_list=task_list,
        title=data.title,
        description=data.description,
        order=new_order
    )
    return task

@router.put("/tasks/{int:task_id}", response=TaskSchema)
def update_task(request, task_id: int, data: TaskUpdateSchema):
    task = get_object_or_404(Task, id=task_id)
    if data.title is not None:
        task.title = data.title
    if data.description is not None:
        task.description = data.description
    if data.is_completed is not None:
        task.is_completed = data.is_completed
    task.save()
    return task

@router.delete("/tasks/{int:task_id}")
def delete_task(request, task_id: int):
    task = get_object_or_404(Task, id=task_id)
    task.delete()
    return {"success": True}

def _renumber(tasks: list[Task]) -> None:
    for index, task in enumerate(tasks):
        task.order = index
    Task.objects.bulk_update(tasks, ["order"])


@router.post("/tasks/reorder")
@transaction.atomic
def reorder_task(request, data: TaskReorderSchema):
    """Move a tarefa para a posição informada e renumera as listas afetadas."""
    task = get_object_or_404(Task, id=data.task_id)
    new_list = get_object_or_404(TaskList, id=data.task_list_id)
    old_list_id = task.task_list_id

    if old_list_id != new_list.pk:
        task.task_list = new_list
        task.save(update_fields=["task_list"])
        _renumber(list(Task.objects.filter(task_list=old_list_id).order_by("order", "pk")))

    siblings = list(
        Task.objects.filter(task_list=new_list)
        .exclude(pk=task.pk)
        .order_by("order", "pk")
    )
    siblings.insert(max(0, min(data.new_order, len(siblings))), task)
    _renumber(siblings)
    return {"success": True}
