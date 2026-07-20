#!/usr/bin/env bash
# Builds the Lambda deployment zip: src/ + its pip dependencies.
# Run before setup_infra.py (which uploads dist/lambda.zip) or before
# deploying manually with `aws lambda update-function-code`.
set -euo pipefail

cd "$(dirname "$0")/.."

rm -rf build dist
mkdir -p build dist

pip install -r src/requirements.txt -t build/ --quiet
cp src/*.py build/

cd build
zip -r ../dist/lambda.zip . -x '*.pyc' -x '__pycache__/*' >/dev/null
cd ..

echo "Built dist/lambda.zip ($(du -h dist/lambda.zip | cut -f1))"
