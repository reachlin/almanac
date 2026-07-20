# Almanac

A small, hackable framework for building a Slack bot that answers questions
from your team's own knowledge — running on a single AWS Lambda, with
[S3 Vectors](https://aws.amazon.com/s3/features/vectors/) as its memory.
No database to run, no Terraform, no state file.

```
Slack ──▶ API Gateway ──▶ Lambda ──▶ OpenAI (embed + chat)
                            │
                            ▼
                        S3 Vectors index  ◀── scripts/ingest_knowledge.py
                                                (markdown files in knowledge/)
```

Someone `@mentions` the bot in Slack. The Lambda embeds the question, looks
up the closest-matching chunks in the S3 Vectors index, and hands them to
GPT-4o as grounding context along with the question. The answer gets
posted back in-thread. Your knowledge base is just markdown files — edit
one, run the ingest script, done.

## Why this exists

Most "Slack bot + AI" starter projects assume you'll stand up a vector
database (Pinecone, pgvector, etc.) and a server to run the bot on. This
one assumes neither: S3 Vectors is pay-per-use with no cluster to manage,
and Lambda + API Gateway is the whole runtime. The entire deployable unit
is a handful of Python files and one zip file.

## Quickstart

**1. Prerequisites**
- An AWS account with credentials configured locally (`aws configure`)
- A Slack app ([api.slack.com/apps](https://api.slack.com/apps)) with:
  - Bot token scopes: `app_mentions:read`, `chat:write`
  - Event Subscriptions enabled, subscribed to `app_mention` (you'll add
    the Request URL after step 4, once it exists)
- An OpenAI API key

**2. Install dependencies (local dev only — deploy packages its own)**
```bash
pip install -r src/requirements.txt
```

**3. Build the Lambda package**
```bash
scripts/package_lambda.sh
```
This installs `src/requirements.txt` into `build/` alongside `src/*.py`
and zips it to `dist/lambda.zip`.

**4. Provision AWS and deploy**
```bash
python scripts/setup_infra.py \
  --name almanac \
  --s3-vector-bucket my-almanac-vectors \
  --s3-vector-index my-almanac-index
```
This creates the S3 Vectors bucket/index, a Secrets Manager secret, the
Lambda's IAM role, the Lambda function itself, and an HTTP API Gateway in
front of it — checking what already exists each time, so re-running it
after a code change just pushes the new zip. It prints the Slack events
URL at the end; paste that into your Slack app's Event Subscriptions
Request URL.

**5. Fill in the secret**
```bash
aws secretsmanager put-secret-value --secret-id almanac --secret-string '{
  "SLACK_BOT_TOKEN": "xoxb-...",
  "SLACK_SIGNING_SECRET": "...",
  "OPENAI_API_KEY": "sk-...",
  "OPENAI_API_ORG": "org-...",
  "S3_VECTOR_BUCKET": "my-almanac-vectors",
  "S3_VECTOR_INDEX": "my-almanac-index"
}'
```

**6. Add some knowledge**
Edit or add markdown files under `knowledge/`, one fact per paragraph
(see `knowledge/example.md`), then:
```bash
python scripts/ingest_knowledge.py \
  --folder knowledge \
  --bucket my-almanac-vectors \
  --index my-almanac-index
```
Re-run this any time you edit the markdown — it's idempotent, so editing
and re-running overwrites the old vectors in place.

**7. Talk to it**
`@mention` the bot in any channel it's been invited to.

## Configuration

Everything the bot needs at runtime lives in one Secrets Manager JSON blob
(or plain env vars if you run it outside Lambda — see `src/config.py`):

| Key | Required | Purpose |
|---|---|---|
| `SLACK_BOT_TOKEN` | yes | Posts replies |
| `SLACK_SIGNING_SECRET` | yes | Verifies incoming Slack requests |
| `OPENAI_API_KEY` | yes | Embeddings + chat |
| `OPENAI_API_ORG` | no | OpenAI org header |
| `S3_VECTOR_BUCKET` / `S3_VECTOR_INDEX` | yes | The bot's memory |
| `CHAT_MODEL` | no | Defaults to `gpt-4o` |
| `EMBEDDING_MODEL` | no | Defaults to `text-embedding-ada-002` — **must match** between `ingest_knowledge.py` and `src/memory.py`, or similarity search silently stops working |
| `MEMORY_TOP_K` | no | How many chunks to retrieve per question (default 3) |

## Project layout

```
src/
  handler.py    Lambda entrypoint — routes API Gateway vs. SNS invocations
  slack_app.py  Signature verification, event handling, posts the reply
  ai.py         Builds the prompt, calls the chat model, runs tool calls
  memory.py     Embeds text, queries/writes the S3 Vectors index
  tools.py      Tool-calling scaffold — add your own tools here
  config.py     Loads secrets from Secrets Manager or plain env vars
scripts/
  package_lambda.sh   Builds dist/lambda.zip
  setup_infra.py      Provisions/updates AWS (boto3, idempotent)
  ingest_knowledge.py Chunks + embeds + upserts knowledge/*.md
knowledge/
  *.md          Your bot's knowledge base
```

## Adding a tool

Give the bot the ability to *do* things (not just answer questions) by
adding an entry to `TOOL_SPECS` and a branch in `dispatch_tool` in
`src/tools.py`. `src/ai.py` already runs the tool-calling loop — no other
wiring needed.

## Handling slow replies

By default the Lambda answers inline, inside Slack's ~3 second ack
window. If your tools or prompts routinely take longer than that, deploy
with `--async` on `setup_infra.py`: it adds an SNS topic, and the Lambda
publishes the event to it and returns immediately instead of blocking on
the LLM call, with a second invocation doing the real work.

## Notes

- S3 Vectors is a newer AWS service; region availability and boto3/CLI
  support can vary — check `aws s3vectors help` on your CLI version if
  `setup_infra.py` errors on the bucket/index step.
- Nothing here is Slack-specific at the memory layer — `src/memory.py`
  and `scripts/ingest_knowledge.py` would work unchanged behind a
  different chat frontend.

## License

See `LICENSE`.
