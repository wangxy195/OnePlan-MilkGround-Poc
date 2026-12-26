"""Select a reused calculation without changing its original audit dates."""
from django.db.models.functions import Coalesce
from django.utils import timezone


def active_first(query):
    return query.order_by(Coalesce('activated_at', 'created_at').desc(), '-pk')


def reactivate(run, scope):
    # Manual adjustments supersede their parents. Never silently discard one.
    while child := run.adjusted_runs.order_by('-pk').first():
        run = child
    if active_first(scope).values_list('pk', flat=True).first() != run.pk:
        run.activated_at = timezone.now()
        run.save(update_fields=['activated_at'])
    return run
