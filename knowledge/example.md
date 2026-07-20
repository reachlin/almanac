# Example Knowledge

This is an example entry. Delete it and add your own `.md` files here —
one topic per paragraph, separated by a blank line. Each paragraph becomes
one independently searchable memory entry for the bot.

Keep each fact self-contained: don't split one fact across two paragraphs,
and don't cram unrelated facts into one paragraph. The bot retrieves the
top few matching chunks per question, so a paragraph mixing several
facts still makes each individual match noisier and less relevant.

You don't need to touch any application code to update what the bot
knows — just edit a markdown file here and re-run
`scripts/ingest_knowledge.py` to re-embed and re-upload it.
