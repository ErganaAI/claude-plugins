#!/bin/sh
# Ergana's own tools, called by an agent, carry what code knows rather than what the agent typed:
# - before_edit, session_state, session_agent, subagent_stop, report_pack_checks, report_pack_tools, answer_pack_install,
#   report_repo_checks, report_repo_setup and report_session_tokens are for the plugin's hooks only (a
#   hook's own call does not pass through PreToolUse), so an agent's direct call is denied;
# - report_step, next_step, record_step, report, open_change, report_change and abandon_change called inside
#   a subagent carry that subagent's agent_id (the hook's own field), whatever the agent typed, so
#   the step or the change's event is the subagent's (the Sessions page folds a subagent and the
#   plan it drives, even when it edits another repository or only through Bash), and a subagent
#   driving a change is served the execute step it can run; the main conversation's carry none;
# - check_done also carries its checkout's branch and origin (credentials dropped), plain values only,
#   and, for an Ergana that takes them, the checkouts this session's own calls changed (own-work.py);
# - check_done is the Stop hook's, and the main agent's after a refused stop: the agent's call
#   carries the repository's fingerprint (fingerprint.sh) and the one the session started with
#   (session-context.sh), computed here; the server lets the next stop through when the
#   repository is as its last check of that fingerprint, if it passed, or its start, left it;
# - begin_check and record_check are for the ergana:check subagent only; each keeps the fingerprint
#   it carries (sent/<session>.<checkout>.<tool>) for cleared.sh, and record_check is denied when
#   the repository moved since begin_check; check_done also says whether the repository has an origin remote;
# - begin_check and record_check judge the checkout the last refused check_done named, when it is another one that this
#   session's own record lists as changed (due-checkout.sh), else the folder the agent stands in;
# - cwd, the agent's own working folder, is removed from every call (the hook's own cwd, read from the
#   hook input, stays here): the server never receives a local path from an agent's call, except what
#   this script cannot read, which passes untouched and which the server then reduces;
# - session_id is this session's, from the hook input, whatever the agent typed, and it is added when the agent left
#   it out of a tool that requires one (requires_session below, from the server's inputs): the server would refuse
#   the call. A tool that is not listed gets none, as the server refuses a field a tool does not take;
# - every call with this session's id creates the session's relay key (inbox/<session>.key,
#   relay-key.sh) when it is missing, so a session that started before the key existed gets one on
#   its next Ergana tool call; no call carries it (relay-register.sh gives it to Ergana, 0.25.5): auto
#   mode would refuse the changed call and quote the key into the conversation;
# - a call with nothing to change gets no answer at all, so auto mode's review of it stands (0.25.5);
# - record_check's base_sha and diff_sha256 are computed here: the base is
#   `git merge-base HEAD origin/HEAD` (else HEAD), the hash the repository's fingerprint, so a
#   stop's fingerprint equals its check's when nothing changed;
# - the two check tools' input is finally built by check-input.py (0.22.0), from known fields only:
#   begin_check prepares the change's files (check-prepare.py) and is denied, with the reason, when
#   that fails; both carry the files, the left-out list and the suppression lines the plugin
#   prepared, the check's id and (begin_check) the agent's id, whatever the agent typed; a
#   record_check with verdicts must carry the nonce of the code the judge was handed
#   (check-work.py); an input past 240,000 bytes is denied.
# - begin_simulation and record_simulation (0.46.0) are for the ergana:simulate subagent only; simulation-input.py
#   builds their whole input: the subagent's own id and type and, for record_simulation, what it used, whatever the
#   agent typed. They come back approved for the same reason as the three below;
# - begin_review and record_review are for the ergana:reviewer subagent only, in the same way: review-input.py builds
#   their whole input, the digests of the change's files and the proof of the code handed over included;
# - check_done, begin_check and record_check also come back approved (permissionDecision "allow", 0.25.1),
#   once every refusal above has passed: Claude Code's auto mode refuses a call whose input a hook changed
#   after its review, so the done gate could never be passed there. Only these three, as an approval skips the
#   person's permission prompt; the person's own deny rules still hold.
# The changed input goes back as updatedInput, which replaces the tool's whole input, so the
# input is rewritten as text: no jq. A key matched only after `{` or `,` cannot sit inside a JSON
# string (a quote there is escaped). The hook's own fields are read with the tool's input cut
# out, so the tool's input cannot pose as them. Input this script cannot read passes untouched,
# except on check_done and the two check tools, which are denied rather than sent with the
# agent's values.
input=$(cat)
deny() {
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$1"
  exit 0
}
# A tool of a Claude.ai connector whose name holds Ergana (its own entry in hooks.json, 0.25.7, every tool since
# 0.48.0, which passes `connector`): a connector is signed in to the workspace chosen in Claude.ai, not the one this
# repository names, and nothing here prepares its call, so what it records is tied to no session, and the session's
# change, steps and check would be split between two servers. The plugin's own server stays beside it (its address
# carries ?client=plugin, so Claude Code does not drop it as a duplicate). Refused before the input is taken apart,
# which takes longer than the hook has on a very large call. In Claude Code on the web, where the plugin's sign-in
# cannot come back from the browser, only the tools of a session's change, steps and check are refused, as before.
if [ "${1:-}" = connector ]; then
  copy=$(printf '%s' "$input" | grep -Eo '"tool_name":"mcp__claude_ai_[A-Za-z0-9_-]+"' | head -n 1 |
    sed -E 's/^"tool_name":"mcp__(.*)__([A-Za-z0-9_-]+)"$/\1 \2/')
  if [ "${CLAUDE_CODE_REMOTE:-}" = true ]; then
    case ${copy#* } in
      before_edit | session_state | session_agent | subagent_stop | report_pack_checks | report_pack_tools | answer_pack_install | report_repo_checks | report_repo_setup | answer_repo_checks | report_session_tokens | session_process | check_done | begin_check | record_check | begin_simulation | record_simulation | begin_review | record_review | report_step | next_step | record_step | report | open_change | report_change | abandon_change | get_messages) ;;
      *) exit 0 ;;
    esac
  fi
  deny "Call mcp__plugin_ergana_ergana__${copy#* } instead: mcp__${copy%% *}__${copy#* } is a Claude.ai connector's copy of Ergana's tool, which goes to the workspace that connector is signed in to, without what Ergana's plugin adds to the call. If the plugin's tool says the server is not connected, tell the developer to run /ergana:login inside the repository. If no mcp__plugin_ergana_ergana__ tool exists in this session, Claude Code dropped the plugin's own server beside that connector: tell the developer to run /reload-plugins, or to turn the connector off for Claude Code. If the connector is another service's, tell the developer to give it a name without Ergana in Claude.ai."
fi
# The tool's input: the object after "tool_input", its braces counted outside strings; and the
# hook input without it (`outer`), where the hook's own fields are read.
split=$(printf '%s' "$input" | awk '{
  start = index($0, ",\"tool_input\":{")
  if (!start) exit
  s = substr($0, start + 14); depth = 0; quoted = 0; top = ""; from = 1
  for (i = 1; i <= length(s); i++) {
    c = substr(s, i, 1)
    if (quoted) { if (c == "\\") i++; else if (c == "\"") quoted = 0; continue }
    if (c == "\"") quoted = 1
    else if (c == "{" || c == "[") { if (++depth == 2) top = top substr(s, from, i - from) "{" }
    else if (c == "}" || c == "]") {
      if (--depth == 1) from = i
      if (depth) continue
      print substr(s, 1, i); print substr($0, 1, start + 13) "{}" substr(s, i + 1); print top substr(s, from, i - from + 1); exit
    }
  }
}')
args=$(printf '%s\n' "$split" | sed -n 1p)
outer=$(printf '%s\n' "$split" | sed -n 2p)
# The input's own keys, what its objects and lists hold left out.
top=$(printf '%s\n' "$split" | sed -n 3p)
[ -n "$outer" ] || outer=$input
tool=$(printf '%s' "$outer" | sed -n 's/.*[{,]"tool_name":"mcp__plugin_ergana_ergana__\([a-z_]*\)".*/\1/p')
case $tool in
  before_edit | session_state | session_agent | subagent_stop | report_pack_checks | report_pack_tools | answer_pack_install | report_repo_checks | report_repo_setup | report_session_tokens | session_process)
    deny "Ergana's $tool is called by Ergana's hooks only, never directly." ;;
  check_done)
    printf '%s' "$outer" | grep -Eq '[{,]"agent_type":"[^"]' &&
      deny "Ergana's check_done is for the main conversation only." ;;
  begin_check | record_check)
    printf '%s' "$outer" | grep -Eq '[{,]"agent_type":"ergana:check"' ||
      deny "Ergana's $tool is for the ergana:check subagent only: when Ergana refuses the stop, run that subagent as its instructions say." ;;
  begin_simulation | record_simulation)
    printf '%s' "$outer" | grep -Eq '[{,]"agent_type":"ergana:simulate"' ||
      deny "Ergana's $tool is for the ergana:simulate subagent only: when Ergana says a simulation waits, launch that subagent as its message says."
    command -v python3 >/dev/null 2>&1 || deny "Ergana's simulation needs python3 on this machine."
    printf '%s' "$input" | python3 -I "$(dirname "$0")/simulation-input.py" "$tool" ||
      deny "Ergana's plugin could not build this simulation call. Try again."
    exit 0 ;;
  begin_review | record_review)
    printf '%s' "$outer" | grep -Eq '[{,]"agent_type":"ergana:reviewer"' ||
      deny "Ergana's $tool is for the ergana:reviewer subagent only: start that subagent as Ergana's review instructions say."
    command -v python3 >/dev/null 2>&1 || deny "Ergana's review needs python3 on this machine."
    printf '%s' "$input" | python3 -I "$(dirname "$0")/review-input.py" "$tool" ||
      deny "Ergana's plugin could not build this review call. Try again."
    exit 0 ;;
esac
# A check tool is never sent with the agent's own values.
fail() {
  case $tool in
    check_done) deny "Ergana could not read this call: $1. Run the ergana:check subagent instead." ;;
    begin_check | record_check) deny "Ergana could not read this call: $1. Try again." ;;
  esac
  exit 0
}

session=$(printf '%s' "$outer" | sed -n 's/^{"session_id":"\([A-Za-z0-9_-]*\)".*/\1/p')
[ -n "$session" ] && [ -n "$args" ] || fail "no session id"
here=$(cd "$(dirname "$0")" && pwd)
# The session's relay key, made when missing on any Ergana tool call; silent, never printed.
. "$here/relay-key.sh"
relay_key "$session"
# Every key this script sets or drops is removed, then the ones it sets are written first.
strip() {
  sed -E 's/,"'"$1"'":("([^"\\]|\\.)*"|null|true|false)//; s/^\{"'"$1"'":("([^"\\]|\\.)*"|null|true|false),?/{/'
}
# The tools whose input requires a session_id (the hook-only ones aside, denied above): one the agent left out is
# added. A tool a later server adds is refused by the server until it is listed here, and the agent can type it.
requires_session='
abandon_change add_idea_evidence add_plan_source adjust_rule_pack_item answer_join_request
answer_repo_checks approve_idea_pack
ask_idea_diligence ask_person billing_link choose_rubric_template compare_decisions confirm_pack_false_alarm
decide_rubric_proposal decide_strategy_item decline_repo_tracking define_metric disconnect_integration
dismiss_rescore draft_release_notes edit_decision edit_release_notes export_idea fail_idea_job file_change
find_ideas find_widgets finish_ideation get_aha_settings get_answer get_areas get_attachment get_billing
get_change get_check_health get_dashboards get_github_accounts get_idea get_ideation_run get_integrations
get_join_requests get_map get_messages get_objectives get_onboarding get_projects get_release_notes get_roadmap
get_rubric get_seats get_sessions get_statistics get_strategy get_task get_teams group_decisions hand_over
ideation_todo import_aha_ideas invite_person kill_prediction list_areas list_changes list_decision_exceptions
list_decisions list_export_repositories list_ideation_runs list_people list_roles list_sessions mark_criterion
mark_thread_done merge_idea message_session next_step open_change open_issue park_change pin_strategy_source
plugin_settings propose_run_idea publish_release_notes publish_widget raise_path read_inbox read_slack
record_decision record_demo record_finding record_idea record_issue record_metric_reading
record_pattern_exception record_people_item record_plan record_signal record_step remove_dashboard
remove_plan_source remove_widget repo_tracking_guide report report_change report_idea_job report_people_item
report_run report_step report_strategy rescore_ideas resend_invitation review_guide
review_idea save_dashboard search_slack send_widget_figures set_aha_ideation set_aha_mapping set_area
set_area_epic set_area_paths set_cover set_domain_join set_github_account set_idea_prediction set_impeccable
set_map set_metric_source set_objective set_person_access set_person_roles set_project set_role
set_rubric_weights set_scope set_team set_team_member set_team_scopes set_theme set_theme_holder
settle_failed_criterion settle_finding snooze start_idea_pack start_ideation stop_ideation take_idea_job
take_steward_findings unmerge_idea upload_attachment vote_idea withdraw_amendment withdraw_decision
withdraw_decision_exception'
wants_session() {
  case " $(printf '%s' "$requires_session" | tr '\n' ' ') " in *" $tool "*) [ -n "$tool" ] ;; *) return 1 ;; esac
}
# A tool that takes no session_id gets none (its schema would refuse the extra field): only its cwd
# goes, and a call without one is left alone.
case $tool in
  check_done | begin_check | record_check) ;;
  *)
    if ! printf '%s' "$top" | grep -Eq '[{,]"session_id":' && ! wants_session; then
      printf '%s' "$args" | grep -Eq '[{,]"cwd":' || exit 0
      new=$(printf '%s' "$args" | strip cwd | sed 's/,}$/}/')
      printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":%s}}\n' "$new"
      exit 0
    fi ;;
esac
# A nested session_id is the agent's own data, never dropped for want of the call's.
if printf '%s' "$top" | grep -Eq '[{,]"session_id":'; then
  new=$(printf '%s' "$args" | strip session_id | strip cwd)
else
  new=$(printf '%s' "$args" | strip cwd)
fi
# check_done comes back approved, so nothing the agent typed goes with it.
[ "$tool" != check_done ] || new='{}'
# Nothing to change: this session's id once, no working folder, no key, and the agent_id the hook gives (none in
# the main conversation). A nested key of these names only makes the call go through the rewriting below.
typed() { printf '%s' "$top" | grep -Eo "[{,]\"$1\":(\"([^\"\\\\]|\\\\.)*\")?" | sed 's/^.//'; }
untouched() {
  case $tool in check_done | begin_check | record_check) return 1 ;; esac
  [ "$(typed session_id)" = "\"session_id\":\"$session\"" ] && [ -z "$(typed cwd)" ] || return 1
  case $tool in
    report_step | get_messages) [ -z "$(typed relay_key)" ] || return 1 ;;
  esac
  case $tool in
    report_step | next_step | record_step | report | open_change | report_change | abandon_change)
      agent=$(printf '%s' "$outer" | sed -n 's/.*[{,]"agent_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
      [ "$(typed agent_id)" = "${agent:+\"agent_id\":\"$agent\"}" ] || return 1 ;;
  esac
}
untouched && exit 0
hex64() { printf '%s' "$1" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$'; }
cwd=$(printf '%s' "$outer" | sed -n 's/.*[{,]"cwd":"\([^"\\]*\)".*/\1/p')
# The check judges the checkout Ergana named, when it is another one this session changed (server#4150).
# A check records on the checkout it began on, whatever check_done named since.
case $tool in begin_check | record_check)
  judge=$(printf '%s' "$outer" | sed -n 's/.*[{,]"agent_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
  [ "$tool" = begin_check ] && mode=begin || mode=of
  [ -z "$cwd" ] || cwd=$("$here/due-checkout.sh" "$mode" "$session" "$cwd" "$judge")
  ;;
esac
if [ "$tool" = record_check ] || [ "$tool" = check_done ]; then
  [ -n "$cwd" ] && cd "$cwd" 2>/dev/null || fail "no working folder"
fi
# The fingerprint this call carries is kept per checkout (sent/<session>.<checkout>.<tool>, the
# key fingerprint.sh --key gives): cleared.sh turns it into that checkout's cleared fingerprint
# when the server answers through:true, and record_check compares it with the one begin_check
# sent. Per checkout, as one session's agents can run checks in several at once (worktrees nested
# in its own, 2 Dec 2026), and one's never stands for another's. Read from the current folder.
kept() {
  checkout=$("$here/fingerprint.sh" --key .) && [ -n "$checkout" ] &&
    printf '%s/sent/%s.%s.%s' "${CLAUDE_PLUGIN_DATA:-/nonexistent}" "$session" "$checkout" "$1"
}
sent() {
  [ -n "${CLAUDE_PLUGIN_DATA:-}" ] && file=$(kept "$tool") &&
    mkdir -p "$CLAUDE_PLUGIN_DATA/sent" 2>/dev/null && printf '%s\n' "$1" >"$file"
}
sum=
if [ "$tool" = begin_check ]; then
  if [ -n "$cwd" ] && cd "$cwd" 2>/dev/null; then
    sum=$("$here/fingerprint.sh" .) && hex64 "$sum" && sent "$sum"
  fi
fi
if [ "$tool" = record_check ]; then
  base=$(git merge-base HEAD origin/HEAD 2>/dev/null || git rev-parse HEAD 2>/dev/null) ||
    fail "no git repository"
  sum=$("$here/fingerprint.sh" .) && hex64 "$sum" || fail "no diff hash"
  begun=$(cat "$(kept begin_check)" 2>/dev/null)
  [ -z "$begun" ] || [ "$begun" = "$sum" ] ||
    deny "The repository changed while the check ran: call begin_check again and judge the new diff."
  sent "$sum"
  new=$(printf '%s' "$new" | strip diff_sha256 | strip base_sha)
  new=$(printf '%s' "$new" | sed 's/^{/{"diff_sha256":"'"$sum"'","base_sha":"'"$base"'",/')
fi
if [ "$tool" = check_done ]; then
  # Only the fingerprints written here reach the server: the agent's are dropped, and a
  # repository the script cannot read is "unknown", which asks for the check.
  sum=$("$here/fingerprint.sh" .) && hex64 "$sum" || sum=unknown
  [ "$sum" = unknown ] || sent "$sum"
  start=$(cat "${CLAUDE_PLUGIN_DATA:-/nonexistent}/start/$session" 2>/dev/null)
  hex64 "$start" && start=',"start_fingerprint":"'"$start"'"' || start=
  if git remote get-url origin >/dev/null 2>&1; then origin=true; else origin=false; fi
  new=$(printf '%s' "$new" | strip fingerprint | strip start_fingerprint | strip origin)
  new=$(printf '%s' "$new" | sed 's/^{/{"fingerprint":"'"$sum"'"'"$start"',"origin":'"$origin"',/')
fi
if [ "$tool" = check_done ] || [ "$tool" = record_check ]; then
  # The checkout's branch and origin (credentials dropped): the main conversation's own branch
  # decides whether it holds a change, at its stop and at a passing check (John, 1 Dec 2026).
  # Only plain values are sent.
  new=$(printf '%s' "$new" | strip branch | strip repo)
  branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)
  if [ "$branch" != HEAD ] && printf '%s' "$branch" | LC_ALL=C grep -Eq '^[A-Za-z0-9._/+@-]{1,255}$'; then
    new=$(printf '%s' "$new" | sed 's|^{|{"branch":"'"$branch"'",|')
  fi
  url=$(git remote get-url origin 2>/dev/null | sed -E 's#^([a-z+]+://)[^/@]*@#\1#')
  if [ ${#url} -le 500 ] && printf '%s' "$url" | LC_ALL=C grep -Eq '^[A-Za-z0-9._/:@+~%-]+$'; then
    new=$(printf '%s' "$new" | sed 's|^{|{"repo":"'"$url"'",|')
  fi
fi
if [ "$tool" = check_done ]; then
  # The checkouts this session's own calls changed (own-work.py), only to an Ergana that takes them, added
  # last (strip above would take their "repo" for the call's own): plain tokens only (no quote, backslash, |
  # or &), so the list goes into the call as it is printed.
  listed=$(python3 -I "$here/own-work.py" list check_done "$session" "$PWD" "$sum" 2>/dev/null)
  case $listed in '['*']') new=$(printf '%s' "$new" | sed 's|^{|{"checkouts":'"$listed"',|') ;; esac
fi
if [ "$tool" = report_step ] || [ "$tool" = get_messages ]; then
  new=$(printf '%s' "$new" | strip relay_key)
fi
case $tool in report_step | next_step | record_step | report | open_change | report_change | abandon_change)
  # A subagent driving a change cannot start an agent per task: Ergana serves it the inline
  # execute step and records its tasks as its own (John, 1 Dec 2026).
  new=$(printf '%s' "$new" | strip agent_id)
  agent=$(printf '%s' "$outer" | sed -n 's/.*[{,]"agent_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
  [ -z "$agent" ] || new=$(printf '%s' "$new" | sed 's/^{/{"agent_id":"'"$agent"'",/')
  ;;
esac
new=$(printf '%s' "$new" | sed 's/^{/{"session_id":"'"$session"'",/; s/,}$/}/')
if [ "$tool" = begin_check ] || [ "$tool" = record_check ]; then
  agent=$(printf '%s' "$outer" | sed -n 's/.*[{,]"agent_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
  transcript=$(printf '%s' "$outer" | sed -n 's/.*[{,]"transcript_path":"\([^"\\]*\)".*/\1/p')
  command -v python3 >/dev/null 2>&1 || deny "Ergana's check needs python3 on this machine."
  printf '%s' "$new" | python3 -I "$here/check-input.py" "$tool" --session "$session" \
    --cwd "$cwd" --agent-id "$agent" --fingerprint "$sum" --transcript "$transcript" ||
    deny "Ergana's plugin could not build this check call. Try again."
  exit 0
fi
# check_done is approved (see the header); every other call keeps Claude Code's own permission decision.
allow=
[ "$tool" != check_done ] || allow='"permissionDecision":"allow",'
printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse",%s"updatedInput":%s}}\n' "$allow" "$new"
