"""Tests for scripts/select_files.py, which selects the files for each lefthook hook."""

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / 'scripts' / 'select_files.py'
# 末尾に空白がある名前。lefthook の {staged_files} では空白が落ちて検査から漏れた
KEY_FILE = 'id_rsa '
# このテストファイル自体が detect-private-key に検出されないよう、見出しを分けて書く
KEY_HEADER = '-----BEGIN RSA ' + 'PRIVATE KEY-----\n'
PRINT_ARGS = [sys.executable, '-c', 'import sys; print(repr(sys.argv[1:]))']

pytestmark = pytest.mark.skipif(shutil.which('uv') is None, reason='uv is required to run the script')


def git(repo: Path, *args: str) -> None:
	"""Run git in the test repository."""
	subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True)


def select_files(repo: Path, *args: str, all_files: bool = False) -> subprocess.CompletedProcess[str]:
	"""Run the script in the test repository."""
	env = {'HOOK_ALL_FILES': '1'} if all_files else {}
	return subprocess.run(
		['uv', 'run', '--script', str(SCRIPT), *args],
		cwd=repo,
		env={**_base_env(), **env},
		check=False,
		capture_output=True,
		text=True,
	)


def _base_env() -> dict[str, str]:
	"""Return the environment without variables that change how child processes run."""
	# pytest-cov の変数が残ると、子プロセスが別の設定でカバレッジを書き出して集計が失敗する
	dropped = ('HOOK_ALL_FILES', 'COV_CORE_', 'COVERAGE_')
	return {key: value for key, value in os.environ.items() if not key.startswith(dropped)}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
	"""Create a git repository with a staged private key whose name ends with a space."""
	git(tmp_path, 'init', '-q')
	(tmp_path / KEY_FILE).write_text(KEY_HEADER)
	(tmp_path / ' notes.txt').write_text('notes\n')
	(tmp_path / 'unstaged.txt').write_text('unstaged\n')
	git(tmp_path, 'add', '--', KEY_FILE, ' notes.txt')
	return tmp_path


def test_staged_names_keep_surrounding_whitespace(repo: Path) -> None:
	"""Staged names are passed to the command unchanged, and unstaged files are left out."""
	result = select_files(repo, '--types', 'text', '--', *PRINT_ARGS)

	assert result.returncode == 0, result.stderr
	assert result.stdout.strip() == repr([' notes.txt', KEY_FILE])


def test_private_key_in_name_with_trailing_space_is_detected(repo: Path) -> None:
	"""detect-private-key rejects a staged key file whose name ends with a space."""
	result = select_files(
		repo, '--types', 'text', '--', 'uvx', '--from', 'pre-commit-hooks==6.0.0', 'detect-private-key'
	)

	assert result.returncode == 1, result.stderr
	assert f'Private key found: {KEY_FILE}' in result.stdout


def test_exclude_and_files_use_regular_expressions(repo: Path) -> None:
	"""The files and exclude options filter names as pre-commit does."""
	result = select_files(repo, '--files', r'\.txt$', '--exclude', '^ notes', '--', *PRINT_ARGS)

	assert result.returncode == 0, result.stderr
	assert result.stdout == ''


def test_all_files_uses_tracked_files(repo: Path) -> None:
	"""HOOK_ALL_FILES=1 selects tracked files even when nothing is staged."""
	git(repo, '-c', 'user.name=test', '-c', 'user.email=test@example.com', 'commit', '-q', '-m', 'init')

	staged = select_files(repo, '--', *PRINT_ARGS)
	tracked = select_files(repo, '--', *PRINT_ARGS, all_files=True)

	assert staged.stdout == ''
	assert tracked.stdout.strip() == repr([' notes.txt', KEY_FILE])


def test_signal_in_one_run_fails_even_when_another_run_succeeds(tmp_path: Path) -> None:
	"""A run killed by a signal is not hidden by another run that succeeds."""
	git(tmp_path, 'init', '-q')
	# 名前の合計を 1 回のコマンドに渡せる上限より大きくして、実行を 2 回に分けさせる
	names = [f'{index:03d}-' + 'x' * 195 for index in range(590)]
	for name in names:
		(tmp_path / name).write_text('text\n')
	git(tmp_path, 'add', '.')
	# 最初のファイルを受け取った回だけ SIGTERM で終わり、ほかの回は成功する
	command = (
		'import signal, sys\n'
		'print(len(sys.argv) - 1, flush=True)\n'
		f'if {names[0]!r} in sys.argv: signal.raise_signal(signal.SIGTERM)\n'
	)

	result = select_files(tmp_path, '--', sys.executable, '-c', command)

	runs = [int(count) for count in result.stdout.split()]
	assert len(runs) == 2, result.stderr
	assert sum(runs) == len(names)
	assert result.returncode == 128 + signal.SIGTERM
