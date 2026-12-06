"""Pinned local Chinese encoder. Runtime never downloads model files."""
from pathlib import Path
import json


class LocalEncoder:
    def __init__(self, settings):
        self.settings = settings
        self._model = None

    def load(self):
        if self._model is None:
            path = self.settings.retrieval_model_path or self.settings.storage_root / "models" / "bge-small-zh-v1.5"
            if not (Path(path) / "config.json").is_file():
                raise RuntimeError("embedding_unavailable")
            try:
                manifest = json.loads((Path(path) / "mat-model.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise RuntimeError("embedding_model_manifest_missing") from None
            if not isinstance(manifest, dict) or manifest.get("model") != self.settings.retrieval_model or manifest.get("revision") != self.settings.retrieval_revision:
                raise RuntimeError("embedding_model_revision_mismatch")
            # No remote code, automatic HTTP request or provider key required.
            import os
            import torch
            torch.set_num_threads(min(4, os.cpu_count() or 1))
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(str(path), device="cpu", local_files_only=True, trust_remote_code=False)
            self._model.max_seq_length = 512
        return self._model

    @property
    def tokenizer(self):
        return self.load().tokenizer

    def encode_texts(self, texts, query=False):
        prefix = "为这个句子生成表示以用于检索相关文章：" if query else ""
        prepared = [prefix + text for text in texts]
        # Callers use token-bounded chunks. Reject accidental truncation here.
        if any(len(self.tokenizer.encode(text, add_special_tokens=True)) > 512 for text in prepared):
            raise ValueError("Embedding text exceeds the 512-token limit")
        return self.load().encode(prepared, batch_size=16, normalize_embeddings=True, show_progress_bar=False).tolist()
