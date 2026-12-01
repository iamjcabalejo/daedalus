#!/usr/bin/env bash
# Build the input bundle for /argus. Reads GitHub; writes only under a new temp folder
# (plus a detached worktree registered in a sibling clone, removed by --cleanup).
#
# Usage:
#   argus-bundle.sh <owner/repo> <pr-number> [--sha <commit>] [--workspace <dir>]
#   argus-bundle.sh --local [--working-tree] [<base-ref>]
#   argus-bundle.sh --cleanup <root-dir>
#
# --local diffs merge-base..HEAD (scope "head"; uncommitted changes are not reviewed and a warning says so).
# --local --working-tree diffs the merge base against the working tree, untracked non-ignored files included
# (scope "working-tree"). It builds the diff through a temporary index (GIT_INDEX_FILE inside the bundle's temp
# folder): `git read-tree HEAD` then `git add -A` there, so the developer's index, refs and working tree are never
# touched. `git add -A` does write loose blob objects into the repository's object store; they are unreachable and
# removed by a normal `git gc`. The source fingerprint is computed before and after the diff and a difference aborts
# with "tree changed while bundling". Paths under docs/reviews, docs/qa, docs/traces, docs/scans and .workflow/runs
# are left out of the working-tree diff, as they are from the fingerprint.
#
# Prints KEY=value lines: ROOT, BUNDLE, BUNDLE_JSON, CHECKOUT, COMPARE, REPO, N, SHA, SHA7, REVIEW_ID, TICKET_KEYS,
# SCOPE (head | working-tree) and FINGERPRINT (sha256:…). BUNDLE_JSON (bundle.json) holds repository, branch,
# head_sha, base_ref, base_sha, merge_base, scope, fingerprint and review_id for `artifacts.py review-assemble`.
# Environment: ARGUS_TICKET_RE (tickets.key); ARGUS_COMPARE_WITH (review.compare_with), the GitHub login
# whose review of the PR is saved to COMPARE for /argus --compare.
set -euo pipefail

die() { echo "argus-bundle: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "$1 not found on PATH"; }
need git; need jq; need python3
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
ARTIFACTS="$HERE/artifacts.py"
# Files whose changes describe the tree rather than being part of it (roadmap 6.10); same list as lib/fingerprint.py.
EXCLUDE_PATHSPECS=(':(exclude)docs/reviews' ':(exclude)docs/qa' ':(exclude)docs/traces' ':(exclude)docs/scans' ':(exclude).workflow/runs')

fingerprint_json() { # <repo> [artifacts.py fingerprint args] → {overall, roots, …}; never inherits a temporary index
  local repo="$1"; shift
  env -u GIT_INDEX_FILE -u GIT_DIR -u GIT_WORK_TREE python3 -I "$ARTIFACTS" fingerprint --repo "$repo" "$@" ||
    die "cannot fingerprint $repo"
}

# A GitHub login, optionally an app's "[bot]" account. Checked before any network call.
if [ -n "${ARGUS_COMPARE_WITH:-}" ] && ! printf '%s' "$ARGUS_COMPARE_WITH" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9-]{0,38}(\[bot\])?$'; then
  die "ARGUS_COMPARE_WITH '$ARGUS_COMPARE_WITH' is not a GitHub login (for example my-reviewer[bot])"
fi

MARK='<!-- argus-review:'

ticket_keys() { # title, branch, body → up to 3 unique keys, title first
  # ARGUS_TICKET_RE (from tickets.key in .workflow/config.yml or .argus.yml) overrides the generic pattern; \d is mapped to [0-9] for grep -E.
  local re="${ARGUS_TICKET_RE:-}"
  re="${re//\\d/[0-9]}"
  for src in "$@"; do
    if [ -n "$re" ]; then
      printf '%s\n' "$src" | tr '[:lower:]' '[:upper:]' | grep -oE "$re" || true
    else
      printf '%s\n' "$src" | grep -oE '\b[A-Za-z][A-Za-z0-9]{1,9}-[0-9]+\b' | tr '[:lower:]' '[:upper:]' |
        grep -vE '^(UTF|SHA|ISO|RFC|HTTP|TLS|AES|PG|V|X|ES)[0-9]*-' || true
    fi
  done | awk '!seen[$0]++' | head -3 | tr '\n' ' '
}

right_lines() { # unified diff → path:line for every RIGHT-side line GitHub can anchor to
  awk '
    /^\+\+\+ \/dev\/null/ { path=""; next }
    /^\+\+\+ b\//         { path=substr($0,7); next }
    /^@@/                 { match($0, /\+[0-9]+/); n=substr($0,RSTART+1,RLENGTH-1)+0; next }
    path=="" || /^\\/     { next }
    /^\+/ || /^ /         { print path ":" n; n++; next }
  ' "$1"
}

write_meta() {
  local f="$1"; shift
  : > "$f"
  for kv in "$@"; do printf '%s=%q\n' "${kv%%=*}" "${kv#*=}" >> "$f"; done
}

if [ "${1:-}" = "--cleanup" ]; then
  root="${2:-}"; [ -f "$root/meta.env" ] || die "no meta.env in '$root'"
  # shellcheck disable=SC1091
  . "$root/meta.env"
  if [ "$CHECKOUT_KIND" = worktree ]; then git -C "$SIBLING" worktree remove --force "$CHECKOUT" 2>/dev/null || true; fi
  rm -rf "$root"
  echo "REMOVED=$root"; exit 0
fi

ROOT="$(mktemp -d "${TMPDIR:-/tmp}/argus.XXXXXX")"
B="$ROOT/bundle"; C="$ROOT/compare"; mkdir -p "$B" "$C"

if [ "${1:-}" = "--local" ]; then
  top="$(git rev-parse --show-toplevel 2>/dev/null)" || die "--local must run inside a git repo"
  REPO="$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null || git -C "$top" remote get-url origin | sed -E 's#(\.git)?$##; s#^.*[:/]([^/]+/[^/]+)$#\1#')"
  WORKTREE=0; base=""; shift
  for arg in "$@"; do
    case "$arg" in
      --working-tree) WORKTREE=1 ;;
      -*) die "unknown option $arg" ;;
      *) [ -z "$base" ] || die "more than one base ref ('$base', '$arg')"; base="$arg" ;;
    esac
  done
  if [ -z "$base" ]; then
    def="$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name 2>/dev/null || echo main)"
    base="origin/$def"
  fi
  git -C "$top" rev-parse --verify -q "$base" >/dev/null || die "base ref '$base' not found"
  SHA="$(git -C "$top" rev-parse HEAD)"; branch="$(git -C "$top" branch --show-current)"
  mb="$(git -C "$top" merge-base "$base" HEAD)"
  BASE_REF="$base"; BASE_SHA="$(git -C "$top" rev-parse "$base^{commit}")"; MERGE_BASE="$mb"
  log="$(git -C "$top" log --format='- %s%n%b' "$mb"..HEAD)"
  if [ "$WORKTREE" = 1 ]; then
    SCOPE=working-tree
    fp_before="$(fingerprint_json "$top")"
    # Temporary index: the developer's index is never read for writing, only HEAD's tree and the working tree are.
    (
      export GIT_INDEX_FILE="$ROOT/worktree.index"
      git -C "$top" read-tree HEAD
      git -C "$top" add -A -- . "${EXCLUDE_PATHSPECS[@]}"
      git -C "$top" diff --cached "$mb" -- . "${EXCLUDE_PATHSPECS[@]}" > "$B/diff.patch"
      git -C "$top" diff --cached --numstat "$mb" -- . "${EXCLUDE_PATHSPECS[@]}" > "$ROOT/numstat.txt"
    ) || die "cannot build the working-tree diff"
    rm -f "$ROOT/worktree.index"
    fp_after="$(fingerprint_json "$top")"
    [ "$(jq -r .overall <<<"$fp_before")" = "$(jq -r .overall <<<"$fp_after")" ] || die "tree changed while bundling (the fingerprint differs before and after the diff); rerun once nothing is editing the tree"
    FP_JSON="$fp_after"
    NUMSTAT="$(cat "$ROOT/numstat.txt")"
  else
    SCOPE=head
    git -C "$top" diff "$mb" HEAD > "$B/diff.patch"
    NUMSTAT="$(git -C "$top" diff --numstat "$mb" HEAD)"
    FP_JSON="$(fingerprint_json "$top" --rev HEAD)"
    [ -z "$(git -C "$top" status --porcelain)" ] || echo "WARNING=uncommitted changes are not reviewed (HEAD only)"
  fi
  printf '%s\n' "$NUMSTAT" |
    jq -R -s --arg t "$branch" --arg b "$log" --arg h "$branch" --arg base "$base" --arg sha "$SHA" '
      {title:$t, body:$b, headRefName:$h, baseRefName:$base, headRefOid:$sha,
       files:[split("\n")[] | select(length>0) | split("\t") | {path:.[2], additions:(.[0]|tonumber? // 0), deletions:(.[1]|tonumber? // 0)}]}' > "$B/pr.json"
  echo "none" > "$B/prior.md"; echo "none" > "$B/replies.md"
  N=""; REVIEW_ID="$REPO@$branch:$SHA"; CHECKOUT="$top"; KIND=local; SIB=""
  [ "$SCOPE" = head ] || REVIEW_ID="$REVIEW_ID+wt-$(jq -r '.overall[7:19]' <<<"$FP_JSON")"
  keys="$(ticket_keys "$branch" "$log")"
else
  need gh
  REPO="${1:-}"; N="${2:-}"; shift 2 || true
  [[ "$REPO" =~ ^[^/]+/[^/]+$ ]] && [[ "$N" =~ ^[0-9]+$ ]] || die "usage: <owner/repo> <pr-number> [--sha <commit>] [--workspace <dir>]"
  want_sha=""; ws="$PWD"
  while [ $# -gt 0 ]; do
    case "$1" in
      --sha) want_sha="$2"; shift 2 ;;
      --workspace) ws="$2"; shift 2 ;;
      *) die "unknown option $1" ;;
    esac
  done

  gh pr view "$N" -R "$REPO" --json number,title,body,url,author,headRefName,baseRefName,headRefOid,files > "$B/pr.json"
  base="$(jq -r .baseRefName "$B/pr.json")"; branch="$(jq -r .headRefName "$B/pr.json")"
  SHA="${want_sha:-$(jq -r .headRefOid "$B/pr.json")}"

  # Checkout: detached worktree from a sibling clone if one exists, else a partial clone.
  name="${REPO#*/}"; SIB=""
  for d in "$ws/$name" "$(dirname "$ws")/$name" "$ws"; do
    if [ -d "$d/.git" ] || [ -f "$d/.git" ]; then
      url="$(git -C "$d" remote get-url origin 2>/dev/null || true)"
      if printf '%s' "$url" | grep -qiE "[:/]$REPO(\.git)?$"; then SIB="$d"; break; fi
    fi
  done
  CHECKOUT="$ROOT/checkout"
  if [ -n "$SIB" ]; then
    KIND=worktree
    git -C "$SIB" fetch -q origin "pull/$N/head" "$base"
    git -C "$SIB" worktree add -q --detach "$CHECKOUT" "$SHA"
  else
    KIND=clone
    gh repo clone "$REPO" "$CHECKOUT" -- -q --filter=blob:none --no-checkout
    git -C "$CHECKOUT" fetch -q origin "pull/$N/head" "$base"
    git -C "$CHECKOUT" checkout -q --detach "$SHA"
  fi
  SHA="$(git -C "$CHECKOUT" rev-parse HEAD)"
  # Diff base: the PR's recorded base commit. For merged PRs origin/<base> already contains the head,
  # so merge-base with it would be the head itself and the diff would be empty.
  mb=""
  base_sha="$(gh api "repos/$REPO/pulls/$N" --jq .base.sha 2>/dev/null || true)"
  if [ -n "$base_sha" ]; then
    git -C "$CHECKOUT" cat-file -e "$base_sha^{commit}" 2>/dev/null || git -C "$CHECKOUT" fetch -q origin "$base_sha" 2>/dev/null || true
    git -C "$CHECKOUT" cat-file -e "$base_sha^{commit}" 2>/dev/null && mb="$(git -C "$CHECKOUT" merge-base "$base_sha" "$SHA")"
  fi
  if [ -z "$mb" ] || [ "$mb" = "$SHA" ]; then
    mb="$(git -C "$CHECKOUT" merge-base "origin/$base" "$SHA")"
  fi
  if [ "$mb" = "$SHA" ]; then
    first="$(gh api "repos/$REPO/pulls/$N/commits" --jq '.[0].sha' 2>/dev/null || true)"
    if [ -n "$first" ] && git -C "$CHECKOUT" cat-file -e "$first^{commit}" 2>/dev/null; then
      mb="$(git -C "$CHECKOUT" rev-parse "$first^")"
      echo "WARNING=head is already in $base; diffing from the parent of the PR's first commit"
    else
      die "cannot find a diff base for $REPO#$N at $SHA"
    fi
  fi
  git -C "$CHECKOUT" diff "$mb" "$SHA" > "$B/diff.patch"
  SCOPE=head; BASE_REF="$base"; MERGE_BASE="$mb"
  BASE_SHA="${base_sha:-$(git -C "$CHECKOUT" rev-parse "origin/$base^{commit}" 2>/dev/null || true)}"
  FP_JSON="$(fingerprint_json "$CHECKOUT" --rev "$SHA")"
  files="$(git -C "$CHECKOUT" diff --numstat "$mb" "$SHA" | jq -R -s '[split("\n")[] | select(length>0) | split("\t") | {path:.[2], additions:(.[0]|tonumber? // 0), deletions:(.[1]|tonumber? // 0)}]')"
  jq --argjson f "$files" --arg sha "$SHA" '.files=$f | .headRefOid=$sha' "$B/pr.json" > "$B/pr.json.tmp" && mv "$B/pr.json.tmp" "$B/pr.json"

  # Earlier argus-reviews (prior.md) and replies since the last one (replies.md).
  gh api --paginate "repos/$REPO/pulls/$N/reviews" | jq -s 'add // []' > "$ROOT/reviews.json"
  jq -r --arg m "$MARK" '[.[] | select(.body | contains($m))] | last | .body // "none"' "$ROOT/reviews.json" > "$B/prior.md"
  since="$(jq -r --arg m "$MARK" '[.[] | select(.body | contains($m))] | last | .submitted_at // ""' "$ROOT/reviews.json")"
  if [ -n "$since" ]; then
    { gh api --paginate "repos/$REPO/issues/$N/comments"; gh api --paginate "repos/$REPO/pulls/$N/comments"; } | jq -s 'add // []' |
      jq -r --arg s "$since" '[.[] | select(.created_at > $s and .user.type != "Bot")] | sort_by(.created_at)[] |
        "### \(.user.login) at \(.created_at)\(if .path then " on \(.path):\(.line // .original_line)" else "" end)\n\(.body)\n"' > "$B/replies.md"
    [ -s "$B/replies.md" ] || echo "none" > "$B/replies.md"
  else
    echo "none" > "$B/replies.md"
  fi

  # The configured reviewer's own review for --compare. Kept outside the bundle so the reviewer never sees it.
  if [ -z "${ARGUS_COMPARE_WITH:-}" ]; then
    echo "unconfigured" > "$C/reference.md"
  else
    jq -r --arg sha "$SHA" --arg who "$ARGUS_COMPARE_WITH" '
      [.[] | select(.user.login == $who)] as $r
      | (([$r[] | select(.commit_id == $sha)] | last) // ($r | last)) as $x
      | if $x then "<!-- reference: \($who) commit: \($x.commit_id) same_sha: \($x.commit_id == $sha) -->\n\($x.body)" else "none" end' \
      "$ROOT/reviews.json" > "$C/reference.md"
  fi

  REVIEW_ID="$REPO#$N:$SHA"
  keys="$(ticket_keys "$(jq -r .title "$B/pr.json")" "$branch" "$(jq -r .body "$B/pr.json")")"
fi

right_lines "$B/diff.patch" > "$ROOT/right-lines.txt"
echo "${keys:-}" > "$B/ticket_keys.txt"
echo "none" > "$B/ticket.md"
write_meta "$ROOT/meta.env" "REPO=$REPO" "N=$N" "SHA=$SHA" "CHECKOUT=$CHECKOUT" "CHECKOUT_KIND=$KIND" "SIBLING=$SIB" "REVIEW_ID=$REVIEW_ID"
FINGERPRINT="$(jq -r .overall <<<"$FP_JSON")"
# bundle.json: the machine-written facts review-assemble copies into the review record (the model never copies a digest)
jq -n --arg repo "$REPO" --arg branch "${branch:-}" --arg head "$SHA" --arg bref "${BASE_REF:-}" --arg bsha "${BASE_SHA:-}" \
  --arg mb "${MERGE_BASE:-}" --arg scope "$SCOPE" --arg rid "$REVIEW_ID" --argjson fp "$FP_JSON" '
  def nn: if . == "" then null else . end;
  {repository:$repo, branch:($branch|nn), head_sha:$head, base_ref:($bref|nn), base_sha:($bsha|nn), merge_base:($mb|nn),
   scope:$scope, review_id:$rid, fingerprint:{overall:$fp.overall, roots:$fp.roots}}' > "$B/bundle.json"

cat <<EOF
ROOT=$ROOT
BUNDLE=$B
BUNDLE_JSON=$B/bundle.json
SCOPE=$SCOPE
FINGERPRINT=$FINGERPRINT
CHECKOUT=$CHECKOUT
COMPARE=$C/reference.md
RIGHT_LINES=$ROOT/right-lines.txt
REPO=$REPO
N=$N
SHA=$SHA
SHA7=${SHA:0:7}
REVIEW_ID=$REVIEW_ID
TICKET_KEYS=${keys:-}
FILES_CHANGED=$(jq '.files | length' "$B/pr.json")
DIFF_LINES=$(wc -l < "$B/diff.patch" | tr -d ' ')
EOF
