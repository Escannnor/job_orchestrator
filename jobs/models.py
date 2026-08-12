from django.db import models

import uuid


class Job(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        RUNNING = "running"
        SUCCEEDED = "succeeded"
        FAILED = "failed"      # will retry
        DEAD = "dead"          # exhausted retries, needs human review

    # UUID, not auto-increment int: job IDs get exposed via API/CLI
    # (job-status <id>), and sequential ints leak volume info and invite
    # enumeration. UUID also means a client can generate the ID itself
    # before submission if needed later.
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # What to run. Storing a string handler name (not a function reference)
    # so jobs are serializable and survive process restarts — the worker
    # looks this up in a registry dict at execution time.
    handler = models.CharField(max_length=255)
    payload = models.JSONField(default=dict)

    # Idempotency: unique + indexed. A submit_job() call with a key that
    # already exists must be a no-op (return the existing job), not a new
    # row. The race condition (two submits with the same key at the same
    # instant) is handled at the DB level via this unique constraint —
    # the second INSERT fails, and submit_job() catches that and returns
    # the existing row instead. Relying on a "check then insert" in
    # Python is NOT safe here; the constraint is the real guard.
    idempotency_key = models.CharField(max_length=255, unique=True, db_index=True)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)

    attempt_count = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)

    # Backoff: don't pick this job up again until this time.
    # Worker query becomes: WHERE status='pending' AND next_attempt_at <= now()
    next_attempt_at = models.DateTimeField(auto_now_add=True)

    # Crash recovery: if a worker dies mid-execution, a job can be stuck
    # "running" forever with no way to tell it's actually abandoned.
    # locked_by + locked_at let a reaper process detect: status=running
    # AND locked_at < now() - heartbeat_timeout → force back to pending.
    locked_by = models.CharField(max_length=255, null=True, blank=True)
    locked_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            # This is the index the worker's polling query hits constantly —
            # WHERE status='pending' AND next_attempt_at <= now()
            models.Index(fields=["status", "next_attempt_at"]),
        ]

    def __str__(self):
        return f"Job({self.id}, {self.handler}, {self.status})"


class JobAttempt(models.Model):
    """
    One row per execution attempt. Never updated after creation —
    append-only, so the full failure history is queryable:
    'show me every error for job X, in order.'
    """
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="attempts")

    attempt_number = models.PositiveIntegerField()
    worker_id = models.CharField(max_length=255)

    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)

    succeeded = models.BooleanField(default=False)
    exception_type = models.CharField(max_length=255, null=True, blank=True)
    exception_message = models.TextField(null=True, blank=True)

    class Meta:
        ordering = ["attempt_number"]
        unique_together = ("job", "attempt_number")
# Create your models here.
