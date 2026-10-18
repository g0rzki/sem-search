from app.models import DocumentStatus

# Business rule: the document lifecycle.
# draft -> published -> archived and draft -> archived; archived is final.
ALLOWED_TRANSITIONS: dict[DocumentStatus, set[DocumentStatus]] = {
    DocumentStatus.DRAFT: {DocumentStatus.PUBLISHED, DocumentStatus.ARCHIVED},
    DocumentStatus.PUBLISHED: {DocumentStatus.ARCHIVED},
    DocumentStatus.ARCHIVED: set(),
}


def can_change_status(current: DocumentStatus, new: DocumentStatus) -> bool:
    # Setting the current status again is allowed and changes nothing.
    return new == current or new in ALLOWED_TRANSITIONS[current]
