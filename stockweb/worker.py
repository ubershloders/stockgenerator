import queue
import threading

from django.db import close_old_connections

from main import generate_image_metadata, infer_shutterstock_categories

from .models import Batch, Item, LogLine

_queue = queue.Queue()
_lock = threading.Lock()
_started = False


def log(batch, message):
    LogLine.objects.create(batch=batch, message=message)


def enqueue(batch_id):
    _queue.put(batch_id)


def ensure_worker():
    """Start the single background worker once and requeue batches left over from a restart."""
    global _started
    with _lock:
        if _started:
            return
        _started = True
        Item.objects.filter(status="processing").update(status="queued")
        for batch in Batch.objects.filter(status__in=["queued", "running"]).order_by("created"):
            _queue.put(batch.id)
        threading.Thread(target=_loop, daemon=True).start()


def _loop():
    while True:
        batch_id = _queue.get()
        try:
            run_batch(batch_id)
        except Exception as e:
            print(f"❌ Batch {batch_id} failed: {e}")
        finally:
            close_old_connections()


def run_batch(batch_id):
    batch = Batch.objects.get(id=batch_id)
    items = list(batch.items.filter(status="queued"))
    total = batch.items.count()
    batch.status = "running"
    batch.save(update_fields=["status"])
    log(batch, f"📸 Found {total} image(s). Starting processing...")

    for item in items:
        batch.refresh_from_db(fields=["cancel_requested"])
        if batch.cancel_requested:
            batch.items.filter(status="queued").update(status="cancelled")
            batch.status = "cancelled"
            batch.save(update_fields=["status"])
            log(batch, "⏹ Cancelled — progress so far was saved.")
            return

        idx = item.position + 1
        item.status = "processing"
        item.save(update_fields=["status"])
        log(batch, f"[{idx}/{total}] 🔄 Processing {item.filename}...")
        try:
            metadata = generate_image_metadata(str(item.path))
            tags = metadata["keywords"]
            item.title = metadata["title"]
            item.keywords = ", ".join(tags)
            item.categories = infer_shutterstock_categories(tags)
            item.editorial = metadata.get("editorial", False)
            item.status = "done"
            item.save()
            log(batch, f"✅ {item.title}")
            log(batch, f"   📌 Tags: {len(tags)} keywords")
            log(batch, f"   📂 Categories: {item.categories or 'None'}")
        except Exception as e:
            item.status = "error"
            item.error = str(e)
            item.save(update_fields=["status", "error"])
            log(batch, f"❌ Error processing {item.filename}:")
            log(batch, f"   {e}")

    batch.status = "done"
    batch.save(update_fields=["status"])
    log(batch, "✨ DONE! CSV files generated — use the download buttons")
