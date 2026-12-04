#!/usr/bin/env bash
# voice-pending.sh: PostToolUse hook for the pipecat profile. When the user spoke while Claude was
# working, tell Claude to call listen() now, so speech can interrupt a task between tool calls.
# The patched voice server only touches an empty flag file; the words stay in its memory queue.
# The flag is shared by every session on the server, so only the session that last called start()
# is told, and never a subagent: the user is talking to the main conversation.
stateDir="$HOME/.cache/claude-voice"
flag="$stateDir/pending"
owner="$stateDir/voice-session"
input="$(cat)"
# This runs after every tool call. Nearly always no speech waits and the tool is not start(): leave
# before starting jq.
[[ -f "$flag" || "$input" == *mcp__pipecat__start* ]] || exit 0
# One jq call for the three fields. The unit separator keeps empty fields in place.
toolName="" sessionId="" agentId=""
IFS=$'\x1f' read -r toolName sessionId agentId < <(
  jq -r '[.tool_name, .session_id, .agent_id] | map(. // "" | tostring) | join("\u001f")' <<<"$input" 2>/dev/null) || true
if [[ "$toolName" == "mcp__pipecat__start" ]]; then
  [[ -n "$sessionId" ]] && printf '%s\n' "$sessionId" >"$owner"
  exit 0
fi
[[ -f "$flag" ]] || exit 0
# listen() itself clears the flag; never nag right after it.
[[ "$toolName" == "mcp__pipecat__listen" ]] && exit 0
[[ -n "$agentId" ]] && exit 0
if [[ -f "$owner" && -n "$sessionId" && "$(<"$owner")" != "$sessionId" ]]; then
  exit 0
fi
printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":"The user spoke while you were working. Call mcp__pipecat__listen now, before any other tool, to hear what they said. Then follow it: stop, change course, answer, or continue the task."}}'
