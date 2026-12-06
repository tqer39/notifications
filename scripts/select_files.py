# /// script
# requires-python = ">=3.10"
# dependencies = ["identify==2.6.20"]
# ///
"""Run a command on the files that pre-commit would have selected.

lefthook filters files by glob and MIME type, which selects a different set
of files than pre-commit does. This script applies pre-commit's own rules
(identify tags plus ``files`` / ``exclude`` regular expressions) so each hook
in ``lefthook.yml`` sees the same files as before.

Usage:
    select_files.py [--types TAG]... [--files REGEX] [--exclude REGEX]
        -- COMMAND [ARG]... :: [FILE]...
"""

import argparse
import re
import subprocess
import sys

from identify import identify

SEPARATOR = '::'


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
			# 削除済みなどで実体がないときは、pre-commit と同じくファイル名だけで判定する
			tags = identify.tags_from_filename(filename)
		if required <= tags:
			selected.append(filename)
	return selected


def main(argv: list[str]) -> int:
	"""Filter the files after ``::`` and run the command on them.

	Args:
	    argv: Command-line arguments without the program name.

	Returns:
	    The exit status of the command, or 0 when no file is selected.
	"""
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	# pre-commit の既定値と同じ
	parser.add_argument('--types', action='append', default=['file'])
	parser.add_argument('--files', default='')
	parser.add_argument('--exclude', default='^$')
	parser.add_argument('rest', nargs=argparse.REMAINDER)
	args = parser.parse_args(argv)

	rest = args.rest[1:] if args.rest[:1] == ['--'] else args.rest
	if SEPARATOR not in rest:
		parser.error(f"missing '{SEPARATOR}' between the command and the files")
	split = rest.index(SEPARATOR)
	command, filenames = rest[:split], rest[split + 1 :]
	if not command:
		parser.error('missing command')

	selected = select(filenames, args.types, args.files, args.exclude)
	if not selected:
		return 0
	return subprocess.run([*command, *selected], check=False).returncode


if __name__ == '__main__':
	sys.exit(main(sys.argv[1:]))
