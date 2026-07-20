"""
Read/write access to the bot's long-term memory: an S3 Vectors index.

Vectors are written by scripts/ingest_knowledge.py (chunked markdown from
the knowledge/ folder) and read here at answer time. Both sides must use
the same embedding model — a mismatch doesn't error, it just makes
similarity search quietly meaningless, since the two sets of vectors would
live in different semantic spaces.
"""
import os
import re

import boto3
from openai import OpenAI

EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "text-embedding-ada-002")


def _openai_client(secrets):
    return OpenAI(
        api_key=secrets.get("OPENAI_API_KEY"),
        organization=secrets.get("OPENAI_API_ORG"),
    )


def embed(secrets, text):
    client = _openai_client(secrets)
    res = client.embeddings.create(input=[text.replace("\n", " ")], model=EMBEDDING_MODEL)
    return res.data[0].embedding


def _s3vectors(secrets):
    return boto3.client("s3vectors", region_name=secrets.get("AWS_REGION", "us-east-2"))


def query_memory(secrets, query, top_k=3):
    bucket = secrets.get("S3_VECTOR_BUCKET")
    index = secrets.get("S3_VECTOR_INDEX")
    if not bucket or not index:
        return []
    embedding = embed(secrets, query)
    rsp = _s3vectors(secrets).query_vectors(
        vectorBucketName=bucket,
        indexName=index,
        queryVector={"float32": embedding},
        topK=top_k,
        returnDistance=True,
        returnMetadata=True,
    )
    results = []
    for v in rsp.get("vectors", []):
        text = re.sub(r"<[^>]+>", " ", v["metadata"].get("full_text", ""))
        results.append({"text": text, "distance": v.get("distance"), "metadata": v.get("metadata")})
    return results


def upsert_memory(secrets, vectors):
    bucket = secrets.get("S3_VECTOR_BUCKET")
    index = secrets.get("S3_VECTOR_INDEX")
    _s3vectors(secrets).put_vectors(vectorBucketName=bucket, indexName=index, vectors=vectors)
