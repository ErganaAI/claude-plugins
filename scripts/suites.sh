#!/bin/sh
# Every tests/*.test.py and tests/*.test.sh, from the repository's root: ci.yml, macos-nightly.yml and
# scripts/preflight.sh run the suites through it. Exits 1 when one failed; its last line then names them.
failed=
for t in tests/*.test.py tests/*.test.sh; do
  [ -f "$t" ] || continue
  if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::group::$t"; else echo "== $t"; fi
  case $t in *.py) python3 "$t" ;; *) sh "$t" ;; esac || failed="$failed ${t#tests/}"
  [ -z "${GITHUB_ACTIONS:-}" ] || echo "::endgroup::"
done
[ -z "$failed" ] || { echo "suites failed:$failed"; exit 1; }
