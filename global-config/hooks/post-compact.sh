#!/bin/bash
# Report whether the compaction summary returned the marker that pre-compact.sh issued
# for the same session, directory and repository. A rejected report uses up no record.
# Hook event: PostCompact
#
# The shared code lives in pre-compact.sh next to this file. This entry point passes
# the hook JSON on stdin through to it with a fixed mode. "verified" confirms the
# event pairing only. Every other outcome is "unverified", never a failure, and this
# hook always exits 0.

case "${BASH_SOURCE[0]}" in
    */*) SHARED_HOOK="${BASH_SOURCE[0]%/*}/pre-compact.sh" ;;
    *) SHARED_HOOK="./pre-compact.sh" ;;
esac

if [ -f "$SHARED_HOOK" ]; then
    /bin/bash "$SHARED_HOOK" post-compact
else
    printf 'Compaction snapshot unverified (shared-hook-missing)\n'
fi

exit 0
