#!/usr/bin/env bash
# Validate YAML syntax only. Style rules are checked by the yamllint hook.
set -euo pipefail

yamllint --no-warnings -d '{rules: {}}' "$@"
