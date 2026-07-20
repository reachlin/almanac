"""
Lambda entrypoint. Routes two kinds of invocations:

- API Gateway (Slack's HTTP webhook): verify the request, then either hand
  off to SNS for async processing (so the actual LLM call doesn't have to
  finish inside Slack's 3-second ack window) or, if no SNS_TOPIC_ARN is
  configured, handle it inline (fine for local/dev, or low-traffic bots).
- SNS (the async path above): run the real work and post back to Slack.

Code outside lambda_handler runs once per cold start and persists across
warm invocations — that's why secrets are loaded at module scope.
"""
import json
import os
from urllib.parse import unquote_plus

import boto3

from config import load_secrets
from slack_app import verify_slack_signature, handle_event

SECRETS = load_secrets()


def _handle_sns_records(records):
    for record in records:
        try:
            message = json.loads(record["Sns"]["Message"])
            handle_event(SECRETS, message)
        except Exception as e:
            print(f"_handle_sns_records: {e}")


def lambda_handler(event, context):
    try:
        records = event.get("Records", [])
        if records:
            _handle_sns_records(records)
            return {"statusCode": 200}

        headers = event.get("headers", {}) or {}
        if headers.get("X-Slack-Retry-Num"):
            return {"statusCode": 200, "body": "retry ignored"}

        body = event.get("body")
        if not body:
            return {"statusCode": 400, "body": "missing body"}

        json_body = json.loads(unquote_plus(body))

        # Slack's one-time event-subscription URL verification handshake
        if json_body.get("challenge"):
            return {"statusCode": 200, "body": json_body["challenge"]}

        if not verify_slack_signature(event, SECRETS.get("SLACK_SIGNING_SECRET", "")):
            return {"statusCode": 403, "body": "invalid signature"}

        topic_arn = os.environ.get("SNS_TOPIC_ARN")
        if topic_arn:
            boto3.client("sns").publish(TopicArn=topic_arn, Message=json.dumps(json_body))
        else:
            handle_event(SECRETS, json_body)

        return {"statusCode": 200}
    except Exception as e:
        print(f"lambda_handler error: {e}")
        return {"statusCode": 500, "body": str(e)}
