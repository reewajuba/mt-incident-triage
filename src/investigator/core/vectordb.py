"""Vector database abstraction and Qdrant implementation."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import structlog

from investigator.core.config import QdrantSettings

logger = structlog.get_logger(__name__)


@dataclass
class VectorDocument:
    """A document stored in the vector database."""

    id: str
    vector: list[float]
    payload: dict = field(default_factory=dict)


@dataclass
class SearchResult:
    """A single search result from the vector database."""

    id: str
    score: float
    payload: dict = field(default_factory=dict)


class VectorStore(ABC):
    """Abstract interface for vector database operations."""

    @abstractmethod
    async def ensure_collection(self, name: str, dimensions: int) -> None:
        """Create a collection if it doesn't exist.

        @param name - Collection name
        @param dimensions - Vector dimensionality
        """

    @abstractmethod
    async def upsert(self, collection: str, documents: list[VectorDocument]) -> int:
        """Insert or update documents in a collection.

        @param collection - Target collection name
        @param documents - Documents with vectors and payloads
        @returns Number of documents upserted
        """

    @abstractmethod
    async def search(
        self,
        collection: str,
        vector: list[float],
        *,
        limit: int = 10,
        score_threshold: float = 0.0,
        filter_conditions: dict | None = None,
    ) -> list[SearchResult]:
        """Search for similar vectors.

        @param collection - Collection to search in
        @param vector - Query vector
        @param limit - Maximum results to return
        @param score_threshold - Minimum similarity score
        @param filter_conditions - Optional metadata filters
        @returns Ranked list of search results
        """

    @abstractmethod
    async def delete(self, collection: str, ids: list[str]) -> int:
        """Delete documents by ID.

        @param collection - Collection to delete from
        @param ids - Document IDs to remove
        @returns Number of documents deleted
        """

    @abstractmethod
    async def collection_exists(self, collection: str) -> bool:
        """True when the collection has been created.

        Lets a caller tell "nothing has been indexed yet" from "indexed, no
        matches". A search returns an empty list for both, and an agent handed
        an empty list cannot tell which it is looking at.

        @param collection - Collection to check
        @returns Whether the collection exists
        """

    @abstractmethod
    async def close(self) -> None:
        """Release any held resources."""


class VectorDimensionMismatchError(RuntimeError):
    """Raised when a collection's stored width disagrees with the active model."""


class QdrantStore(VectorStore):
    """Vector store backed by a local Qdrant instance.

    @param settings - Qdrant connection configuration
    @param namespace - Suffix scoping collections to one embedding model, so
        vectors from different models never share a collection
    """

    def __init__(self, settings: QdrantSettings, *, namespace: str = "") -> None:
        self._settings = settings
        self._namespace = namespace
        self._client: QdrantClient | None = None  # noqa: F821

    def _get_client(self) -> "QdrantClient":  # noqa: F821
        """Lazy-initialize the Qdrant client."""
        if self._client is None:
            from qdrant_client import QdrantClient
            # The version probe is a second round-trip on every start, and when
            # Qdrant is down it prints a warning before the real error does.
            # Dimension mismatches, the failure that matters, are checked by us.
            self._client = QdrantClient(url=self._settings.url, check_compatibility=False)
        return self._client

    def _collection_name(self, name: str) -> str:
        """Prefix, and optionally model-scope, a logical collection name."""
        base = f"{self._settings.collection_prefix}_{name}"
        return f"{base}__{self._namespace}" if self._namespace else base

    @staticmethod
    def _stored_size(info: object) -> int | None:
        """Read the configured vector width off a collection description."""
        vectors = info.config.params.vectors  # type: ignore[attr-defined]
        if vectors is None:
            return None
        # Unnamed vectors give a VectorParams; named vectors give a dict.
        if isinstance(vectors, dict):
            first = next(iter(vectors.values()), None)
            return getattr(first, "size", None)
        return getattr(vectors, "size", None)

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        """Create a collection, or verify an existing one matches.

        @param name - Collection name (will be prefixed and namespaced)
        @param dimensions - Vector size required by the active embedding model
        @raises VectorDimensionMismatchError - Existing collection has another width
        """
        from qdrant_client.models import Distance, VectorParams

        client = self._get_client()
        full_name = self._collection_name(name)

        existing = [c.name for c in client.get_collections().collections]

        if full_name in existing:
            stored = self._stored_size(client.get_collection(full_name))
            if stored is not None and stored != dimensions:
                raise VectorDimensionMismatchError(
                    f"Collection '{full_name}' stores {stored}-dimension vectors but the "
                    f"active embedding model produces {dimensions}. These are not "
                    f"comparable. Re-index into a fresh collection, or set "
                    f"embedding.model back to the one that wrote this collection."
                )
            return

        logger.info("creating_qdrant_collection", name=full_name, dimensions=dimensions)
        client.create_collection(
            collection_name=full_name,
            vectors_config=VectorParams(size=dimensions, distance=Distance.COSINE),
        )

    async def upsert(self, collection: str, documents: list[VectorDocument]) -> int:
        """Upsert documents into Qdrant.

        @param collection - Collection name (will be prefixed)
        @param documents - Documents to upsert
        @returns Number of documents upserted
        """
        from qdrant_client.models import PointStruct

        client = self._get_client()
        full_name = self._collection_name(collection)

        points = [
            PointStruct(
                id=doc.id,
                vector=doc.vector,
                payload=doc.payload,
            )
            for doc in documents
        ]

        if points:
            client.upsert(collection_name=full_name, points=points)
            logger.debug("qdrant_upsert", collection=full_name, count=len(points))

        return len(points)

    async def search(
        self,
        collection: str,
        vector: list[float],
        *,
        limit: int = 10,
        score_threshold: float = 0.0,
        filter_conditions: dict | None = None,
    ) -> list[SearchResult]:
        """Search Qdrant for similar vectors.

        @param collection - Collection name (will be prefixed)
        @param vector - Query vector
        @param limit - Max results
        @param score_threshold - Minimum score filter
        @param filter_conditions - Payload fields that must match. A scalar
            must equal; a list matches any of its members
        @returns Ranked search results
        """
        client = self._get_client()
        full_name = self._collection_name(collection)

        # Searching before anything has been written is an ordinary state, not
        # an error: the collection simply does not exist yet.
        if not client.collection_exists(full_name):
            logger.warning("collection_missing", collection=full_name)
            return []

        query_filter = None
        if filter_conditions:
            from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue
            conditions = [
                FieldCondition(
                    key=k,
                    match=MatchAny(any=list(v)) if isinstance(v, list | tuple | set)
                    else MatchValue(value=v),
                )
                for k, v in filter_conditions.items()
            ]
            query_filter = Filter(must=conditions)

        results = client.query_points(
            collection_name=full_name,
            query=vector,
            limit=limit,
            score_threshold=score_threshold if score_threshold > 0 else None,
            query_filter=query_filter,
        )

        return [
            SearchResult(
                id=str(point.id),
                score=point.score,
                payload=point.payload or {},
            )
            for point in results.points
        ]

    async def delete(self, collection: str, ids: list[str]) -> int:
        """Delete points from Qdrant by ID.

        @param collection - Collection name (will be prefixed)
        @param ids - Point IDs to delete
        @returns Number of points deleted
        """
        from qdrant_client.models import PointIdsList

        client = self._get_client()
        full_name = self._collection_name(collection)

        if ids:
            client.delete(
                collection_name=full_name,
                points_selector=PointIdsList(points=ids),
            )

        return len(ids)

    async def collection_exists(self, collection: str) -> bool:
        """True when the namespaced collection is present in Qdrant.

        @param collection - Logical collection name (will be prefixed)
        @returns Whether it exists
        """
        return self._collection_exists(self._collection_name(collection))

    def _collection_exists(self, full_name: str) -> bool:
        """True when the collection is present, without raising if it is not."""
        try:
            return self._get_client().collection_exists(full_name)
        except Exception:
            return False

    async def close(self) -> None:
        """Close the Qdrant client."""
        if self._client is not None:
            self._client.close()
            self._client = None

    async def __aenter__(self) -> "QdrantStore":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()
