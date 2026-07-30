from django.db import models


class SentEmail(models.Model):
    """Audit record of every email the worker actually handed to the provider.
    Used by the Section 2 test to assert 'no job is lost'."""

    recipient = models.EmailField()
    subject = models.CharField(max_length=255)
    sent_at = models.DateTimeField(auto_now_add=True)


class DeadLetter(models.Model):
    """Dead-letter store for jobs that exhausted all retries. Instead of
    silently dropping a permanently-failing email, we persist it here so it can
    be inspected/replayed by an operator."""

    recipient = models.EmailField()
    subject = models.CharField(max_length=255)
    payload = models.JSONField(default=dict)
    error = models.TextField()
    failed_at = models.DateTimeField(auto_now_add=True)
