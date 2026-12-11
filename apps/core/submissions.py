from django.core.exceptions import PermissionDenied

from .models import SubmissionToken


def claim_submission(actor, token, action):
    """Claim a token inside the transaction that creates its result."""
    if token is None:
        return None
    submission, _ = SubmissionToken.objects.get_or_create(actor=actor, token=token, defaults={"action": action})
    if submission.action != action:
        raise PermissionDenied
    return submission


def remember_result(submission, result_id):
    if submission is not None:
        submission.result_id = result_id
        submission.save(update_fields=["result_id"])
