#!/usr/bin/env python3
"""Run the external reviewer CLI (codex) as a subagent over a target file (ADR 0042).

Reads the plugin settings (`external_reviewer.command`; refuses unless `enabled` or `--force`),
runs the configured CLI to review one deliverable — `--kind` selects the criteria, one set per
failure mode (`external_review.KINDS`: code change, marketing deliverable, plan, product spec,
research brief, technical design, UX spec) — prints the verdict + findings, and can write a
`review.md` handoff (`--out`) so a codex review feeds the review-loop / review-scan ecosystem.
Degrades gracefully (clear message, no crash) when the CLI is absent or disabled: that is a skip.
When the CLI is present and enabled but the attempt produces no review (a timeout, a non-zero exit,
a reply with no verdict, isolation it cannot honour) that is a **failure**, reported as one with its
reason and detail, never as a skip. Neither prints a verdict or writes a `review.md`. The target
goes to the reviewer on stdin, so its size is not limited by argv, and the reviewer runs whatever
the caller's cwd. See ADR 0042 (seam), 0057 (on by default), 0060 / 0061 / 0062 (auto-wired into
every workflow that writes a reviewable deliverable), 0100 (skip reasons + opt-in isolation) under
docs/architecture/decisions/.

    python plugin/bin/external_review.py --repo . --target /tmp/x/diff.txt --kind code
    python plugin/bin/external_review.py --repo . --target docs/sdlc/x/plan.md --kind plan \
        --out review.md
    python plugin/bin/external_review.py --repo . --target docs/sdlc/x/ux-spec.md --kind ux
    python plugin/bin/external_review.py --repo . --target docs/sdlc/x/plan.md --kind plan \
        --prior docs/sdlc/x/review-plan-1.md

From a review loop's round 2 on, `--prior <the previous round's review file>` (the loop's
`review-<artifact>-<N>.md`, or this CLI's own output saved to a file) goes into the prompt, fenced
as untrusted data and cut at 20,000 characters (only that much, plus one character, is read): the
reviewer says which of those findings are addressed, open or wrong, and does not re-raise an
addressed one. A document kind (every kind but `code`) also gets a severity rubric (M2).

Pass `--repo <the repo whose content this is>`: the repo's own `.agentic-forge/config.json` is read
from there, so its `external_reviewer.enabled: false` holds. Without `--repo` the root of the
git work tree the cwd sits in stands in for it, and outside a git work tree that is refused
(exit 3), because no repo's opt-out could be read.

Exit codes (2 is argparse's, for a usage error):

- 0: an approve, or a skip (the reviewer is disabled, or not on PATH). The output says which.
- 1: a `changes` verdict, with the findings on stdout. Nothing else.
- 3: a failed lens, with `failed (<reason>)` on stderr: the review was asked for and produced no
  usable verdict. Either the reviewer ran or was meant to (timeout, process-failure,
  invalid-output, isolation-unsupported), or the CLI refused its arguments (`refused-input`): a
  `--target` / `--prior` / `--out` that is a symlink or goes through a symlinked directory inside
  the repo, a `--target` or `--prior` that is missing, unreadable or not UTF-8 text, no `--repo`
  outside a git work tree, or an `--out` that cannot be written. A caller must record it as a lens
  that dropped out, not as a skip.
"""

from __future__ import annotations

import argparse
import codecs
import errno
import os
import stat
import sys
from pathlib import Path
from typing import Any

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]  # plugin/ — this ships to users
sys.path.insert(0, str(_PLUGIN_ROOT / "lib"))

from agentic_forge import external_review, settings  # noqa: E402

EXIT_FAILED = 3  # the lens was asked for and produced no usable verdict; 2 is argparse's
_NOT_A_SKIP = "no external review was produced: this is a failure, not a skip"


def _render(result: dict[str, Any]) -> str:
    lines = [f"verdict: {result['verdict']}"]
    for f in result["findings"]:
        lines.append(f"- [{f['severity']}] {f.get('location') or '?'}: {f['issue']}")
        if f.get("suggestion"):
            lines.append(f"    fix: {f['suggestion']}")
    if not result["findings"]:
        lines.append("(no findings)")
    if result.get("prior"):  # each entry sanitised in parse_review, like the findings
        lines.append("previous round:")
        lines.extend(f"- [{p['status']}] {p['finding']}" for p in result["prior"])
    return "\n".join(lines)


def _write_review_md(path: Path, target: str, result: dict[str, Any], iteration: int) -> None:
    import yaml  # here, not at the top: only --out needs it, and a plugin-only install may lack it

    header = {
        "type": "review",
        "target": target,
        "iteration": iteration,
        "verdict": result["verdict"],
        "findings": result["findings"],  # sanitised in parse_review -> safe in the header too
    }
    if result.get("prior"):
        header["prior"] = result["prior"]  # sanitised there too
    fm = yaml.safe_dump(header, sort_keys=False).strip()
    body = _render(result)
    # O_NOFOLLOW, not only the check in main: the review can run for minutes after that check.
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o666), "w", encoding="utf-8") as handle:
        handle.write(f"---\n{fm}\n---\n# External review ({result['verdict']})\n\n{body}\n")


def _symlink_below_repo(path: Path, repo: Path) -> Path | None:
    """The first symlinked parent directory of ``path`` that lies inside ``repo`` (a resolved path),
    or ``None``. Walked one component at a time as the OS does, so ``link/..`` cannot hide a link.
    A link above the repo root or outside it is left alone: /tmp and home directories are often
    links, and a target outside the repo is allowed."""
    parts = (Path.cwd() / path).parts
    # POSIX keeps a leading `//` as its own root, which `repo` (resolved) never has: on Linux it is
    # `/`, so walk it from `/` or no step would ever lie inside the repo.
    real = Path("/") if parts[0] == "//" else Path(parts[0])
    for part in parts[1:-1]:
        if part == "..":
            real = real.parent
            continue
        step = real / part
        if not step.is_symlink():
            real = step
        elif step.is_relative_to(repo):
            return step
        else:
            real = Path(os.path.realpath(step))
    return None


def _open_regular(path: Path) -> int:
    """A descriptor for ``path``, opened without following a link and checked through itself, so
    nothing can be swapped in after the checks in :func:`main`. ``O_NONBLOCK`` is so a pipe put
    there is refused rather than waited on; it does nothing to a regular file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "not a regular file")
    return fd


def _read_target(path: Path) -> str:
    """The target's whole text (see :func:`_open_regular`)."""
    with os.fdopen(_open_regular(path), encoding="utf-8") as handle:
        return handle.read()


def _read_prior(path: Path, limit: int) -> str:
    """At most ``limit`` characters of the previous round's review (see :func:`_open_regular`).

    The prompt carries only the first ``PRIOR_MAX`` characters, so the file is not read whole: at
    most ``4 * limit`` bytes, as UTF-8 spends at most four on a character, decoded strictly by an
    incremental decoder. When the read stopped at that bound with more left in the file, a
    multibyte character cut at the bound is dropped, not refused; any other byte that is not UTF-8
    still raises ``UnicodeDecodeError``. Newlines are translated as reading in text mode does."""
    bound = 4 * limit
    fd = _open_regular(path)
    try:
        handle = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with handle:
        data = handle.read(bound)
        final = len(data) < bound or not handle.read(1)
    text = codecs.getincrementaldecoder("utf-8")("strict").decode(data, final=final)
    return text.replace("\r\n", "\n").replace("\r", "\n")[:limit]


def _absolute_if_path(command: str) -> str:
    """``command`` as an absolute path if it names one, against the caller's cwd. The capability
    check runs from the cwd and the review runs from the repo, so a relative one would mean two
    different programs. A bare name is left for PATH to find."""
    separators = (os.sep, os.altsep) if os.altsep else (os.sep,)
    # join, not abspath: abspath collapses `link/..` without following the link, which would name a
    # different program from the one the path means.
    named_path = any(sep in command for sep in separators)
    return os.path.join(os.getcwd(), command) if named_path else command


def _work_tree_root(path: Path) -> Path | None:
    """The nearest directory at or above ``path`` that holds ``.git`` (a directory, or a linked
    worktree's file), or ``None``. Without ``--repo`` this root, not the cwd, is the repo whose
    settings are read: settings live at the root, and a cwd below it would miss the repo's opt-out.
    A ``.git`` far above (a dotfiles repo in the home directory) still counts; every skill passes
    ``--repo``, so that case is manual use only."""
    here = path.resolve()
    return next((p for p in (here, *here.parents) if (p / ".git").exists()), None)


def _refuse(message: str) -> int:
    """A refused argument: the lens cannot run as asked, so it failed. Exit 3, never a verdict."""
    print(message, file=sys.stderr)
    print(f"external reviewer failed (refused-input): {_NOT_A_SKIP}", file=sys.stderr)
    return EXIT_FAILED


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run the external reviewer CLI over a target.")
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="the repo whose content this is "
        "(default: the root of the git work tree the cwd is in)",
    )
    parser.add_argument("--target", type=Path, required=True, help="file to review")
    parser.add_argument(
        "--prior",
        type=Path,
        default=None,
        help="the previous round's review (a review-<artifact>-<N>.md, or this CLI's output)",
    )
    parser.add_argument("--kind", choices=sorted(external_review.KINDS), default="code")
    # The operator's own argument: unlike a config file's `command` it may name a path, resolved
    # against the caller's cwd (ADR 0100).
    parser.add_argument("--command", default=None, help="override the configured reviewer command")
    parser.add_argument("--out", type=Path, default=None, help="write a review.md handoff here")
    parser.add_argument("--iteration", type=int, default=1, help="iteration N for the review.md")
    parser.add_argument("--force", action="store_true", help="run even if not enabled in settings")
    args = parser.parse_args(argv[1:])

    # A symlink could read a file the operator did not mean to send to a third party, or overwrite
    # one they did not mean to replace. Checked before anything runs, so a dangling link counts too.
    # A symlinked directory counts inside the repo, which may be what is under review.
    work_tree = _work_tree_root(Path.cwd()) if args.repo is None else None
    repo = (args.repo if args.repo is not None else (work_tree or Path("."))).resolve()
    for flag, path in (("--target", args.target), ("--prior", args.prior), ("--out", args.out)):
        if path is None:
            continue
        try:
            if path.is_symlink():
                return _refuse(f"refusing {flag} {path}: it is a symlink; pass the real path")
            link = _symlink_below_repo(path, repo)
        except OSError as exc:
            return _refuse(f"refusing {flag} {path}: {type(exc).__name__}")
        if link is not None:
            return _refuse(
                f"refusing {flag} {path}: {link} is a symlink inside the repo; pass the real path"
            )
    if not args.target.is_file():  # graceful: never crash on a bad path (even with codex installed)
        return _refuse(f"target not found: {args.target}")
    if args.prior is not None and not args.prior.is_file():
        return _refuse(f"prior review not found: {args.prior}")

    resolved = settings.resolve(repo)
    command = resolved.external_reviewer_command
    if args.command:
        command = _absolute_if_path(args.command)
    if not (resolved.external_reviewer_enabled or args.force):
        if resolved.external_reviewer_disabled_by_repo:
            print(f"external reviewer disabled by this repo's config ({settings.CONFIG_PATH}); "
                  "pass --force to run it anyway")
        else:
            print("external reviewer disabled (set external_reviewer.enabled, or pass --force)")
        return 0
    if not external_review.is_available(command):
        print(f"external reviewer {command!r} not found on PATH — skipping")
        return 0
    # Only now, when content would go to the reviewer. Without --repo the work-tree root's settings
    # are the ones read, and outside a git work tree no repo's own opt-out can be among them.
    if args.repo is None and work_tree is None:
        return _refuse(
            "refusing to run without --repo outside a git work tree: the reviewed repo's own "
            f"{settings.CONFIG_PATH} (and an external_reviewer.enabled: false in it) would not be "
            "read; pass --repo <the repo whose content this is>"
        )

    texts: dict[str, str | None] = {"--target": None, "--prior": None}
    for flag, path in (("--target", args.target), ("--prior", args.prior)):
        if path is None:
            continue
        try:
            # Again, as for --out: settings and PATH were read since the first check, and
            # O_NOFOLLOW covers only the last component.
            if _symlink_below_repo(path, repo) is not None:
                raise OSError(errno.ELOOP, "a parent directory became a symlink inside the repo")
            if flag == "--prior":
                # One character past the cap, so the prompt still says the review was cut.
                texts[flag] = _read_prior(path, external_review.PRIOR_MAX + 1)
            else:
                texts[flag] = _read_target(path)
        except UnicodeDecodeError:
            return _refuse(f"refusing {flag} {path}: it is not UTF-8 text")
        except OSError as exc:
            why = exc.strerror or type(exc).__name__
            return _refuse(f"refusing {flag} {path}: {why}")
    outcome = external_review.review_outcome(
        texts["--target"] or "",
        args.kind,
        command=command,
        workdir=repo,
        options=external_review.ReviewerOptions.from_settings(resolved),
        prior=texts["--prior"],
    )
    result = outcome.review
    if result is None:  # never an approval: no verdict is printed, no review.md written
        if outcome.status == "skipped":
            message = f"external reviewer {command!r} skipped ({outcome.reason})"
            print(f"{message}: {outcome.detail}" if outcome.detail else message, file=sys.stderr)
            return 0
        # Anything else with no review is a failure, including a status added later: no fail-open.
        message = f"external reviewer {command!r} failed ({outcome.reason})"
        print(f"{message}: {outcome.detail}" if outcome.detail else message, file=sys.stderr)
        print(_NOT_A_SKIP, file=sys.stderr)
        return EXIT_FAILED
    print(_render(result))
    if args.out:
        try:
            # Again: the review can run for minutes, and O_NOFOLLOW covers only the last component.
            if _symlink_below_repo(args.out, repo) is not None:
                raise OSError(errno.ELOOP, "a parent directory became a symlink during the review")
            _write_review_md(args.out, str(args.target), result, args.iteration)
        except OSError as exc:  # includes a symlink put there while the review ran
            return _refuse(f"could not write {args.out}: {exc}; the verdict above is not recorded")
        except ImportError:
            return _refuse(
                f"could not write {args.out}: PyYAML is not installed; "
                "the verdict above is not recorded"
            )
        print(f"wrote {args.out}")
    return 0 if result["verdict"] == "approve" else 1


def _main_guarded(argv: list[str]) -> int:
    """``main``, with a crash reported as a failed lens (exit 3). An uncaught exception would exit
    1, which callers read as a ``changes`` verdict."""
    try:
        return main(argv)
    except Exception as exc:  # noqa: BLE001 - any crash is a failed lens, never a verdict
        print(f"external reviewer failed (process-failure): {type(exc).__name__}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(_main_guarded(sys.argv))
