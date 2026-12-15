"""Read-only validation of every Allocate argument, help example and documentation.

No Google Cloud calls, VM mutations or credential loading.
"""

import argparse
import ast
import contextlib
import io
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from allocator import nomenclature
from allocator.cli import parse_cli
from allocator.examples import EXAMPLES

ROOT = Path(__file__).resolve().parents[1]
EXTERNAL_DOC_OPTIONS = frozenset(
    {
        "--cask",
        "--git-protocol",
        "--no-progress-bar",
        "--python",
        "--select",
        "--sha256",
        "--unshallow",
        "--web",
    }
)
OPTION_TOKEN = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")
INLINE = re.compile(r"`([^`\n]+)`")
FENCED = re.compile(r"^\s*(?:\$\s+)?(allocate(?:\s|$).*)$", re.MULTILINE)
BAD_TERMS = re.compile(r"\b(?:instance name|worker name)\b", re.IGNORECASE)


def walk(parser, path=()):
    """Enumerate the entire argparse tree, including nested command aliases."""
    yield path, parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                yield from walk(child, (*path, name))


def inventory():
    """Return actual parser declarations, not a manually maintained flag list."""
    cli, _ = parse_cli(["cpu"])
    return list(walk(cli))


def audit_parser():
    """Require every declared value argument to use one canonical metavar."""
    errors = []
    rows = inventory()
    for path, parser in rows:
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                continue
            is_value = action.nargs != 0
            if action.option_strings and not is_value:
                continue
            names = tuple(action.option_strings) or (action.dest,)
            expected = nomenclature.argument_metavar(parser.prog, names)
            if expected is None and is_value:
                errors.append(
                    f"{' '.join(path) or 'root'}: unregistered argument {names}"
                )
            elif expected is not None and action.metavar != expected:
                errors.append(
                    f"{' '.join(path)}: {names} uses {action.metavar!r}, expected {expected!r}"
                )
    return errors


def documented_commands(text):
    """Read inline commands and shell-code lines without executing either."""
    for item in INLINE.findall(text):
        item = item.strip()
        if item.startswith("allocate ") and not re.match(r"allocate\s+\d", item):
            yield item
        if item.startswith("TZ=") and " allocate " in item:
            yield "allocate " + item.split(" allocate ", 1)[1]  # TZ override
    for item in FENCED.findall(text):
        yield item.strip()


def parse_documented(command):
    """Validate a documented command against the parser without dispatching."""
    words = shlex.split(command)
    if not words or words[0] != "allocate":
        return
    if len(words) == 2 and words[1] == "--version":
        return
    normalized = [nomenclature.PLACEHOLDERS.get(w, w) for w in words[1:]]
    with (
        contextlib.redirect_stderr(io.StringIO()) as errors,
        contextlib.redirect_stdout(io.StringIO()),
    ):
        try:
            parse_cli(normalized)
        except SystemExit as exc:
            if exc.code == 0:
                return  # help and --version are valid commands
            paths = {path for path, _ in inventory()}
            if (
                tuple(normalized) in paths
                and "the following arguments are required" in errors.getvalue()
            ):
                return  # an inline reference to a command, not an example
            raise ValueError(
                f"{command}: parse exit {exc.code}: {errors.getvalue().strip()}"
            ) from None


def audit_text():
    """Scan every Markdown doc, Python docstring and CLI example for name drift."""
    errors = []
    all_options = {
        word
        for _, parser in inventory()
        for action in parser._actions
        for word in action.option_strings
    }
    entries = [
        (f"help:{topic}", command)
        for topic, rows in EXAMPLES.items()
        for command, _ in rows
    ]
    for file in [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]:
        content = file.read_text()
        for flag in OPTION_TOKEN.findall(content):
            if flag not in all_options | EXTERNAL_DOC_OPTIONS | {"--check"}:
                errors.append(f"{file.relative_to(ROOT)}: undocumented option {flag}")
        # The forbidden terms mean a VM name specifically, not a GCP numeric ID.
        for match in BAD_TERMS.finditer(content):
            errors.append(f"{file.relative_to(ROOT)}: obsolete {match.group(0)!r}")
        for command in documented_commands(content):
            entries.append(
                (str(file.relative_to(ROOT)), command.removeprefix("allocate "))
            )
    for source, cmd in entries:
        try:
            parse_documented("allocate " + cmd)
        except (ValueError, IndexError) as exc:
            errors.append(f"{source}: {exc}")
    # Check all source docstrings, not only the rendered help and Markdown.
    for file in sorted(
        path
        for directory in ("allocator", "tests", "tools")
        for path in (ROOT / directory).rglob("*.py")
    ):
        tree = ast.parse(file.read_text(), filename=str(file))
        for node in ast.walk(tree):
            if not isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                continue
            docstring = ast.get_docstring(node) or ""
            for match in BAD_TERMS.finditer(docstring):
                errors.append(
                    f"{file.relative_to(ROOT)}: obsolete {match.group(0)!r} in docstring"
                )
            for flag in OPTION_TOKEN.findall(docstring):
                if flag not in all_options | EXTERNAL_DOC_OPTIONS | {"--check"}:
                    errors.append(
                        f"{file.relative_to(ROOT)}: unknown documented CLI option {flag}"
                    )
            for command in documented_commands(docstring):
                entries.append(
                    (
                        f"{file.relative_to(ROOT)} docstring",
                        command.removeprefix("allocate "),
                    )
                )
    return errors, len(entries), len(all_options)


def main():
    """Exit unsuccessfully if parser declarations, examples or docs have drifted."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate without changes")
    parser.parse_args()
    errors = audit_parser()
    text_errors, commands, flags = audit_text()
    errors.extend(text_errors)
    if errors:
        for message in errors:
            print("FAIL " + message)
        raise SystemExit(1)
    print(
        f"PASS: {len(inventory())} command routes, {flags} options, "
        f"{commands} documented examples; all metavariables and docs match."
    )


if __name__ == "__main__":
    main()
