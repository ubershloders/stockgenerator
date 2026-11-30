import csv
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.text import get_valid_filename
from django.views.decorators.http import require_GET, require_POST

from main import ADOBE_FIELDNAMES, SHUTTERSTOCK_FIELDNAMES, check_ollama_health

from .models import Batch, Item
from .worker import ensure_worker, enqueue

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".bmp")
DONE_STATES = ("done", "error", "cancelled")


@require_GET
def index(request):
    ensure_worker()
    return render(request, "stockweb/index.html")


def healthz(request):
    return JsonResponse({"ok": True})


@require_GET
def api_health(request):
    return JsonResponse({"online": check_ollama_health()})


@require_POST
def api_create_batch(request):
    ensure_worker()
    files = [f for f in request.FILES.getlist("files") if f.name.lower().endswith(IMAGE_EXTS)]
    if not files:
        return JsonResponse({"error": "No valid image files found."}, status=400)

    batch = Batch.objects.create()
    folder = settings.MEDIA_DIR / str(batch.id)
    folder.mkdir(parents=True, exist_ok=True)

    seen = set()
    for pos, f in enumerate(files):
        name = get_valid_filename(Path(f.name).name) or f"image_{pos}"
        if name in seen:
            name = f"{pos}_{name}"
        seen.add(name)
        with open(folder / name, "wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        Item.objects.create(batch=batch, position=pos, filename=name)

    enqueue(batch.id)
    return JsonResponse({"id": str(batch.id)})


@require_GET
def api_batch(request, batch_id):
    batch = get_object_or_404(Batch, id=batch_id)
    try:
        since = int(request.GET.get("since", 0))
    except ValueError:
        since = 0
    items = [
        {"id": i.id, "filename": i.filename, "status": i.status}
        for i in batch.items.all()
    ]
    logs = [
        {"id": line.id, "t": int(line.created.timestamp() * 1000), "m": line.message}
        for line in batch.logs.filter(id__gt=since).order_by("id")
    ]
    return JsonResponse({
        "id": str(batch.id),
        "status": batch.status,
        "cancel_requested": batch.cancel_requested,
        "total": len(items),
        "finished": sum(1 for i in items if i["status"] in DONE_STATES),
        "items": items,
        "logs": logs,
    })


@require_POST
def api_cancel(request, batch_id):
    batch = get_object_or_404(Batch, id=batch_id)
    if batch.status in ("queued", "running"):
        batch.cancel_requested = True
        batch.save(update_fields=["cancel_requested"])
        batch.logs.create(message="⏹ Cancelling after current image...")
    return JsonResponse({"ok": True})


@require_GET
def item_image(request, batch_id, item_id):
    item = get_object_or_404(Item, id=item_id, batch_id=batch_id)
    if not item.path.exists():
        raise Http404
    return FileResponse(open(item.path, "rb"))


@require_GET
def csv_download(request, batch_id, kind):
    batch = get_object_or_404(Batch, id=batch_id)
    done = batch.items.filter(status="done")
    if kind == "adobe":
        fields, filename = ADOBE_FIELDNAMES, "adobe_stock_upload.csv"
        rows = [
            {"Filename": i.filename, "Title": i.title, "Keywords": i.keywords,
             "Category": "3", "Releases": settings.RELEASES_NAME}
            for i in done
        ]
    elif kind == "shutterstock":
        fields, filename = SHUTTERSTOCK_FIELDNAMES, "shutterstock_upload.csv"
        rows = [
            {"Filename": i.filename, "Description": i.title, "Keywords": i.keywords,
             "Categories": i.categories, "Editorial": "yes" if i.editorial else "no",
             "Mature content": "no", "illustration": "no"}
            for i in done
        ]
    else:
        raise Http404
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.DictWriter(response, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return response
