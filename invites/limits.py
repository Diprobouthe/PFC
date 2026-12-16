"""Operational fan-out ceiling for invitations and purpose-specific teams.

This limits one creation/send action, not the size of the community or the
rules of an individual match. Keep the task DB constraint in sync by migration.
"""
MAX_GROUP_SIZE = 20
MAX_RECIPIENTS = MAX_GROUP_SIZE


def valid_recipient_ids(ids, *, maximum=MAX_RECIPIENTS):
    return (isinstance(ids, list) and 1 <= len(ids) <= maximum
            and all(type(pk) is int and 0 < pk <= 9223372036854775807 for pk in ids))
