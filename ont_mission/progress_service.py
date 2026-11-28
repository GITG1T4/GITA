"""Prepare reports from the validated PostgreSQL read model; never sends Telegram."""
from .reporting import summary
from .outbox import enqueue


def prepare(repository, settings, *, sa=None, sto=None):
    if not (settings.enabled and settings.access_reviewed and settings.reports_enabled):
        return {'state': 'DISABLED'}
    # No sheet, caller-supplied aggregate or Tactical browser data enters this path.
    data = summary(repository.snapshot(), sa, sto)
    if not data['total']:
        return {'state': 'NO_VALIDATED_DATA'}
    job_id = enqueue(repository, data)
    return {'state': 'QUEUED' if job_id else 'DUPLICATE', 'outbox_id': job_id}
