# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from google.cloud import storage as gcs
from google.cloud import aiplatform
from pydantic_settings import BaseSettings, SettingsConfigDict
from vertexai.language_models import TextEmbeddingModel
from vertexai.generative_models import GenerativeModel
import vertexai




class Settings(BaseSettings):
    gcp_project_id: str = "r-doc-gen"
    gcp_location: str = "us-central1"
    embedding_model: str = "text-embedding-004"
    generative_model: str = "gemini-2.5-flash"
    gcs_bucket_name: str = "r-doc-agentr-doc-gen"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()

# GCS prefixes
_SOURCE_PREFIX = "src_files"
_EMBEDDINGS_ROOT = "embeddings"
_DATA_BLOB = f"{_EMBEDDINGS_ROOT}/data/embeddings.json"
_METADATA_BLOB = f"{_EMBEDDINGS_ROOT}/metadata.jsonl"



def find_similar_examples(query_text: str, num_neighbors: int = 10) -> str:
    """Search the Vector Index for similar QMD examples to use as context."""
    try:
        model = TextEmbeddingModel.from_pretrained(settings.embedding_model)
        query_emb = embed_text(model, query_text)

        # This assumes the index is already deployed as per build_index_from_gcs
        # In a real scenario, you'd store/lookup the endpoint ID
        endpoints = aiplatform.MatchingEngineIndexEndpoint.list(filter='display_name="r-doc-rag-endpoint"')
        if not endpoints:
            print("No Index Endpoint found with name 'r-doc-rag-endpoint'.")
            return "Note: Vector Search Index not found. Please run the indexing pipeline first."
        
        # Re-instantiate the endpoint object by resource name to ensure the internal public match client is initialized.
        endpoint = aiplatform.MatchingEngineIndexEndpoint(endpoints[0].resource_name)
        if not endpoint.deployed_indexes:
            print(f"Endpoint {endpoint.display_name} has no deployed indexes.")
            return "Note: No index is currently deployed to the endpoint."

        # Dynamically get the ID of the first deployed index on this endpoint
        active_deployed_id = endpoint.deployed_indexes[0].id
        print(f"Querying deployed index: {active_deployed_id}")

        response = endpoint.find_neighbors(
            queries=[query_emb],
            deployed_index_id=active_deployed_id,
            num_neighbors=num_neighbors
        )

        # Retrieve the actual content for the neighbors
        # In a production app, you'd use a database. Here we peek at the metadata.jsonl in GCS.
        client = gcs.Client(project=settings.gcp_project_id)
        bucket = client.bucket(settings.gcs_bucket_name)
        
        blob = bucket.blob(_METADATA_BLOB)
        if not blob.exists():
            return "Note: Metadata file not found in GCS. Index might be out of sync."
            
        metadata_str = blob.download_as_text()
        
        context_parts = []
        neighbor_ids = [n.id for n in response[0]]
        
        for line in metadata_str.splitlines():
            record = json.loads(line)
            if record["id"] in neighbor_ids:
                context_parts.append(f"Document: {record.get('document_name', record['filename'])}\nContent: {record['content']}")

        return "\n\n".join(context_parts) if context_parts else "No relevant context found."
    except Exception as e:
        print(f"Error finding neighbors: {e}")
        return ""

    
def chat_with_docs(question: str) -> str:
    """Answers a user question by retrieving context from the vector index."""
    context = find_similar_examples(question)
    model = GenerativeModel(settings.generative_model)
    
    prompt = f"""
    You are a technical assistant for R documentation. Use the following context to answer the user's question.
    Please provide the answer in clear Markdown format, using headers, lists, and code blocks where appropriate.

    Context:
    {context}
    
    User Question: {question}
    """
    response = model.generate_content(prompt)
    return response.text

def generate_qmd_from_r(
    r_blob_name: str
) -> str:
    """Generate a .qmd file from an R source file."""
    client = gcs.Client(project=settings.gcp_project_id)
    bucket = client.bucket(settings.gcs_bucket_name)

    # Read R source
    r_code = bucket.blob(r_blob_name).download_as_text()

    # Optional: Find similar styles from existing docs
    context_examples = find_similar_examples(r_code)

    model = GenerativeModel(settings.generative_model)

    prompt = f"""
    You are an expert R and Quarto documentation assistant. 
    The source file being documented is named: {Path(r_blob_name).name}
    {context_examples}
    
    Task:
    - Take the following R source code.
    - Generate a Quarto (.qmd) document that includes follwoing sections:
      - Description
      - Parameters and Arguments (Columns : Parameter	Description	Valid Values	Default) in markdown format
      - Return Value - List all the return value properties in markdown format
      - Examples - Only include example function calls . DOnt include any additional r code 
      - Uses clear headings and sections
      - Use the YAML from the example qmd that are in the src_files area 
    - DO NOT wrap the entire response in markdown code blocks (e.g., avoid using ```qmd ... ```). Return the raw Quarto content.
   
    R Source Code:
    {r_code}
    """

    response = model.generate_content(prompt)
    qmd_text = response.text.strip()

    # Strip markdown code blocks if the model wrapped the result despite instructions
    lines = qmd_text.splitlines()
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].startswith("```"):
        # Remove the first line (the fence/language tag) and the last line (closing fence)
        qmd_text = "\n".join(lines[1:-1]).strip()

    # Save QMD next to src_files
    qmd_blob_name = f"{_SOURCE_PREFIX}/{Path(r_blob_name).stem}.qmd"
    bucket.blob(qmd_blob_name).upload_from_string(qmd_text, content_type="text/plain")

    print(f"Generated QMD: gs://{settings.gcs_bucket_name}/{qmd_blob_name}")
    return qmd_blob_name


def embed_text(model: TextEmbeddingModel, text: str) -> list[float]:
    result = model.get_embeddings([text])
    return result[0].values


def embed_qmd_from_gcs(model: TextEmbeddingModel) -> list[dict]:
    """Read all .qmd files from GCS and embed them."""
    client = gcs.Client(project=settings.gcp_project_id)
    bucket = client.bucket(settings.gcs_bucket_name)

    records: list[dict[str, Any]] = []
    blobs = bucket.list_blobs(prefix=_SOURCE_PREFIX)

    for blob in blobs:
        if blob.name.endswith(".qmd"):
            content = blob.download_as_text(encoding="utf-8")
            embedding = embed_text(model, content)
            record_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, blob.name))
            records.append(
                {
                    "id": record_id,
                    "embedding": embedding,
                    "content": content,
                    "filename": Path(blob.name).name,
                }
            )
            print(f"  Embedded: {blob.name}")

    return records


def list_qmd_files() -> list[str]:
    """List all generated .qmd files in GCS."""
    client = gcs.Client(project=settings.gcp_project_id)
    bucket = client.bucket(settings.gcs_bucket_name)
    blobs = bucket.list_blobs(prefix=_SOURCE_PREFIX)
    return [blob.name for blob in blobs if blob.name.endswith(".qmd") and Path(blob.name).name.startswith("func_spi_")]


def save_embeddings_to_gcs(records: list[dict]):
    """Save embeddings and metadata to GCS for Matching Engine."""
    client = gcs.Client(project=settings.gcp_project_id)
    bucket = client.bucket(settings.gcs_bucket_name)

    # Embeddings (for index)
    embedding_lines = [
        json.dumps({"id": r["id"], "embedding": r["embedding"]}) for r in records
    ]
    bucket.blob(_DATA_BLOB).upload_from_string(
        "\n".join(embedding_lines),
        content_type="application/x-jsonlines",
    )

    # Metadata (for retrieval / debugging)
    metadata_lines = [
        json.dumps(
            {
                "id": r["id"],
                "filename": r["filename"],
                "content": r["content"],
            }
        )
        for r in records
    ]
    bucket.blob(_METADATA_BLOB).upload_from_string(
        "\n".join(metadata_lines),
        content_type="application/x-jsonlines",
    )

    print(f"  Saved data to: gs://{settings.gcs_bucket_name}/{_DATA_BLOB}")


def build_index_from_gcs():
    """Build and deploy a Matching Engine index from embeddings stored in GCS."""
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

    print("Step 3: Creating Index Endpoint...")
    endpoint = aiplatform.MatchingEngineIndexEndpoint.create(
        display_name="r-doc-rag-endpoint",
        public_endpoint_enabled=True,
    )

    print("Step 4: Deploying Index to Endpoint (this can take 15-30 minutes)...")
    endpoint.deploy_index(
        index=index,
        deployed_index_id="r_doc_rag_index_deployed",
    )
    print("Deployment complete.")


def run_pipeline_for_new_r(
    r_blob_name: str
):
    """Full pipeline: R → QMD → embeddings → index."""
    print("Step 0: Generating QMD from R...")
    generate_qmd_from_r(r_blob_name)

    print("Step 1–4: Building index from GCS...")
    build_index_from_gcs()


if __name__ == "__main__":
    # Vertex AI API requires a quota project when using local Application Default Credentials.
    os.environ["GOOGLE_CLOUD_QUOTA_PROJECT"] = settings.gcp_project_id

    vertexai.init(project=settings.gcp_project_id, location=settings.gcp_location)
    aiplatform.init(project=settings.gcp_project_id, location=settings.gcp_location)

 