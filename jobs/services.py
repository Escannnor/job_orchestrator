from django.db import IntegrityError, transaction
from .models import Job


def submit_job(handler: str, payload: dict, idempotency_key: str) -> Job:
    """
    Create a job, or return the existing one if this idempotency_key
    was already submitted.

    Why "return existing" instead of raising an error on duplicate?
    Because the realistic caller scenario is: a service calls submit_job(),
    the network drops before it gets the response, it retries the exact
    same request. That retry should NOT create a second job — it should
    get back the same job it already (successfully) created. Raising an
    error here would force every caller to write their own try/except
    just to handle a normal retry, which defeats the point of idempotency
    being handled centrally.

    Why the try/except instead of "check if it exists, then create"?
    Because check-then-create has a race window: two concurrent calls
    can both pass the "doesn't exist yet" check before either one
    inserts. We proved in the shell that Postgres's unique constraint
    is what actually stops the duplicate — so we let the INSERT be the
    check, and catch the failure instead of trying to prevent it ahead
    of time in Python.
    """
    try:
        with transaction.atomic():
            job = Job.objects.create(
                handler=handler,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        return job
    except IntegrityError:
        # The unique constraint fired — someone already submitted this
        # exact idempotency_key. Fetch and return that existing job
        # instead of propagating the crash to the caller.
        return Job.objects.get(idempotency_key=idempotency_key)