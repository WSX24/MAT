"""Process-owned, versioned Chroma index using explicit cosine distance."""
from pathlib import Path
import os


class ChromaIndex:
    def __init__(self, path, version):
        self.path = Path(path)
        self.version = version
        self._client = None
        self._collection = None
        self._lock_file = None

    def collection(self):
        if self._collection is None:
            self.path.mkdir(parents=True, exist_ok=True)
            stream = (self.path / ".mat-writer.lock").open("a+b")
            if stream.tell() == 0:
                stream.write(b"0"); stream.flush()
            stream.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                stream.close()
                raise RuntimeError("vector_index_in_use: stop the other MAT process before maintenance") from None
            self._lock_file = stream
            try:
                import chromadb
                from chromadb.config import Settings
                self._client = chromadb.PersistentClient(path=str(self.path), settings=Settings(anonymized_telemetry=False))
                self._collection = self._client.get_or_create_collection(
                    name="learning-" + self.version, embedding_function=None,
                    configuration={"hnsw": {"space": "cosine"}},
                )
            except BaseException:
                self.close()
                raise
        return self._collection

    def upsert(self, chunks, embeddings):
        if not chunks:
            return
        self.collection().upsert(
            ids=[chunk["id"] for chunk in chunks], embeddings=embeddings,
            documents=[chunk["text"] for chunk in chunks],
            metadatas=[{key: chunk[key] for key in ("owner_user_id", "subject", "record_id", "index_job_id")} for chunk in chunks],
        )

    def query(self, vector, owner, subject, limit, record_ids=None):
        collection = self.collection()
        if not collection.count() or record_ids == []:
            return []
        filters = [{"owner_user_id": owner}, {"subject": subject}]
        if record_ids is not None:
            filters.append({"record_id": {"$in": record_ids}})
        result = collection.query(query_embeddings=[vector], n_results=limit,
            where={"$and": filters}, include=["distances"])
        return [{"id": key, "distance": distance} for key, distance in zip(result["ids"][0], result["distances"][0])]

    def contains(self, ids):
        """A ready SQL job must also have its vectors after an index rebuild."""
        if not ids:
            return True
        found = self.collection().get(ids=list(ids), include=[])["ids"]
        return set(found) == set(ids)

    def close(self):
        # All access is serialized by the retrieval service. Release the native
        # client before the process lock, including same-process CLI invocations.
        try:
            if self._client is not None:
                self._collection = None
                from chromadb.api.client import SharedSystemClient
                try:
                    self._client._system.stop()
                finally:
                    SharedSystemClient._identifier_to_system.pop(self._client._identifier, None)
                    self._client = None
        finally:
            if self._lock_file is not None:
                self._lock_file.close()
                self._lock_file = None
