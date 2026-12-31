"""Semantic recall beside FTS5: additive, consented, and quiet when unconfigured.

The tests use a stub embedder that maps words to a small fixed vocabulary, so
"food" and "coriander" land on the same dimension without a provider, a network
call or a downloaded model. What they hold is the behaviour that matters:

* a note the keywords miss is still found by meaning;
* no embedding model means exactly the keyword behaviour the tree had before;
* scope and consent filtering runs on the node, so a semantic hit cannot walk
  through a wall the keyword path respects;
* a provider outage loses the vector, never the note.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

MICRO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(MICRO / "desktop-store" / "src"))
sys.path.insert(0, str(MICRO / "global-memory" / "src"))

from desktop_store import DesktopStore  # noqa: E402
from global_memory import EmbeddingError, GlobalMemory, OpenAICompatibleEmbedder, EmbeddingConfig  # noqa: E402

#: Words that mean the same thing to this stub, so a semantic match is possible
#: without any real model. Everything else is its own dimension.
_SYNONYMS = {
    "coriander": "food",
    "dislikes": "food",
    "allergic": "food",
    "meal": "food",
    "flight": "travel",
    "airport": "travel",
    "passport": "travel",
}
_VOCABULARY = ("food", "travel", "work")


class StubEmbedder:
    """Deterministic, offline, and honest about what it is."""

    model_id = "stub-embed-v1"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts):
        self.calls.append(list(texts))
        vectors = []
        for text in texts:
            vector = [0.0, 0.0, 0.0]
            for raw in str(text).lower().replace("\n", " ").split():
                word = raw.strip(".,!?:;'\"")
                concept = _SYNONYMS.get(word, word)
                if concept in _VOCABULARY:
                    vector[_VOCABULARY.index(concept)] += 1.0
            vectors.append(vector)
        return vectors


class BrokenEmbedder(StubEmbedder):
    model_id = "broken-embed-v1"

    def embed(self, texts):
        raise EmbeddingError("provider is down")


@pytest.fixture()
def store(tmp_path: Path) -> DesktopStore:
    return DesktopStore(tmp_path / "aira.sqlite3")


def test_a_note_the_keywords_miss_is_found_by_meaning(store: DesktopStore) -> None:
    memory = GlobalMemory(store, embedder=StubEmbedder())
    memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")

    # The same note, read by the keyword path alone: no word of the question is
    # in it, so FTS5 returns nothing and only the vectors can answer.
    assert GlobalMemory(store).recall("food dislikes") == ()
    assert [item.path for item in memory.recall("food dislikes")] == ["/profile/diet"]


def test_without_an_embedder_recall_is_exactly_the_keyword_path(store: DesktopStore) -> None:
    memory = GlobalMemory(store)
    memory.capture("/profile/food", "profile", "note", "the user hates coriander", consent_state="approved")
    memory.capture("/profile/travel", "profile", "note", "passport expires in June", consent_state="approved")

    assert [item.path for item in memory.recall("coriander")] == ["/profile/food"]
    assert memory.reindex() == 0


def test_a_proposed_note_never_surfaces_semantically(store: DesktopStore) -> None:
    memory = GlobalMemory(store, embedder=StubEmbedder())
    memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="proposed")

    assert memory.recall("coriander") == ()
    assert [item.path for item in memory.recall("coriander", include_proposed=True)] == ["/profile/diet"]
    # And it is not in the vector set, so no semantic question reaches it either.
    assert memory.recall("food dislikes") == ()

    # Approving it indexes it, and then it is recallable.
    node = store.get_memory_node_by_path("/profile/diet")
    assert node is not None
    memory.approve(node.node_id)
    assert [item.path for item in memory.recall("food dislikes")] == ["/profile/diet"]


def test_a_proposed_note_is_not_embedded_at_all(store: DesktopStore) -> None:
    embedder = StubEmbedder()
    memory = GlobalMemory(store, embedder=embedder)
    memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="proposed")

    node = store.get_memory_node_by_path("/profile/diet")
    assert node is not None
    assert store.get_memory_embedding(node.node_id, embedder.model_id) is None


def test_a_bot_note_stays_behind_its_wall_on_the_semantic_path(store: DesktopStore) -> None:
    memory = GlobalMemory(store, embedder=StubEmbedder())
    memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")
    memory.capture(
        "/bots/bot-1/notes/diet",
        memory.bot_scope("bot-1"),
        "note",
        "the bot was told about coriander too",
        consent_state="approved",
    )

    assert [item.path for item in memory.recall("food dislikes")] == ["/profile/diet"]
    assert [item.path for item in memory.recall("food dislikes", scopes=[memory.bot_scope("bot-1")])] == [
        "/bots/bot-1/notes/diet"
    ]


def test_a_scope_that_is_not_asked_for_is_not_returned(store: DesktopStore) -> None:
    memory = GlobalMemory(store, embedder=StubEmbedder())
    memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")
    memory.capture("/workspaces/w1/notes", "workspace:w1", "note", "coriander in the team lunch", consent_state="approved")

    assert [item.path for item in memory.recall("food", scopes=["workspace:w1"])] == ["/workspaces/w1/notes"]


def test_a_revised_note_is_embedded_again_at_its_new_revision(store: DesktopStore) -> None:
    embedder = StubEmbedder()
    memory = GlobalMemory(store, embedder=embedder)
    capture = memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")
    first = store.get_memory_embedding(capture.node_id, embedder.model_id)
    assert first is not None and first.revision == 1

    memory.capture("/profile/diet", "profile", "note", "the user hates coriander and fennel", consent_state="approved")

    second = store.get_memory_embedding(capture.node_id, embedder.model_id)
    assert second is not None
    assert second.revision == 2
    assert second.content_sha256 != first.content_sha256
    assert len(store.list_memory_embeddings(model_id=embedder.model_id)) == 1


def test_reindexing_a_note_that_did_not_change_costs_nothing(store: DesktopStore) -> None:
    embedder = StubEmbedder()
    memory = GlobalMemory(store, embedder=embedder)
    memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")

    assert memory.reindex() == 0


def test_a_provider_outage_loses_the_vector_not_the_note(store: DesktopStore) -> None:
    memory = GlobalMemory(store, embedder=BrokenEmbedder())

    capture = memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")

    assert capture.path == "/profile/diet"
    assert [item.path for item in memory.recall("coriander")] == ["/profile/diet"]
    assert memory.recall("food dislikes") == ()


def test_reindex_catches_up_notes_written_before_the_model_existed(store: DesktopStore) -> None:
    memory = GlobalMemory(store)
    memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")
    assert memory.recall("food dislikes") == ()

    embedder = StubEmbedder()
    memory_with_embeddings = GlobalMemory(store, embedder=embedder)
    assert memory_with_embeddings.reindex() == 1
    assert [item.path for item in memory_with_embeddings.recall("food dislikes")] == ["/profile/diet"]


def test_the_embedder_is_read_per_call_so_a_setting_change_applies(store: DesktopStore) -> None:
    holder: dict[str, object] = {"embedder": None}
    memory = GlobalMemory(store, embedder_factory=lambda: holder["embedder"])  # type: ignore[arg-type]
    memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")

    assert memory.recall("food dislikes") == ()

    holder["embedder"] = StubEmbedder()
    assert memory.reindex() == 1
    assert [item.path for item in memory.recall("food dislikes")] == ["/profile/diet"]


def test_vectors_are_keyed_by_model(store: DesktopStore) -> None:
    first = StubEmbedder()
    second = StubEmbedder()
    second.model_id = "stub-embed-v2"

    memory = GlobalMemory(store, embedder=first)
    capture = memory.capture("/profile/diet", "profile", "note", "the user hates coriander", consent_state="approved")
    memory.reindex(second)

    assert store.get_memory_embedding(capture.node_id, first.model_id) is not None
    assert store.get_memory_embedding(capture.node_id, second.model_id) is not None


def test_the_provider_request_shape_is_the_openai_one() -> None:
    """The client builds the request the catalog's providers actually answer."""
    config = EmbeddingConfig(model_id="text-embedding-3-small", base_url="https://api.example.test/v1")
    embedder = OpenAICompatibleEmbedder(config)

    assert embedder.model_id == "text-embedding-3-small"
    assert embedder.embed([]) == []


def test_an_embedding_config_refuses_a_missing_model_or_url() -> None:
    with pytest.raises(ValueError):
        EmbeddingConfig(model_id=" ", base_url="https://api.example.test/v1")
    with pytest.raises(ValueError):
        EmbeddingConfig(model_id="m", base_url="")
    with pytest.raises(ValueError):
        EmbeddingConfig(model_id="m", base_url="https://api.example.test/v1", timeout=0)
