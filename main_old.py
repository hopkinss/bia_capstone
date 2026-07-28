# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
from pathlib import Path
import uuid
from google.cloud import storage as gcs
from google.cloud import aiplatform
from pydantic_settings import BaseSettings, SettingsConfigDict
from vertexai.language_models import TextEmbeddingModel
import vertexai
from typing import Any

class Settings(BaseSettings):
    gcp_project_id: str = "r-doc-gen"
    gcp_location: str = "us-central1"
    embedding_model: str = "text-embedding-004"
    gcs_bucket_name: str = "r-doc-agentr-doc-gen"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()

# GCS prefixes
_SOURCE_PREFIX = "src_files"
_EMBEDDINGS_ROOT = "embeddings"
# Move data to a subfolder so the Indexer doesn't see metadata.jsonl
_DATA_BLOB = f"{_EMBEDDINGS_ROOT}/data/embeddings.json"
_METADATA_BLOB = f"{_EMBEDDINGS_ROOT}/metadata.jsonl"

def embed_text(model: TextEmbeddingModel, text: str) -> list[float]:
    result = model.get_embeddings([text])
    return result[0].values

def embed_qmd_from_gcs(model: TextEmbeddingModel) -> list[dict]:
    client = gcs.Client(project=settings.gcp_project_id)
    bucket = client.bucket(settings.gcs_bucket_name)
    records: list[dict[str, Any]] = []
    blobs = bucket.list_blobs(prefix=_SOURCE_PREFIX)
    for blob in blobs:
        if blob.name.endswith('.qmd'):
            content = blob.download_as_text(encoding="utf-8")
            embedding = embed_text(model, content)
            record_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, blob.name))
            records.append({"id": record_id, "embedding": embedding, "content": content, "filename": Path(blob.name).name})
            print(f"  Embedded: {blob.name}")
    return records

def save_embeddings_to_gcs(records: list[dict]):
    client = gcs.Client(project=settings.gcp_project_id)
    bucket = client.bucket(settings.gcs_bucket_name)

    # Upload embeddings to the /data subfolder
    embedding_lines = [json.dumps({"id": r["id"], "embedding": r["embedding"]}) for r in records]
    bucket.blob(_DATA_BLOB).upload_from_string("\n".join(embedding_lines), content_type="application/x-jsonlines")

    # Upload metadata to the root folder
    metadata_lines = [json.dumps({"id": r["id"], "filename": r["filename"], "content": r["content"]}) for r in records]
    bucket.blob(_METADATA_BLOB).upload_from_string("\n".join(metadata_lines), content_type="application/x-jsonlines")
    print(f"  Saved data to: gs://{settings.gcs_bucket_name}/{_DATA_BLOB}")

def build_index_from_gcs():
    model = TextEmbeddingModel.from_pretrained(settings.embedding_model)

    print("Step 1: Embedding files...")
    records = embed_qmd_from_gcs(model)
    if not records:
        print("No records found to index.")
        return

    save_embeddings_to_gcs(records)
    dims = len(records[0]["embedding"])

    print("Step 2: Creating Vector Search Index (this can take 30-60 minutes)...")
    index = aiplatform.MatchingEngineIndex.create_tree_ah_index(
        display_name="r-doc-rag-index",
        contents_delta_uri=f"gs://{settings.gcs_bucket_name}/{_EMBEDDINGS_ROOT}/data/",
        dimensions=dims,
        approximate_neighbors_count=150,
        distance_measure_type="COSINE_DISTANCE",
        leaf_node_embedding_count=500,
        leaf_nodes_to_search_percent=7,
    )

    print(f"Step 3: Creating Index Endpoint...")
    endpoint = aiplatform.MatchingEngineIndexEndpoint.create(
        display_name="r-doc-rag-endpoint",
        public_endpoint_enabled=True
    )

    print(f"Step 4: Deploying Index {index.resource_name} to {endpoint.resource_name}...")
    print(f"Step 4: Deploying Index to Endpoint (this can take 15-30 minutes)...")
    endpoint.deploy_index(
        index=index,
        deployed_index_id="r_doc_rag_index_deployed"
    )
    print("Deployment complete.")

if __name__ == "__main__":
    # Vertex AI API requires a quota project when using local Application Default Credentials.
    # This must be set before any Vertex AI/AI Platform initialization.
    os.environ["GOOGLE_CLOUD_QUOTA_PROJECT"] = settings.gcp_project_id
    vertexai.init(project=settings.gcp_project_id, location=settings.gcp_location)
    aiplatform.init(project=settings.gcp_project_id, location=settings.gcp_location)
    build_index_from_gcs()