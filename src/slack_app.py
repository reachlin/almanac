"""
Slack-facing glue: request signature verification and event handling.
Kept separate from handler.py so the Slack-specific bits are easy to find
and swap (e.g. for a different chat platform) without touching the Lambda
entrypoint's routing logic.
"""
import hmac
import re
from hashlib import sha256

from slack_sdk import WebClient

from ai import answer

MENTION_RE = re.compile(r"<@[^>]+>")


def verify_slack_signature(event, signing_secret):
    try:
        headers = event.get("headers", {}) or {}
        signature = headers["X-Slack-Signature"]
        timestamp = headers["X-Slack-Request-Timestamp"]
        basestring = f"v0:{timestamp}:{event['body']}"
        computed = "v0=" + hmac.new(signing_secret.encode(), basestring.encode(), sha256).hexdigest()
        return hmac.compare_digest(computed, signature)
    except Exception as e:
        print(f"verify_slack_signature: {e}")
        return False


def handle_event(secrets, body):
    event = body.get("event", {}) or {}
    if event.get("bot_id"):
        return  # ignore our own messages and other bots, avoid echo loops
    if event.get("type") != "app_mention":
        return

    channel = event["channel"]
    thread_ts = event.get("thread_ts", event["ts"])
    question = MENTION_RE.sub("", event.get("text", "")).strip()

    client = WebClient(token=secrets.get("SLACK_BOT_TOKEN"))
    try:
        reply = answer(secrets, question) or "I don't have anything to add on that."
    except Exception as e:
        print(f"handle_event: {e}")
        reply = "Sorry, something went wrong answering that."

    client.chat_postMessage(channel=channel, thread_ts=thread_ts, text=reply)
