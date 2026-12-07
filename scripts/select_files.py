# /// script
# requires-python = ">=3.10"
# dependencies = ["identify==2.6.20"]
# ///
"""Run a command on the files that pre-commit would have selected.

lefthook filters files by glob and MIME type, and trims whitespace from file
names when it builds ``{staged_files}``. Both select a different set of files
than pre-commit does. This script reads the file list from git itself (NUL
separated, so every name stays intact) and applies pre-commit's own rules
(identify tags plus ``files`` / ``exclude`` regular expressions), so each hook
in ``lefthook.yml`` sees the same files as before.

By default the staged files are used, as in ``pre-commit run``. Set the
environment variable ``HOOK_ALL_FILES=1`` to use every tracked file, as in
``pre-commit run --all-files``.

Usage:
    select_files.py [--types TAG]... [--files REGEX] [--exclude REGEX]
        -- COMMAND [ARG]...
"""

import argparse
import os
import re
import subprocess
import sys

from identify import identify

# pre-commit の get_staged_files と同じフィルタ
STAGED_FILES = ('git', 'diff', '--staged', '--name-only', '--no-ext-diff', '-z', '--diff-filter=ACMRTUXB')
ALL_FILES = ('git', 'ls-files', '-z')
# 1 回のコマンドに渡すファイル名の合計の上限。OS の引数長の制限より十分小さくする
MAX_ARG_BYTES = 100_000


def list_files(all_files: bool) -> list[str]:
	"""Read the candidate file names from git.

	Args:
	    all_files: Use every tracked file instead of the staged files.

	Returns:
	    Paths relative to the repository root, exactly as git stores them.
	"""
	command = ALL_FILES if all_files else STAGED_FILES
	output = subprocess.run(command, check=True, capture_output=True).stdout
	return [os.fsdecode(name) for name in output.split(b'\0') if name]


def select(filenames: list[str], types: list[str], files: str, exclude: str) -> list[str]:
	"""Return the files that pre-commit would pass to a hook.

	Args:
	    filenames: Candidate paths, relative to the repository root.
	    types: identify tags that a file must all have.
	    files: Regular expression that a path must match.
	    exclude: Regular expression that a path must not match.

	Returns:
	    The selected paths, in the given order.
	"""
	include_re = re.compile(files)
	exclude_re = re.compile(exclude)
	required = set(types)
	selected = []
	for filename in filenames:
		if not include_re.search(filename) or exclude_re.search(filename):
			continue
		try:
			tags = identify.tags_from_path(filename)
		except ValueError:
			# 実体がないときは、pre-commit と同じくファイル名だけで判定する
			tags = identify.tags_from_filename(filename)
		if required <= tags:
			selected.append(filename)
	return selected


def chunks(filenames: list[str]) -> list[list[str]]:
	"""Split file names so each command line stays under the length limit.

	Args:
	    filenames: Paths to pass to the command.

	Returns:
	    Groups of paths, each small enough for one command line.
	"""
	groups: list[list[str]] = [[]]
	size = 0
	for filename in filenames:
		length = len(os.fsencode(filename)) + 1
		if groups[-1] and size + length > MAX_ARG_BYTES:
			groups.append([])
			size = 0
		groups[-1].append(filename)
		size += length
	return groups


def run(command: list[str], filenames: list[str]) -> int:
	"""Run the command on one group of files.

	Args:
	    command: Command and its arguments.
	    filenames: Paths to append to the command line.

	Returns:
	    The exit status. A command killed by a signal returns 128 plus the signal number.
	"""
	returncode = subprocess.run([*command, *filenames], check=False).returncode
	# シグナルで終わると負の値になる。そのままでは、ほかの回の 0 と max でまとめたときに成功に見える
	return 128 - returncode if returncode < 0 else returncode


def main(argv: list[str]) -> int:
	"""Select the files from git and run the command on them.

	Args:
	    argv: Command-line arguments without the program name.

	Returns:
	    The highest exit status of the command runs, so one failed run fails the whole,
	    or 0 when no file is selected.
	"""
	parser = argparse.ArgumentParser(description=(__doc__ or '').splitlines()[0])
	# pre-commit の既定値と同じ
	parser.add_argument('--types', action='append', default=['file'])
	parser.add_argument('--files', default='')
	parser.add_argument('--exclude', default='^$')
	parser.add_argument('command', nargs=argparse.REMAINDER)
	args = parser.parse_args(argv)

	command = args.command[1:] if args.command[:1] == ['--'] else args.command
	if not command:
		parser.error('missing command')

	filenames = list_files(os.environ.get('HOOK_ALL_FILES') == '1')
	selected = select(filenames, args.types, args.files, args.exclude)
	if not selected:
		return 0
	return max(run(command, group) for group in chunks(selected))


if __name__ == '__main__':
	sys.exit(main(sys.argv[1:]))
