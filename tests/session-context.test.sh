#!/bin/sh
# plugins/ergana/scripts/session-context.sh's GitHub line, with a stub gh on PATH:
#   sh tests/session-context.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
script="$here/plugins/ergana/scripts/session-context.sh"
. "$here/tests/loopback.sh"
tmp=$(mktemp -d)
stub_pid=
trap '[ -z "$stub_pid" ] || kill "$stub_pid" 2>/dev/null; rm -rf "$tmp"' EXIT
failed=0
export HOME="$tmp/home" GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t

# check <name> <stub gh body, or - for no gh> <want>
check() {
  bin="$tmp/$1"
  mkdir "$bin"
  for tool in sed head cat rm mktemp sleep kill grep git cut tr dirname sha256sum shasum perl date wc; do
    t=$(command -v "$tool") && ln -s "$t" "$bin/$tool"
  done
  [ "$2" = - ] || { printf '#!/bin/sh\n%s\n' "$2" >"$bin/gh"; chmod +x "$bin/gh"; }
  got=$(echo '{"session_id":"abc-1"}' | PATH="$bin" /bin/sh "$script" | tail -n 1)
  if [ "$got" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got $got, want $3"; failed=1; fi
}

ok='{"hosts":{"github.com":[{"state":"success","active":true,"login":"octo","scopes":"repo, project, read:org"}]}}'
check ok "echo '$ok'" 'GitHub: gh=ok login=octo'
check no-project "echo '$(echo "$ok" | sed 's/ project,//')'" 'GitHub: gh=ok_no_project login=octo'
check no-scopes "echo '$(echo "$ok" | sed 's/"scopes":"[^"]*"/"scopes":""/')'" 'GitHub: gh=unknown login=octo'
check signed-out "echo '{\"hosts\":{}}'" 'GitHub: gh=signed_out'
check failing 'exit 1' 'GitHub: gh=unknown'
check slow 'sleep 5' 'GitHub: gh=unknown'
check missing - 'GitHub: gh=missing'
# The workspace of the repository (DR-0029.D1, DR-0051.D1) and the login proposal (DR-0036.D1).
idx="$HOME/.config/ergana/workspaces"
mkdir -p "$HOME/.config/ergana"
wsbin="$tmp/wsbin"
mkdir "$wsbin"
for tool in sed head cat rm mktemp sleep kill grep git cut tr dirname sha256sum shasum perl date wc tail; do
  t=$(command -v "$tool") && ln -s "$t" "$wsbin/$tool"
done
# the real interpreter, not a version manager's shim (it needs more than this PATH)
ln -s "$(python3 -I -c 'import sys; print(sys.executable)')" "$wsbin/python3"

# ctx <repo> <LANG>: the hook's output for a session in that folder
ctx() { printf '{"session_id":"abc-1","cwd":"%s"}' "$1" | LANG=$2 PATH="$wsbin" /bin/sh "$script"; }
has() { case "$2" in *"$3"*) echo "ok   $1" ;; *) echo "FAIL $1: lacks $3"; failed=1 ;; esac; }
hasnt() { case "$2" in *"$3"*) echo "FAIL $1: holds $3"; failed=1 ;; *) echo "ok   $1" ;; esac; }
# mkrepo <name> <yes: .ergana committed | no: .ergana untracked | none>
mkrepo() {
  r="$tmp/$1"
  git init -q -b main "$r"
  if [ "$2" != none ]; then printf 'workspace = acme\n' >"$r/.ergana"; fi
  if [ "$2" = yes ]; then git -C "$r" add .ergana; fi
  git -C "$r" commit -q --allow-empty -m init
}
gitpath() { git -C "$1" rev-parse --path-format=absolute --git-path "$2"; }

printf 'app.ergana.ai acme\n' >"$idx"
mkrepo local no
has local-fr "$(ctx "$tmp/local" fr_FR.UTF-8)" 'Espace Ergana : acme (fichier .ergana local)'
has local-en "$(ctx "$tmp/local" en_US.UTF-8)" 'Ergana workspace: acme (local .ergana file)'
mkrepo committed yes
has committed-fr "$(ctx "$tmp/committed" fr_FR.UTF-8)" 'Espace Ergana : acme (fichier .ergana committé)'
has committed-en "$(ctx "$tmp/committed" C)" 'Ergana workspace: acme (committed .ergana file)'
out=$(ctx "$tmp/committed" fr_FR.UTF-8)
hasnt one-space-no-confirmation "$out" "Envoyer ce dépôt"
hasnt connected-no-proposal "$out" '/ergana:login'
mkrepo none none
printf 'app.ergana.ai acme\napp.ergana.ai other\n' >"$idx"  # two: DR-0057.D1 names only a single one
out=$(ctx "$tmp/none" fr_FR.UTF-8)
hasnt no-ergana-no-workspace-line "$out" 'Espace Ergana'
last=$(printf '%s\n' "$out" | tail -n 1)
if [ "$last" = 'GitHub: gh=missing' ]; then echo "ok   github-line-last"; else echo "FAIL github-line-last: $last"; failed=1; fi

# DR-0051.D1: 2+ workspaces and a committed .ergana: the workspace line, no confirmation question.
printf 'app.ergana.ai acme\napp.ergana.ai other\n' >"$idx"
out=$(ctx "$tmp/committed" fr_FR.UTF-8)
has two-committed-fr "$out" 'Espace Ergana : acme (fichier .ergana committé)'
hasnt two-committed-fr-no-question "$out" 'Envoyer ce dépôt'
out=$(ctx "$tmp/committed" en_US.UTF-8)
has two-committed-en "$out" 'Ergana workspace: acme (committed .ergana file)'
hasnt two-committed-en-no-question "$out" 'Send this repository'
# no token for the slug: the sign-in offer
printf 'app.ergana.ai other\napp.ergana.ai third\n' >"$idx"
out=$(ctx "$tmp/committed" en_US.UTF-8)
has two-committed-no-token-offer "$out" 'has no sign-in on this machine'
hasnt two-committed-no-token-no-question "$out" 'Send this repository'

# DR-0057.D1: no .ergana and exactly one workspace on the origin's host: it is named, no offer.
mkrepo single none
printf 'app.ergana.ai solo\napp.ergana.ai solo\nelsewhere.example other\n' >"$idx"
out=$(ctx "$tmp/single" fr_FR.UTF-8)
has one-workspace-fr "$out" 'Espace Ergana : solo (seul espace connecté sur cette machine)'
hasnt one-workspace-fr-no-offer "$out" 'Se connecter à Ergana ?'
out=$(ctx "$tmp/single" en_US.UTF-8)
has one-workspace-en "$out" 'Ergana workspace: solo (only workspace signed in on this machine)'
hasnt one-workspace-en-no-offer "$out" 'Sign in to Ergana?'
printf 'app.ergana.ai solo\napp.ergana.ai duo\n' >"$idx"
out=$(ctx "$tmp/single" fr_FR.UTF-8)
has two-workspaces "$out" 'Se connecter à Ergana ?'
hasnt two-workspaces-no-naming "$out" 'seul espace'

# DR-0036.D1 / DR-0041.D1: /ergana:login is offered for a .ergana without token, or with no .ergana in a git repository, unless "Plus tard" was chosen for this repository.
rm -f "$idx"
mkrepo notoken no
out=$(ctx "$tmp/notoken" fr_FR.UTF-8)
has offer-ergana-no-token "$out" '/ergana:login'
has offer-ergana-no-token-later "$out" 'Plus tard'
has offer-ergana-no-token-slug "$out" 'acme'
printf 'app.ergana.ai other\n' >"$idx"
has offer-ergana-other-token "$(ctx "$tmp/notoken" fr_FR.UTF-8)" '/ergana:login'
mkrepo bare none
rm -f "$idx"
out=$(ctx "$tmp/bare" fr_FR.UTF-8)
has offer-bare-empty "$out" 'Se connecter à Ergana ?'
has offer-bare-empty-go "$out" '"Se connecter" first'
has offer-bare-empty-later "$out" '"Plus tard" second'
has offer-bare-empty-login "$out" '/ergana:login skill with no argument'
has offer-bare-marker "$out" '/ergana:login skill with the argument --later'
out=$(ctx "$tmp/bare" en_US.UTF-8)
has offer-bare-en "$out" 'Sign in to Ergana?'
has offer-bare-en-go "$out" '"Sign in" first'
has offer-bare-en-later "$out" '"Later" second'
printf 'app.ergana.ai other\napp.ergana.ai third\n' >"$idx"
out=$(ctx "$tmp/bare" fr_FR.UTF-8)
has offer-bare-ws "$out" 'Se connecter à Ergana ?'
hasnt offer-bare-ws-slug "$out" '"other"'
mkdir "$tmp/nogit"
hasnt offer-outside-git "$(ctx "$tmp/nogit" fr_FR.UTF-8)" '/ergana:login'
printf 'app.ergana.ai other\n' >"$idx"
for n in bare notoken; do
  mkdir -p "$(dirname "$(gitpath "$tmp/$n" info/ergana-later)")"
  : >"$(gitpath "$tmp/$n" info/ergana-later)"
done
hasnt later-bare "$(ctx "$tmp/bare" fr_FR.UTF-8)" '/ergana:login'
hasnt later-ergana "$(ctx "$tmp/notoken" fr_FR.UTF-8)" '/ergana:login'
has later-still-names-workspace "$(ctx "$tmp/notoken" fr_FR.UTF-8)" 'Espace Ergana : acme'

# A .ergana this machine is not signed in to (0.21.5): one line the person sees (systemMessage), with the context
# lines as additionalContext, until "Later" is chosen there. Signed in, or no .ergana: plain lines.
# msg <output>: the systemMessage, or nothing when the output is not that JSON
msg() { printf '%s' "$1" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["systemMessage"]); assert "GitHub: gh=" in d["hookSpecificOutput"]["additionalContext"]' 2>/dev/null; }
en_notice='Ergana › This repository uses the Ergana workspace acme, which is not signed in on this machine. Run /ergana:login to turn on its rules.'
fr_notice="Ergana › Ce dépôt utilise l'espace Ergana acme, qui n'est pas connecté sur cette machine. Lancer /ergana:login pour activer ses règles."
expect_msg() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; failed=1; fi; }
mkrepo signedout yes
expect_msg not-signed-in-en "$(msg "$(ctx "$tmp/signedout" en_US.UTF-8)")" "$en_notice"
expect_msg not-signed-in-fr "$(msg "$(ctx "$tmp/signedout" fr_FR.UTF-8)")" "$fr_notice"
has not-signed-in-offer "$(ctx "$tmp/signedout" en_US.UTF-8)" 'has no sign-in on this machine'
hasnt not-signed-in-after-later "$(ctx "$tmp/notoken" en_US.UTF-8)" 'systemMessage'
printf 'app.ergana.ai acme\n' >"$idx"
out=$(ctx "$tmp/signedout" en_US.UTF-8)
hasnt signed-in-no-notice "$out" 'systemMessage'
hasnt signed-in-no-notice-line "$out" 'not signed in'
hasnt no-ergana-no-notice "$(ctx "$tmp/bare" en_US.UTF-8)" 'systemMessage'

# The relay key (inbox/<session>.key): 43 base64url characters, mode 0600, made once and kept, one per
# session, and the output never shows it. The full PATH: the key needs base64 and od-free tools.
kd="$tmp/keydata"
# With a data folder, impeccable.py's refresh starts too: ERGANA_AUTH_TEST=1, so it never asks production. So does the
# plugin's own update, turned off here: it would update this machine's plugin.
keyrun() { printf '{"session_id":"%s"}' "$1" | ERGANA_AUTH_TEST=1 DISABLE_UPDATES=1 CLAUDE_PLUGIN_DATA="$kd" /bin/sh "$script"; }
kout=$(keyrun abc-1)
k1=$(cat "$kd/inbox/abc-1.key" 2>/dev/null)
if printf '%s' "$k1" | LC_ALL=C grep -Eq '^[A-Za-z0-9_-]{43}$'; then echo "ok   key-43-base64url"; else echo "FAIL key-43-base64url: '$k1'"; failed=1; fi
mode=$(ls -l "$kd/inbox/abc-1.key" | cut -c1-10)
if [ "$mode" = '-rw-------' ]; then echo "ok   key-mode-0600"; else echo "FAIL key-mode-0600: $mode"; failed=1; fi
keyrun abc-1 >/dev/null
if [ "$(cat "$kd/inbox/abc-1.key")" = "$k1" ]; then echo "ok   key-stable"; else echo "FAIL key-stable"; failed=1; fi
keyrun abc-2 >/dev/null
if [ -s "$kd/inbox/abc-2.key" ] && [ "$(cat "$kd/inbox/abc-2.key")" != "$k1" ]; then echo "ok   key-per-session"; else echo "FAIL key-per-session"; failed=1; fi
hasnt key-not-printed "$kout" "$k1"
printf 'bad\n' >"$kd/inbox/abc-3.key"
keyrun abc-3 >/dev/null
if LC_ALL=C grep -Eq '^[A-Za-z0-9_-]{43}$' "$kd/inbox/abc-3.key"; then echo "ok   key-malformed-replaced"; else echo "FAIL key-malformed-replaced"; failed=1; fi

# The count of the repository's checks (report_repo_setup) goes with the rule packs' probe, and at most one offer is
# printed, the packs' first. A stub Ergana answers: $stub/packs, the rule packs on (a JSON list); $stub/slow, the
# tools it sleeps on; a file $stub/old, a server that does not know report_repo_setup; $stub/news, what
# plugin_settings says of product news, and $stub/ideation, of Ideation jobs (no file: an older server); $stub/refused,
# the tools it answers with an error.
export XDG_DATA_HOME="$tmp/xdg"  # where the demo video tool would be: never this machine's own
stub="$tmp/stub"
mkdir -p "$stub" "$tmp/nogh"
printf '#!/bin/sh\nexit 1\n' >"$tmp/nogh/gh"
chmod +x "$tmp/nogh/gh"
cat >"$stub/server.py" <<'PY'
import json, os, sys, time
from http.server import BaseHTTPRequestHandler

folder = sys.argv[1]
sys.path.insert(0, sys.argv[2])
import loopback


def read(name):
    try:
        with open(os.path.join(folder, name)) as f:
            return f.read().strip()
    except OSError:
        return ""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        call = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["params"]
        name, given = call["name"], call.get("arguments", {})
        with open(os.path.join(folder, "calls"), "a") as f:
            f.write(json.dumps(call, sort_keys=True) + "\n")
        if name in read("slow").split():
            time.sleep(30)
        answer, error = {}, False
        if name == "plugin_settings":
            answer = {"rule_packs": json.loads(read("packs") or "[]")}
            if read("news"):
                answer["news"] = json.loads(read("news"))
            if read("ideation"):
                answer["ideation"] = json.loads(read("ideation"))
        elif name == "report_pack_tools":
            answer = {"pack_install": "PACK OFFER"}
        elif name == "report_repo_setup":
            if os.path.exists(os.path.join(folder, "old")):
                answer, error = "Unknown tool", True
            else:
                answer = {"stored": True, "offer": given["checks"] == 0}
                if given["checks"] == 0:
                    answer["repo_checks"] = "SETUP OFFER"
        error = error or name in read("refused").split()
        text = answer if isinstance(answer, str) else json.dumps(answer)
        body = json.dumps({"jsonrpc": "2.0", "id": 1,
                           "result": {"isError": error, "content": [{"type": "text", "text": text}]}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


loopback.serve(H, os.path.join(folder, "port"))
PY
python3 -IB "$stub/server.py" "$stub" "$here/tests" &
stub_pid=$!
loopback_wait "$stub/port" "$stub_pid" || exit 1
secrets="$HOME/.config/ergana/127.0.0.1_$port"
mkdir -p "$secrets"
printf '{"access":"T","refresh":"R","expires_at":%s,"origin":"http://127.0.0.1:%s"}' "$(($(date +%s) + 3600))" "$port" >"$secrets/acme"

# published <name> <.ergana>: a repository whose default branch holds it, with a GitHub origin
published() {
  r="$tmp/$1"
  git init -q -b main "$r"
  printf '%b' "$2" >"$r/.ergana"
  git -C "$r" add .ergana
  git -C "$r" commit -q -m init
  git -C "$r" remote add origin https://github.com/acme/widgets.git
  git -C "$r" update-ref refs/remotes/origin/main HEAD
  git -C "$r" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
}
published nolist 'workspace = acme\n'
published listed 'workspace = acme\ncheck.lint = ruff check {files}\ncheck.lint.files = **/*.py\n'

# started <repo>: the hook's output against the stub; the calls it received are in $stub/calls
started() {
  : >"$stub/calls"
  printf '{"session_id":"abc-1","cwd":"%s","source":"%s"}' "$tmp/$1" "${2:-startup}" |
    ERGANA_AUTH_TEST=1 ERGANA_AUTH_KEYCHAIN=0 ERGANA_ORIGIN="http://127.0.0.1:$port" LANG=C \
      PATH="$tmp/nogh:$PATH" DISABLE_UPDATES=1 /bin/sh "$script"
}
calls() { cat "$stub/calls"; }

pack='[{"pack":"acme-pack","applies_to":{"file":"package.json"},"detect":{"file":"package.json","json_has_any":["a"]}}]'
printf '[]' >"$stub/packs"
out=$(started nolist)
has setup-offer "$out" 'SETUP OFFER'
hasnt setup-offer-no-pack "$out" 'PACK OFFER'
sent=$(calls | grep report_repo_setup)
has setup-sends-zero "$sent" '"checks": 0'
has setup-sends-commit "$sent" "\"commit\": \"$(git -C "$tmp/nolist" rev-parse HEAD)\""
has setup-sends-date "$sent" "\"committed_at\": \"$(git -C "$tmp/nolist" log -1 --format=%cI)\""
has setup-sends-repo "$sent" '"repo": "https://github.com/acme/widgets.git"'
hasnt setup-sends-no-path "$sent" "$tmp"
out=$(started listed)
hasnt listed-shows-nothing "$out" 'SETUP OFFER'
has listed-sends-one "$(calls)" '"checks": 1'

printf '%s' "$pack" >"$stub/packs"
out=$(started nolist)
has both-offers-pack "$out" 'PACK OFFER'
hasnt both-offers-one-only "$out" 'SETUP OFFER'
has both-offers-answered "$(calls)" report_repo_setup
has both-offers-answered-pack "$(calls)" report_pack_tools
out=$(started listed)
has listed-with-pack "$out" 'PACK OFFER'

printf '[]' >"$stub/packs"
: >"$stub/old"
out=$(started nolist)
hasnt older-server-silent "$out" 'Unknown tool'
hasnt older-server-no-offer "$out" 'SETUP OFFER'
rm "$stub/old"
has newer-server-again "$(started nolist)" 'SETUP OFFER'

# A server that sleeps on both calls, with a pack on: both end at the probe's 5 s.
printf '%s' "$pack" >"$stub/packs"
printf 'report_pack_tools report_repo_setup' >"$stub/slow"
begun=$(date +%s)
out=$(started nolist)
took=$(($(date +%s) - begun))
if [ "$took" -le 8 ]; then echo "ok   slow-server-ends ($took s)"; else echo "FAIL slow-server-ends: $took s"; failed=1; fi
has slow-server-context "$out" 'GitHub: gh='
hasnt slow-server-no-offer "$out" 'OFFER'
has slow-server-asked-packs "$(calls)" report_pack_tools
has slow-server-asked-setup "$(calls)" report_repo_setup
rm "$stub/slow"

# The person's waiting Ideation jobs (#57), from the packs probe's own plugin_settings call: one line, whatever offer is due.
jobs='Ideation job'
two="Ergana: 2 Ideation jobs wait for this person. When the person's current work allows, call Ergana's take_idea_job: it gives the instructions."
one="Ergana: 1 Ideation job waits for this person. When the person's current work allows, call Ergana's take_idea_job: it gives the instructions."
printf '[]' >"$stub/packs"
hasnt jobs-older-server "$(started listed)" "$jobs"
printf '{"jobs_waiting": 2}' >"$stub/ideation"
out=$(started listed)
expect_msg jobs-two "$(printf '%s\n' "$out" | grep "$jobs")" "$two"
expect_msg jobs-github-line-last "$(printf '%s\n' "$out" | tail -n 1 | cut -c1-10)" 'GitHub: gh'
expect_msg jobs-one-call "$(calls | grep -c plugin_settings)" 1
out=$(started nolist)
has jobs-with-setup-offer "$out" "$two"
has jobs-keep-setup-offer "$out" 'SETUP OFFER'
printf '%s' "$pack" >"$stub/packs"
out=$(started nolist)
has jobs-with-pack-offer "$out" "$two"
has jobs-keep-pack-offer "$out" 'PACK OFFER'
hasnt jobs-still-one-offer "$out" 'SETUP OFFER'
printf 'report_pack_tools' >"$stub/slow"
has jobs-with-slow-offer "$(started listed)" "$two"
printf '[]' >"$stub/packs"
printf 'plugin_settings' >"$stub/slow"
begun=$(date +%s)
out=$(started listed)
took=$(($(date +%s) - begun))
hasnt jobs-timeout "$out" "$jobs"
if [ "$took" -le 8 ]; then echo "ok   jobs-timeout-ends ($took s)"; else echo "FAIL jobs-timeout-ends: $took s"; failed=1; fi
rm "$stub/slow"
printf 'plugin_settings' >"$stub/refused"
hasnt jobs-error "$(started listed)" "$jobs"
rm "$stub/refused"
published jobs-signed-out 'workspace = nobody\n'
hasnt jobs-no-sign-in "$(started jobs-signed-out)" "$jobs"
hasnt jobs-no-sign-in-no-call "$(calls)" plugin_settings
hasnt jobs-not-linked "$(started bare)" "$jobs"
hasnt jobs-not-linked-no-call "$(calls)" plugin_settings
printf '{"jobs_waiting": 1}' >"$stub/ideation"
expect_msg jobs-one "$(started listed | grep "$jobs")" "$one"
for v in '{"jobs_waiting": 0}' '{"jobs_waiting": -1}' '{"jobs_waiting": true}' '{"jobs_waiting": "2"}' '{"jobs_waiting": 2.0}' '{"jobs_waiting": null}' '{}' '[2]'; do
  printf '%s' "$v" >"$stub/ideation"
  hasnt "jobs-none $v" "$(started listed)" "$jobs"
done
rm "$stub/ideation"

# The demo video tool's offer (demo-video.py): with news.video_offer and no tool, one question, when neither other
# offer is due; in a git checkout, until "Later" there.
offer='its video tool is not installed'
printf '[]' >"$stub/packs"
hasnt video-setting-absent "$(started listed)" "$offer"
printf '{"video_offer": false}' >"$stub/news"
hasnt video-setting-off "$(started listed)" "$offer"
printf '{"video_offer": true}' >"$stub/news"
out=$(started listed)
has video-offer-no-pack "$out" "$offer"
count=$(printf '%s\n' "$out" | grep -c "$offer")
if [ "$count" = 1 ]; then echo "ok   video-offer-once"; else echo "FAIL video-offer-once: $count"; failed=1; fi
has video-offer-question "$out" 'from pypi.org, releases.astral.sh and cdn.playwright.dev.'
has video-offer-labels "$out" '"Download now" first and "Later" second'
has video-offer-github-line "$out" 'GitHub: gh='
hasnt video-not-at-compaction "$(started listed compact)" "$offer"
hasnt video-not-at-resume "$(started listed resume)" "$offer"
has video-after-clear "$(started listed clear)" "$offer"
out=$(started nolist)
has video-after-setup-offer "$out" 'SETUP OFFER'
hasnt video-not-with-setup-offer "$out" "$offer"
printf '%s' "$pack" >"$stub/packs"
out=$(started listed)
has video-after-pack-offer "$out" 'PACK OFFER'
hasnt video-not-with-pack-offer "$out" "$offer"
printf '[]' >"$stub/packs"
mkdir "$tmp/plain"
hasnt video-outside-git "$(started plain)" "$offer"

tool="$XDG_DATA_HOME/ergana/demo-video/$(python3 -I -c 'import hashlib, sys
print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest()[:12])' "$here/plugins/ergana/scripts/demo-video/requirements.txt")"
mkdir -p "$tool/bin"
: >"$tool/bin/python"
hasnt video-tool-installed "$(started listed)" "$offer"
rm -rf "$tool"

published other 'workspace = acme\ncheck.lint = ruff check {files}\ncheck.lint.files = **/*.py\n'
git -C "$tmp/listed" worktree add -q "$tmp/linked" -b linked
has video-before-later "$(started linked)" "$offer"
(cd "$tmp/listed" && python3 -I "$here/plugins/ergana/scripts/demo-video/demo-video.py" later >/dev/null)
hasnt video-after-later "$(started listed)" "$offer"
hasnt video-after-later-worktree "$(started linked)" "$offer"
has video-later-elsewhere "$(started other)" "$offer"

# The start's fingerprint is kept for the session's life: resumed after 30 days, its work since is not its start (server#3737)
aged="$tmp/aged" && mkdir -p "$aged/start"
for id in abc-1 other; do echo first >"$aged/start/$id" && touch -t 202001010000 "$aged/start/$id"; done
CLAUDE_PLUGIN_DATA=$aged started listed resume >/dev/null
[ "$(cat "$aged/start/abc-1")" = first ] && echo "ok   start-kept-at-an-old-resume" || { echo "FAIL start-kept-at-an-old-resume"; failed=1; }
[ ! -e "$aged/start/other" ] && echo "ok   other-old-starts-removed" || { echo "FAIL other-old-starts-removed"; failed=1; }
# gone all the same (another session's start removed it), it is not written from what the session did since
start_is() { if [ -e "$aged/start/abc-1" ]; then got=kept; else got=none; fi; [ $got = "$2" ] && echo "ok   $1" || { echo "FAIL $1: $got"; failed=1; }; }
mkdir -p "$aged/own" && echo complete >"$aged/own/abc-1"
for source in resume compact; do
  rm -f "$aged/start/abc-1" && CLAUDE_PLUGIN_DATA=$aged started listed "$source" >/dev/null
  start_is "no-late-start-at-$source" none
done
CLAUDE_PLUGIN_DATA=$aged started listed startup >/dev/null
start_is a-start-is-kept-at-startup kept
rm "$aged/start/abc-1" "$aged/own/abc-1" && CLAUDE_PLUGIN_DATA=$aged started listed resume >/dev/null
start_is a-session-with-no-record-keeps-one-at-resume kept
exit $failed
