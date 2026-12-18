"""머지 전 회고 확인 훅 (#138): ``gh pr merge`` 직전에 PR 본문에 ``## 회고`` 절이 없으면 막는다.

훅은 Claude Code 가 부르는 셸 스크립트다 (``.claude/hooks/require-retro-before-merge.sh``). 설정과 같이 ``bash <경로>`` 로 부르고,
``PATH`` 앞에 가짜 ``gh`` 를 둔 임시 폴더를 넣어 네트워크 없이 확인한다. 입력은 Claude Code 가 주는 JSON(``tool_input.command``)이고,
막을 때는 ``permissionDecision: deny`` 를 담은 JSON 을 내보낸다. 통과시킬 때는 아무것도 내보내지 않는다.

가짜 ``gh`` 는 ``gh pr view <대상> [-R 저장소] --json body -q .body`` 에서 ``<대상>``(번호·URL·브랜치, 없으면 현재 브랜치)별로 본문을 돌려준다.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "require-retro-before-merge.sh"
SETTINGS = Path(__file__).resolve().parents[1] / ".claude" / "settings.json"
CURRENT = "(current)"  # 대상 없이 부르면 gh 는 현재 브랜치의 PR 을 본다

WITH = "## Summary\n내용\n\n## 회고\n1. 없음\n"
WITHOUT = "## Summary\n내용\n\n## Merge Danger\n없음\n"

FAKE_GH = r"""#!/bin/bash
echo "$@" >> "$FAKE_DIR/calls"
[ "$1 $2" = "pr view" ] || exit 1
target="$3"
case "$target" in -*|"") target="(current)" ;; esac
key=$(printf '%s' "$target" | tr -c 'A-Za-z0-9' '_')
[ -f "$FAKE_DIR/body_$key" ] || exit 1
cat "$FAKE_DIR/body_$key"
"""


def fake_gh(tmp_path: Path, bodies: dict[str, str]) -> Path:
    """대상별 본문을 돌려주는 가짜 ``gh``. ``bodies`` 에 없는 대상이면 실패한다 (본문을 읽지 못한 것과 같다)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for target, body in bodies.items():
        (tmp_path / f"body_{re.sub(r'[^A-Za-z0-9]', '_', target)}").write_text(body)
    script = bin_dir / "gh"
    script.write_text(FAKE_GH)
    script.chmod(0o755)
    return bin_dir


def calls(tmp_path: Path) -> list[str]:
    path = tmp_path / "calls"
    return path.read_text().splitlines() if path.exists() else []


def run(command: str, bin_dir: Path, path: str | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{path if path is not None else os.environ['PATH']}", "FAKE_DIR": str(bin_dir.parent)}
    return subprocess.run(
        [shutil.which("bash") or "/bin/bash", str(HOOK)],
        input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}),
        capture_output=True, text=True, env=env,
    )


def decision(command: str, bin_dir: Path) -> dict | None:
    done = run(command, bin_dir)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout) if done.stdout.strip() else None


def denied_reason(result: dict | None) -> str:
    assert result is not None, "막아야 하는데 통과시켰다"
    out = result["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse" and out["permissionDecision"] == "deny"
    return out["permissionDecisionReason"]


@pytest.fixture(autouse=True)
def _needs_tools():
    for tool in ("bash", "jq"):
        assert shutil.which(tool), f"훅에 {tool} 이 필요하다"


# --- 기본 ---


def test_a_merge_without_a_retrospective_in_the_pr_body_is_denied(tmp_path):
    bin_dir = fake_gh(tmp_path, {"137": WITHOUT})
    reason = denied_reason(decision("gh pr merge 137 --merge", bin_dir))
    assert "PR 137" in reason and "## 회고" in reason and "docs/workflow.md" in reason
    assert calls(tmp_path) == ["pr view 137 --json body -q .body"]  # 그 PR 의 본문을 읽었다


def test_a_merge_with_a_retrospective_section_is_allowed(tmp_path):
    bin_dir = fake_gh(tmp_path, {"137": WITH})
    assert decision("gh pr merge 137 --merge", bin_dir) is None


def test_the_word_alone_is_not_a_retrospective_section(tmp_path):
    bin_dir = fake_gh(tmp_path, {"137": "## Summary\n회고는 나중에 쓴다\n### 회고 메모\n"})
    denied_reason(decision("gh pr merge 137 --merge", bin_dir))  # "## 회고" 줄이 있어야 한다


def test_a_merge_is_denied_when_the_pr_body_cannot_be_read(tmp_path):
    bin_dir = fake_gh(tmp_path, {})
    assert "읽지 못해" in denied_reason(decision("gh pr merge 137 --merge", bin_dir))


def test_a_merge_without_a_target_checks_the_current_branch_pr(tmp_path):
    bin_dir = fake_gh(tmp_path, {CURRENT: WITHOUT})
    assert "현재 브랜치" in denied_reason(decision("gh pr merge --merge", bin_dir))
    assert calls(tmp_path) == ["pr view --json body -q .body"]


def test_a_merge_inside_a_longer_command_is_still_checked(tmp_path):
    bin_dir = fake_gh(tmp_path, {"137": WITHOUT})
    denied_reason(decision("cd /tmp && gh pr merge 137 --merge && gh pr view 137 --json state", bin_dir))


# --- 머지할 PR 을 가리키는 여러 형태: 현재 브랜치의 PR 이 아니라 그 PR 을 읽어야 한다 ---


@pytest.mark.parametrize("command, target", [
    ("gh pr merge https://github.com/o/r/pull/99 --merge", "https://github.com/o/r/pull/99"),
    ("gh pr merge feat/x --merge", "feat/x"),
    ("gh pr merge --merge 99", "99"),
    ("gh pr merge --subject 'x' 99", "99"),
    ("gh pr merge -t x -b y 99 --merge", "99"),
    ("/opt/homebrew/bin/gh pr merge 99 --merge", "99"),
])
def test_the_pr_being_merged_is_the_one_checked(tmp_path, command, target):
    bin_dir = fake_gh(tmp_path, {target: WITHOUT, CURRENT: WITH})  # 현재 브랜치 PR 에는 회고가 있어도
    denied_reason(decision(command, bin_dir))
    assert calls(tmp_path)[0].startswith(f"pr view {target} ")


def test_the_repository_flag_is_passed_along(tmp_path):
    bin_dir = fake_gh(tmp_path, {"99": WITHOUT, CURRENT: WITH})
    denied_reason(decision("gh pr merge -R o/r 99 --merge", bin_dir))
    assert calls(tmp_path) == ["pr view 99 -R o/r --json body -q .body"]


@pytest.mark.parametrize("bodies, denied", [
    ({"99": WITHOUT, "100": WITH}, "PR 99"),  # 앞의 머지만 회고가 없다
    ({"99": WITH, "100": WITHOUT}, "PR 100"),  # 뒤의 머지만 회고가 없다
    ({"99": WITH, "100": WITH}, None),
])
def test_every_merge_in_one_command_is_checked(tmp_path, bodies, denied):
    bin_dir = fake_gh(tmp_path, bodies)
    result = decision("gh pr merge 99 --merge && gh pr merge 100 --merge", bin_dir)
    if denied is None:
        assert result is None
        assert len(calls(tmp_path)) == 2  # 둘 다 읽었다
    else:
        assert denied in denied_reason(result)


# --- 막지 않는 것, 그리고 깨졌을 때 ---


@pytest.mark.parametrize("command", ["ls", "gh pr view 137 --json state", "gh pr create --title x", "echo merge"])
def test_other_commands_are_left_alone(tmp_path, command):
    bin_dir = fake_gh(tmp_path, {})
    assert decision(command, bin_dir) is None
    assert calls(tmp_path) == []  # PR 을 읽으러 가지도 않는다


def test_without_jq_a_merge_is_blocked_not_let_through(tmp_path):
    bin_dir = fake_gh(tmp_path, {"137": WITH})
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("cat", "grep", "sed", "tr", "printf"):  # jq 만 없는 PATH
        if (found := shutil.which(name)):
            (tools / name).symlink_to(found)
    done = run("gh pr merge 137 --merge", bin_dir, path=str(tools))
    assert done.returncode == 2 and "jq" in done.stderr  # Claude Code 는 종료 코드 2 를 막는 것으로 읽는다


def test_without_jq_other_commands_still_pass(tmp_path):
    bin_dir = fake_gh(tmp_path, {})
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("cat", "grep", "sed", "tr", "printf"):
        if (found := shutil.which(name)):
            (tools / name).symlink_to(found)
    done = run("ls", bin_dir, path=str(tools))
    assert done.returncode == 0 and done.stdout == ""


def test_the_project_settings_run_the_hook_before_bash_and_block_on_failure():
    hooks = json.loads(SETTINGS.read_text())["hooks"]["PreToolUse"]
    entries = [h for group in hooks if group.get("matcher") == "Bash" for h in group["hooks"]]
    ours = [h for h in entries if h.get("command", "").endswith("/.claude/hooks/require-retro-before-merge.sh")]
    assert len(ours) == 1
    assert ours[0]["type"] == "command" and ours[0]["onFailure"] == "block"  # 훅이 깨져도 머지는 통과하지 않는다
    assert ours[0]["command"].startswith("bash ")  # 실행 권한에 기대지 않는다 (테스트도 같이 부른다)
