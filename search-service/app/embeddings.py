"""Text embeddings computed with a sentence-transformers model on the CPU."""

# all-MiniLM-L6-v2 produces 384-dimensional vectors.
EMBEDDING_DIMENSIONS = 384
DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def document_text(title: str, content: str) -> str:
    """The text that represents a document: its title followed by its content."""
    return f"{title}. {content}"


class SentenceEncoder:
    """Loads the model once and encodes texts in batches."""

    def __init__(self, model_name: str = DEFAULT_MODEL) -> None:
        # Imported here, so tests with a fake encoder do not load PyTorch.
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model_name, device="cpu")

    def encode(self, texts: list[str]) -> list[list[float]]:
        # Normalised vectors, so cosine similarity equals the dot product.
        vectors = self.model.encode(
            texts, batch_size=64, normalize_embeddings=True, convert_to_numpy=True
        )
        return vectors.tolist()
