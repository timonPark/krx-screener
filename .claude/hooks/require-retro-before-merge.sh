#!/bin/bash
# gh pr merge 직전에 그 PR 본문에 "## 회고" 절이 있는지 본다. 없거나 확인할 수 없으면 머지를 막는다.
# docs/workflow.md "회고": 회고는 작업 기록과 PR 본문에 쓰고, 사용자가 PR 을 볼 때 받아들일지 정한다 (#138).
# 필요: bash, jq, gh. 설정은 .claude/settings.json (PreToolUse, Bash). 테스트는 tests/test_merge_hook.py.
#
# 머지 명령마다 merge 뒤의 첫 위치 인자(번호·URL·브랜치)를 그대로 gh pr view 에 넘긴다. 없으면 현재 브랜치의 PR 이다.
# -R/--repo 는 같이 넘기고, 값을 받는 다른 플래그는 값까지 건너뛴다.
# 아는 한계: 따옴표를 풀지 않는다. 따옴표 속 글(커밋 메시지 등)에 머지 명령이 적혀 있어도 머지로 보고 확인한다 (막는 쪽으로 틀린다).
set -f
input=$(cat)
MERGE_RE='(^|[;&|[:space:]/])gh[[:space:]]+pr[[:space:]]+merge([[:space:]]|$)'

if ! command -v jq >/dev/null 2>&1; then
  # jq 없이는 명령을 정확히 읽을 수 없다. 입력(JSON 그대로)에 머지로 보이는 글이 있으면 막는다 (종료 코드 2 = 막음).
  if printf '%s' "$input" | grep -Eq 'gh[[:space:]]+pr[[:space:]]+merge'; then
    echo "jq 가 없어 PR 본문의 회고를 확인할 수 없어 머지를 막았습니다. jq 를 설치하세요." >&2
    exit 2
  fi
  exit 0
fi

cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""')
printf '%s' "$cmd" | grep -Eq "$MERGE_RE" || exit 0

deny() {
  jq -n --arg r "$1" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$r}}'
  exit 0
}

strip() { local s="$1"; s="${s#[\"\']}"; s="${s%[\"\']}"; printf '%s' "$s"; }

# 명령 구분자(; & | 줄바꿈)를 따로 떨어진 ";" 토큰으로 바꾸고 공백으로 나눈다.
read -ra tokens <<< "$(printf '%s' "$cmd" | tr '\n' ';' | sed -E 's/[;&|]+/ ; /g')"

n=${#tokens[@]}
i=0
found=0
while [ $i -lt $n ]; do
  t=${tokens[$i]}
  if [[ "$t" == gh || "$t" == */gh ]] && [ "${tokens[$((i+1))]}" = pr ] && [ "${tokens[$((i+2))]}" = merge ]; then
    found=1
    target=""
    repo=""
    j=$((i+3))
    while [ $j -lt $n ] && [ "${tokens[$j]}" != ";" ]; do
      a=${tokens[$j]}
      case "$a" in
        -R|--repo) repo=$(strip "${tokens[$((j+1))]}"); j=$((j+2)); continue ;;
        --repo=*) repo=$(strip "${a#--repo=}") ;;
        -t|--subject|-b|--body|-F|--body-file|-A|--author-email|--match-head-commit) j=$((j+2)); continue ;;
        -*) ;;
        *) [ -z "$target" ] && target=$(strip "$a") ;;
      esac
      j=$((j+1))
    done
    label=${target:-"(현재 브랜치)"}
    args=()
    [ -n "$target" ] && args+=("$target")
    [ -n "$repo" ] && args+=(-R "$repo")
    if ! body=$(gh pr view "${args[@]}" --json body -q .body 2>/dev/null); then
      deny "PR $label 본문을 읽지 못해 회고 확인을 할 수 없어 머지를 막았습니다. PR 번호를 명시해 다시 시도하세요."
    fi
    if ! printf '%s\n' "$body" | grep -Eq '^## 회고[[:space:]]*$'; then
      deny "PR $label 본문에 '## 회고' 절이 없어 머지를 막았습니다. docs/workflow.md \"회고\" 절을 읽고, 회고(제안과 '올리지 않는 것')를 PR 본문에 적고, 사용자에게 보이고 받아들일지 물은 뒤 다시 머지하세요."
    fi
    i=$j
  fi
  i=$((i+1))
done

# 정규식으로는 머지로 보였는데 토큰으로 찾지 못했다 (예: 따옴표에 붙은 형태). 확인할 수 없으니 막는다.
[ $found -eq 1 ] || deny "머지 명령의 PR 을 알아내지 못해 회고 확인을 할 수 없어 머지를 막았습니다. 'gh pr merge <번호>' 형태로 다시 시도하세요."
exit 0
