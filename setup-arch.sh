#!/usr/bin/env bash
# Delegates to install.sh so both scripts stay 100% in sync.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/install.sh" "$@"
