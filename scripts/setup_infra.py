#!/usr/bin/env python3
"""
Provisions everything almanac needs, using plain boto3 — no Terraform, no
state file, no cloud-specific CI setup required. Safe to re-run: every step
checks what already exists before creating anything, so this also doubles
as the deploy script when dist/lambda.zip has been rebuilt.

    python scripts/package_lambda.sh
    python scripts/setup_infra.py \\
        --s3-vector-bucket my-bucket --s3-vector-index my-index

Run it again after editing src/ (and re-running package_lambda.sh) to push
new code to an existing deployment. Pick a different --name to run more
than one instance (e.g. a "-dev" and a "-prod" copy) side by side.
"""
import argparse
import json
import os
import time

import boto3
from botocore.exceptions import ClientError


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", default="almanac", help="Name for this deployment; used to name every resource")
    p.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-2"))
    p.add_argument("--s3-vector-bucket", required=True)
    p.add_argument("--s3-vector-index", required=True)
    p.add_argument("--async", dest="enable_async", action="store_true",
                    help="Offload Slack events to SNS instead of handling them inline. "
                         "Only needed if your bot's replies routinely take longer than a few seconds.")
    p.add_argument("--lambda-timeout", type=int, default=60)
    p.add_argument("--lambda-memory", type=int, default=512)
    p.add_argument("--zip-path", default="dist/lambda.zip", help="Built by package_lambda.sh; skipped if missing")
    return p.parse_args()


def ensure_vector_index(s3vectors, bucket, index):
    try:
        s3vectors.create_vector_bucket(vectorBucketName=bucket)
        print(f"s3 vectors bucket: {bucket} (created)")
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("ConflictException", "VectorBucketAlreadyExistsException"):
            raise
        print(f"s3 vectors bucket: {bucket} (exists)")

    try:
        s3vectors.create_index(
            vectorBucketName=bucket,
            indexName=index,
            dataType="float32",
            dimension=1536,
            distanceMetric="cosine",
            metadataConfiguration={"nonFilterableMetadataKeys": ["full_text"]},
        )
        print(f"s3 vectors index: {index} (created)")
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("ConflictException", "IndexAlreadyExistsException"):
            raise
        print(f"s3 vectors index: {index} (exists)")


def ensure_secret(sm, name):
    try:
        arn = sm.describe_secret(SecretId=name)["ARN"]
        print(f"secret: {name} (exists)")
        return arn
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
    placeholder = {
        "SLACK_BOT_TOKEN": "",
        "SLACK_SIGNING_SECRET": "",
        "OPENAI_API_KEY": "",
        "OPENAI_API_ORG": "",
    }
    arn = sm.create_secret(Name=name, SecretString=json.dumps(placeholder))["ARN"]
    print(f"secret: {name} (created — fill in real values before first use)")
    return arn


def ensure_lambda_role(iam, role_name, secret_arn, vector_index_arn, sns_arn):
    trust_policy = json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}],
    })
    try:
        role = iam.get_role(RoleName=role_name)["Role"]
        print(f"iam role: {role_name} (exists)")
        created = False
    except ClientError as e:
        if e.response["Error"]["Code"] != "NoSuchEntity":
            raise
        role = iam.create_role(RoleName=role_name, AssumeRolePolicyDocument=trust_policy)["Role"]
        print(f"iam role: {role_name} (created)")
        created = True

    iam.attach_role_policy(RoleName=role_name, PolicyArn="arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole")

    statements = [
        {"Sid": "SecretsRead", "Effect": "Allow", "Action": ["secretsmanager:GetSecretValue"], "Resource": secret_arn},
        {"Sid": "S3VectorsRead", "Effect": "Allow", "Action": ["s3vectors:QueryVectors", "s3vectors:GetVectors"], "Resource": vector_index_arn},
    ]
    if sns_arn:
        statements.append({"Sid": "SnsPublish", "Effect": "Allow", "Action": ["sns:Publish"], "Resource": sns_arn})
    iam.put_role_policy(RoleName=role_name, PolicyName=role_name, PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": statements}))

    if created:
        time.sleep(8)  # IAM is eventually consistent; a fresh role can 400 on first use
    return role["Arn"]


def ensure_lambda_function(lam, name, role_arn, zip_path, timeout, memory, env_vars):
    env_vars = {k: v for k, v in env_vars.items() if v}
    try:
        fn = lam.get_function(FunctionName=name)["Configuration"]
        print(f"lambda: {name} (exists)")
        lam.update_function_configuration(FunctionName=name, Role=role_arn, Timeout=timeout, MemorySize=memory, Environment={"Variables": env_vars})
        _wait_updatable(lam, name)
        if os.path.exists(zip_path):
            with open(zip_path, "rb") as f:
                lam.update_function_code(FunctionName=name, ZipFile=f.read())
            print(f"lambda: {name} (code updated from {zip_path})")
        return fn["FunctionArn"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise

    if not os.path.exists(zip_path):
        raise SystemExit(f"lambda {name} doesn't exist yet and {zip_path} is missing — run scripts/package_lambda.sh first")
    with open(zip_path, "rb") as f:
        fn = lam.create_function(
            FunctionName=name, Runtime="python3.12", Role=role_arn, Handler="handler.lambda_handler",
            Code={"ZipFile": f.read()}, Timeout=timeout, MemorySize=memory, Environment={"Variables": env_vars}, Publish=True,
        )
    print(f"lambda: {name} (created)")
    return fn["FunctionArn"]


def _wait_updatable(lam, name, attempts=10):
    for _ in range(attempts):
        if lam.get_function_configuration(FunctionName=name)["LastUpdateStatus"] != "InProgress":
            return
        time.sleep(3)


def ensure_apigateway(apigw, lam, name, lambda_arn, region, account_id):
    api_name = f"{name}-api"
    api_id = None
    for page in apigw.get_paginator("get_apis").paginate():
        api_id = next((a["ApiId"] for a in page["Items"] if a["Name"] == api_name), api_id)
    if api_id:
        print(f"api gateway: {api_name} (exists)")
    else:
        api_id = apigw.create_api(Name=api_name, ProtocolType="HTTP")["ApiId"]
        print(f"api gateway: {api_name} (created)")

    integrations = apigw.get_integrations(ApiId=api_id)["Items"]
    integration_id = next((i["IntegrationId"] for i in integrations if i["IntegrationUri"] == lambda_arn), None)
    if not integration_id:
        integration_id = apigw.create_integration(ApiId=api_id, IntegrationType="AWS_PROXY", IntegrationUri=lambda_arn, PayloadFormatVersion="2.0")["IntegrationId"]

    routes = apigw.get_routes(ApiId=api_id)["Items"]
    if not any(r["RouteKey"] == "POST /slack/events" for r in routes):
        apigw.create_route(ApiId=api_id, RouteKey="POST /slack/events", Target=f"integrations/{integration_id}")

    if not any(s["StageName"] == "$default" for s in apigw.get_stages(ApiId=api_id)["Items"]):
        apigw.create_stage(ApiId=api_id, StageName="$default", AutoDeploy=True)

    try:
        lam.add_permission(
            FunctionName=name, StatementId="allow-apigateway", Action="lambda:InvokeFunction",
            Principal="apigateway.amazonaws.com", SourceArn=f"arn:aws:execute-api:{region}:{account_id}:{api_id}/*/*",
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceConflictException":
            raise

    url = f"https://{api_id}.execute-api.{region}.amazonaws.com/slack/events"
    print(f"slack events url: {url}")
    return url


def ensure_sns(sns, lam, name, lambda_arn):
    topic_name = f"{name}-events"
    topic_arn = sns.create_topic(Name=topic_name)["TopicArn"]
    print(f"sns topic: {topic_name} (ensured)")
    if not any(s["Endpoint"] == lambda_arn for s in sns.list_subscriptions_by_topic(TopicArn=topic_arn)["Subscriptions"]):
        sns.subscribe(TopicArn=topic_arn, Protocol="lambda", Endpoint=lambda_arn)
    try:
        lam.add_permission(FunctionName=name, StatementId="allow-sns", Action="lambda:InvokeFunction", Principal="sns.amazonaws.com", SourceArn=topic_arn)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceConflictException":
            raise
    return topic_arn


def main():
    args = parse_args()
    account_id = boto3.client("sts").get_caller_identity()["Account"]
    vector_index_arn = f"arn:aws:s3vectors:{args.region}:{account_id}:bucket/{args.s3_vector_bucket}/index/{args.s3_vector_index}"
    secret_name = args.name

    sm = boto3.client("secretsmanager", region_name=args.region)
    iam = boto3.client("iam")
    lam = boto3.client("lambda", region_name=args.region)
    apigw = boto3.client("apigatewayv2", region_name=args.region)
    sns = boto3.client("sns", region_name=args.region)
    s3vectors = boto3.client("s3vectors", region_name=args.region)

    ensure_vector_index(s3vectors, args.s3_vector_bucket, args.s3_vector_index)
    secret_arn = ensure_secret(sm, secret_name)

    role_name = f"{args.name}-lambda"
    role_arn = ensure_lambda_role(iam, role_name, secret_arn, vector_index_arn, sns_arn=None)
    lambda_arn = ensure_lambda_function(lam, args.name, role_arn, args.zip_path, args.lambda_timeout, args.lambda_memory, {"BOT_SECRETS": secret_arn})

    if args.enable_async:
        sns_arn = ensure_sns(sns, lam, args.name, lambda_arn)
        ensure_lambda_role(iam, role_name, secret_arn, vector_index_arn, sns_arn)
        lam.update_function_configuration(FunctionName=args.name, Environment={"Variables": {"BOT_SECRETS": secret_arn, "SNS_TOPIC_ARN": sns_arn}})

    ensure_apigateway(apigw, lam, args.name, lambda_arn, args.region, account_id)

    print(f"\ndone. Fill in the secret before your first Slack message:")
    print(f"  aws secretsmanager put-secret-value --secret-id {secret_name} --secret-string file://secret.json")


if __name__ == "__main__":
    main()
