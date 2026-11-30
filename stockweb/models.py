import uuid

from django.conf import settings
from django.db import models


class Batch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=16, default="queued")  # queued/running/done/cancelled
    cancel_requested = models.BooleanField(default=False)


class Item(models.Model):
    batch = models.ForeignKey(Batch, related_name="items", on_delete=models.CASCADE)
    position = models.PositiveIntegerField()
    filename = models.CharField(max_length=255)
    status = models.CharField(max_length=16, default="queued")  # queued/processing/done/error/cancelled
    title = models.TextField(blank=True)
    keywords = models.TextField(blank=True)
    categories = models.CharField(max_length=255, blank=True)
    editorial = models.BooleanField(default=False)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["position"]

    @property
    def path(self):
        return settings.MEDIA_DIR / str(self.batch_id) / self.filename


class LogLine(models.Model):
    batch = models.ForeignKey(Batch, related_name="logs", on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)
    message = models.CharField(max_length=1000)
