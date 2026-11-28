"""Behaviour that only PostgreSQL shows. Runs when TEST_DATABASE_URL points to PostgreSQL."""
import threading

import pytest
from sqlalchemy import text

from app.database import Base, make_database
from app.models import DocumentCreate, DocumentStatus
from app.repository import ConflictError, DocumentRepository
from conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.skipif(
    not (TEST_DATABASE_URL or "").startswith("postgresql"),
    reason="needs TEST_DATABASE_URL with a PostgreSQL database",
)


@pytest.fixture
def repository():
    engine, sessions = make_database(TEST_DATABASE_URL)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    repository = DocumentRepository(sessions)
    repository.seed_if_empty()
    yield repository, sessions
    engine.dispose()


def test_status_change_waits_for_a_concurrent_change_of_the_same_document(repository):
    repository, sessions = repository
    outcome = {}

    def publish():
        try:
            outcome["result"] = repository.change_status(1, DocumentStatus.PUBLISHED)
        except ConflictError as exc:
            outcome["result"] = exc

    with sessions.begin() as other:
        # Another transaction locks document 1 (draft) and archives it.
        other.execute(text("SELECT id FROM documents WHERE id = 1 FOR UPDATE"))
        worker = threading.Thread(target=publish)
        worker.start()
        worker.join(timeout=1)
        assert worker.is_alive()  # blocked by the lock instead of reading the old status
        other.execute(text("UPDATE documents SET status = 'archived' WHERE id = 1"))
    worker.join(timeout=5)

    # After the commit the rule sees 'archived', so publishing is rejected.
    assert isinstance(outcome["result"], ConflictError)
    assert repository.get_document(1).status == DocumentStatus.ARCHIVED


def test_title_longer_after_case_folding_is_stored(repository):
    repository, _ = repository
    title = "\u00df" * 200  # sharp s; 200 characters that case-fold to 400
    created = repository.create_document(DocumentCreate(title=title, content="Some text."))

    assert repository.get_document(created.id).title == title
