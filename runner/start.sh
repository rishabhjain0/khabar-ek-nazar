#!/bin/bash
# Registers once (token from the REG_TOKEN env var, only needed the first time), then runs jobs forever.
# The runner's settings live in /runner/state (a Docker volume), so restarts don't need a new token.
set -e
cd /runner
if [ -f state/.runner ]; then cp -a state/. /runner/; fi
if [ ! -f .runner ]; then
  : "${REG_TOKEN:?first start needs REG_TOKEN}"
  ./config.sh --unattended --url "https://github.com/${REPO}" --token "${REG_TOKEN}" \
    --name pc --labels pc --work _work --replace
  mkdir -p state && cp -a .runner .credentials .credentials_rsaparams state/ 2>/dev/null || true
fi
exec ./run.sh
