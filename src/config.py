"""
Secrets loading. In Lambda, BOT_SECRETS points at an AWS Secrets Manager
secret ARN holding all config as a flat JSON object. Locally (or in CI),
leave BOT_SECRETS unset and export the same keys as plain env vars instead.
"""
import json
import os

import boto3


def load_secrets():
    secret_id = os.environ.get("BOT_SECRETS", "")
    if not secret_id:
        return dict(os.environ)
    client = boto3.client("secretsmanager")
    resp = client.get_secret_value(SecretId=secret_id)
    return json.loads(resp["SecretString"])
