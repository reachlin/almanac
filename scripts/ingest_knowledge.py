"""
Chunk every markdown file under a knowledge folder, embed each chunk, and
upsert the vectors into the bot's S3 Vectors index.

Chunking splits on blank lines, so keep one self-contained fact per
paragraph in your markdown — the bot retrieves the top few matching
chunks (see MEMORY_TOP_K in src/ai.py), so a paragraph mixing several
unrelated facts still makes each individual match noisier and less
relevant.

Safe to re-run: each vector's key is a deterministic hash of
(relative file path, chunk index), so editing a file and re-running
overwrites the old vector in place instead of piling up duplicates.
Note: if a re-run produces *fewer* chunks than before (e.g. you deleted a
paragraph), the extra old vectors at the tail aren't cleaned up
automatically — delete them by key if you need an exact match to the file.
"""
import argparse
import hashlib
import os
import re
import sys

import boto3
from openai import OpenAI

EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "text-embedding-ada-002")


def chunk_markdown(text):
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
    chunks = []
    heading = None
    for block in blocks:
        if block.startswith("#"):
            heading = block.lstrip("#").strip()
            continue
        chunks.append(f"{heading}: {block}" if heading else block)
    return chunks


def get_embedding(client, text):
    res = client.embeddings.create(input=[text.replace("\n", " ")], model=EMBEDDING_MODEL)
    return res.data[0].embedding


def vector_key(source, index):
    return hashlib.md5(f"{source}#{index}".encode()).hexdigest()


def iter_markdown_files(folder):
    for root, _, files in os.walk(folder):
        for name in sorted(files):
            if name.endswith(".md"):
                yield os.path.join(root, name)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", default="knowledge", help="Folder of markdown files to ingest")
    parser.add_argument("--bucket", required=True, help="S3 Vectors bucket name")
    parser.add_argument("--index", required=True, help="S3 Vectors index name")
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()

    client = OpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        organization=os.environ.get("OPENAI_API_ORG"),
    )
    s3vectors = boto3.client("s3vectors", region_name=args.region)

    total = 0
    for path in iter_markdown_files(args.folder):
        source = os.path.relpath(path, args.folder)
        with open(path) as f:
            text = f.read()

        chunks = chunk_markdown(text)
        if not chunks:
            print(f"{source}: no chunks, skipping")
            continue

        vectors = []
        for i, chunk in enumerate(chunks):
            print(f"{source}[{i}] embedding ({len(chunk)} chars): {chunk[:80]!r}...")
            embedding = get_embedding(client, chunk)
            vectors.append({
                "key": vector_key(source, i),
                "data": {"float32": embedding},
                "metadata": {"full_text": chunk, "source": source, "chunk": i},
            })

        s3vectors.put_vectors(vectorBucketName=args.bucket, indexName=args.index, vectors=vectors)
        total += len(vectors)
        print(f"{source}: upserted {len(vectors)} vectors")

    print(f"Done. {total} vectors upserted into {args.bucket}/{args.index}")


if __name__ == "__main__":
    sys.exit(main())
