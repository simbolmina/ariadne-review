#!/usr/bin/env python3
"""ariadne - a verifiable behavioral model of a codebase.

This file is the **trusted runtime**: it ships with the Ariadne plugin and is the
only Ariadne code the host ever executes. A target repository owns *data*
(`system/`), never the executable that reads it. Copy this file into a repo only
when agents/CI in that repo need to run it there; the pane always runs the
bundled copy.

The model lives in `system/` as YAML nodes. Every claim carries an anchor
(file + line range). `verify` proves the anchors still resolve and reports
which nodes need review. `impact` turns a change into the behaviors and shipped
UI-copy surfaces that change owes an answer to. Each answer is a report-backed
disposition; `disposition` is the one command that writes one.

Commands:
    list                       nodes and their one-liners
    verify [--json]            anchors, surfaces, reports, coverage, needs-review
    health [--json]            alias of verify, for the pane's health badge
    lint [--json]              authoring hygiene: budgets, drift, weak citations
    stamp <id> [--pending]     record a node review at a commit, or pending
    impact [SPEC] [--json]     one canonical change-impact answer
    disposition --report R     record review dispositions in a task report
    affected <SPEC>            deprecated file-level alias of impact
    findings [--open]          the findings ledger, with kind and scope
    finding new                append a finding with the next F-NNN id
    decisions [--open]         the decision log, including open questions
    status                     blind-spot map per package
    json                       the whole model as JSON
    show <id>                  one node as markdown with evidence
    report check [id|path]     validate one report; YAML errors name the line and fix
    report new <slug> --kind K write a schema-valid skeleton with the next R-NNN
    report close <id> --status S  mark a report done or abandoned
    anchor <path:s-e>          one anchor's location and excerpt, for the pane
    anchor --fix [<id>|--all]  rewrite drifted `symbol:` anchors (--apply writes)
    anchor --suggest-symbols   propose `symbol:` for anchors inside one declaration
    render [--out PATH]        static HTML explorer (legacy)
    prompt <subsystem>         generation contract for an agent
    version                    runtime and schema versions

Exit codes:
    0  ok
    1  structural errors (verify), or hygiene issues (lint)
    2  fatal: bad revision, unreadable or ambiguous model, invalid usage
    3  needs review: no structural errors, but nodes are stale (verify)
    `verify --report R --since` and `lint --report R` are report-scoped: 0 when
    the report owes nothing past routine reminders (see each command's --help)

Change specs:
    HEAD                       worktree: HEAD..working tree (staged, unstaged,
                               untracked, deleted, renamed)
    A..B                       commit range A..B (read-only)
    A..workdir                 commit A..working tree
    A^..A                      the commit A alone
    (empty, --scope task)      the selected report's base..head, or base..worktree
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import xml.etree.ElementTree as ET
from xml.parsers import expat
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

RUNTIME_VERSION = "0.23.0"
SCHEMA_VERSION = 1
WORKDIR = "workdir"

# One node is one behavior. Past this many claims it is two behaviors sharing a
# card, so `verify` (and the pane) say so instead of letting density drift.
CLAIM_BUDGET = 8
# C-174: a declared `claim_budget` may raise that, but lint warns past this
# ceiling — the exemption acknowledges a dense node, not an unbounded one.
CLAIM_BUDGET_CEILING = 2 * CLAIM_BUDGET

ANCHOR_RE = re.compile(r"^(?P<path>.+?)(?::(?P<start>\d+)(?:-(?P<end>\d+))?)?$")
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
DEPLOYED_RUNTIME_RE = re.compile(r'^RUNTIME_VERSION\s*=\s*"([^"]+)"', re.MULTILINE)

CONFIDENCE_RANK = {"direct": 0, "surface": 1, "broad": 2, "indirect": 3}
DEFAULT_CODE_EXTENSIONS = (".kt", ".kts", ".java")

# Step 8 (experimental): a file-scope hit carries no anchored evidence of its
# own, so the one signal the gold set supports is whether the node's anchored
# code names a declaration the diff touched. The extraction is deliberately
# shallow — a declaration regex per suffix, an enclosing-declaration scan, and
# one same-file caller expansion — because it only ranks `broad` hits; it
# never changes what is returned or what is required.
SYMBOL_MIN_LENGTH = 4
SYMBOL_CAP_PER_FILE = 50
_DECLARATION_PATTERN = (
    r"\b(?:fun|val|var|class|object|interface|typealias|enum\s+class|const\s+val)"
    r"\s+([A-Za-z_][A-Za-z0-9_]*)"
)
# Kotlin and Java share the keyword set; keep the table keyed by suffix so more
# languages can join.
SYMBOL_DECLARATION_RES = {
    suffix: re.compile(_DECLARATION_PATTERN) for suffix in (".kt", ".kts", ".java")
}

# `kind` on an l1 claim is optional metadata, so the schema stays 1. An absent
# kind means untyped; an unknown one is a warning, never a structural error, so
# older and hand-written models stay loadable.
CLAIM_KINDS = ("trigger", "order", "guard", "state", "effect", "rule", "failure", "surface")

# A finding is either live (open/confirmed) or terminal. A fixed finding names
# the report that proves the fix; `corrected` is for a finding whose text was
# wrong and whose observation changed the model; dismissed is the owner's answer
# for an invalid, duplicate, or intentional record, not a synonym for fixed.
FINDING_STATUSES = ("open", "confirmed", "fixed", "dismissed", "corrected")

# A finding's `action:` is a suggestion, not an instruction: `action_status`
# records whether a reviewer disputed it, and `action_note` carries the
# evidence (C-074). Absent means proposed. Schema stays 1: both keys optional.
FINDING_ACTION_STATUSES = ("proposed", "disputed", "accepted")

# Words that turn a claim into an exhaustive statement: every re-stamp must
# re-prove the whole universe it names, so lint and `stamp` name them for a
# re-read instead of letting them verify on faith. Word-boundary and
# case-insensitive; prose like "only if" counts.
ENUMERABLE_WORD_RE = re.compile(r"\b(only|every|never|always|all)\b", re.IGNORECASE)
ENUMERABLE_PHRASES = ("no other", "english-only")
# A counted plural ("12 deltas") is a universe the claim must recount. The
# number must not be part of a version/decimal token ("Phase-0", "3.4"), and
# the tail word must be a real plural — "300 ms" or "ordinal 0 as" is not a
# count of anything.
ENUMERABLE_NUMBER_RE = re.compile(r"(?<![\w.-])\d+\s+([A-Za-z]{2,}s)\b")
ENUMERABLE_NUMBER_TAIL_STOP = {
    "is", "as", "us", "this", "thus", "plus", "minus", "status", "alias",
    "bias", "canvas", "yes", "ms", "ns", "ps", "fs", "gs", "hs", "ts",
    "vs", "ws", "xs", "ys", "zs", "bs", "cs", "ds", "js", "ks", "ls",
    "os", "qs", "rs", "ss", "es", "dp", "sp", "px", "em",
}

# What a finding is about, so the backlog can be read by "would a user notice
# this" (code, copy) rather than by severity alone. Older models have no scope.
FINDING_SCOPES = ("code", "model", "copy")

# A survey report carries its own review unit: the areas the survey claims to
# cover. `covered` means the mapper found nodes or code for it; `residual` means
# it remains unpainted; `owner-decision` means only the owner can settle it.
SURVEY_AREA_STATUSES = ("covered", "residual", "owner-decision")
SURVEY_COVERAGE = ("domain", "boundary")

# A node or surface whose code/feature was removed can be retired instead of
# deleted or repurposed (C-43/C-211): its id stays valid for historical reports
# while `verify` and `impact` stop requiring its deleted files or string keys.
RETIREMENT_STATUSES = ("active", "retired")


def is_retired(entry: dict | None) -> bool:
    return isinstance(entry, dict) and entry.get("status") == "retired"


# The vocabularies `report new` and `finding new` write; `validate_report` and
# the findings loop in `verify` keep their own literals so an extraction can
# never silently rename a stored value.
REPORT_KINDS = ("fix", "feature", "chore", "refactor", "docs", "survey")
REPORT_STATUSES = ("in-progress", "partial", "done", "abandoned")
FINDING_KINDS = ("bug", "inconsistency", "contradiction", "gap", "duplication", "placement")
FINDING_SEVERITIES = ("high", "medium", "low")

# Ids are allocated, never invented: the next R-NNN/F-NNN follows the highest
# existing id, keeping its zero-padding. A kebab slug is the file's second half.
NUMBERED_ID_RE = r"^{prefix}-(\d+)$"
KEBAB_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

# A pending stamp records a review of uncommitted work. It is valid only while
# the scoped files still hash to the recorded digest; a later edit reopens the
# node instead of silently inheriting the review.
STAMP_STATES = ("pending",)
STAMP_DIGEST_RE = re.compile(r"^[0-9a-f]{16}$")

# A review disposition is the developer's answer for one returned item. These
# live in the task report (`review.dispositions`), not in a pane-local cache.
# `out-of-scope` is the honest answer for an item other uncommitted work owns
# (C-89/C-95): the report declares the boundary instead of attesting
# `unaffected` to code it never read. It counts as answered — the owning
# report's own reconcile still owes the real attestation.
REVIEW_STATUSES = ("updated", "unaffected", "needs-owner-decision", "needs-model-coverage", "out-of-scope")
REVIEW_STATUS_LABEL = {
    "updated": "updated",
    "unaffected": "unaffected",
    "needs-owner-decision": "needs owner decision",
    "needs-model-coverage": "needs model coverage",
}
REVIEW_ITEM_KINDS = {"behavior", "surface", "missing-surface", "gap", "area"}
# One disposition call writes one shared answer for a bounded group of items.
DISPOSITION_ITEM_LIMIT = 500

Range = tuple[int, int]


class AriError(RuntimeError):
    """A fatal, user-facing problem: bad revision, unreadable model, bad usage."""


# --------------------------------------------------------------------------- io


def fail(message: str) -> None:
    raise AriError(message)


def strict_loader(yaml_module):
    """A SafeLoader that refuses duplicate mapping keys.

    PyYAML keeps the last value of a repeated key and says nothing. A merge that
    leaves two `invariants:` keys in one node therefore loses the first block
    without a warning, and `verify` sees a structurally valid model. The loader
    fails instead, naming the file, line, and key.
    """

    class StrictLoader(yaml_module.SafeLoader):
        source = "model"

        def construct_mapping(self, node, deep=False):
            if isinstance(node, yaml_module.MappingNode):
                seen: set = set()
                for key_node, _value_node in node.value:
                    try:
                        key = self.construct_object(key_node, deep=deep)
                    except Exception:  # a malformed key is reported by SafeLoader
                        continue
                    try:
                        duplicate = key in seen
                    except TypeError:  # unhashable key; SafeLoader will reject it
                        continue
                    if duplicate:
                        line = key_node.start_mark.line + 1
                        fail(
                            f"{self.source}:{line}: duplicate key {key!r} in one mapping; "
                            "YAML keeps only the last value, so remove or merge the repeated block"
                        )
                    seen.add(key)
            return super().construct_mapping(node, deep=deep)

    return StrictLoader


def load_yaml(path: Path):
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment problem
        fail("PyYAML is required to read the model (python3 -m pip install pyyaml)")
        raise exc
    try:
        with path.open(encoding="utf-8") as handle:
            loader = strict_loader(yaml)(handle)
            loader.source = str(path)
            try:
                return loader.get_single_data()
            finally:
                loader.dispose()
    except OSError as exc:
        fail(f"cannot read {path}: {exc}")
    except yaml.YAMLError as exc:
        fail(f"{path} is not valid YAML: {exc}")
    return None


def read_lines(path: Path, limit: int = 20000, width: int = 4000) -> list[str]:
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    if b"\0" in raw[:8192]:
        return []
    text = raw.decode("utf-8", "replace")
    return [line[:width] for line in text.splitlines()[:limit]]


def line_count(path: Path) -> int:
    return len(read_lines(path))


# -------------------------------------------------------------------------- git


# Repo-local git config must never turn a read into command execution:
# `core.fsmonitor` runs on index refreshes and `diff.*.textconv` on content
# diffs. Both are disabled on every call.
GIT_SAFETY = ("-c", "core.fsmonitor=false", "-c", "core.quotePath=false")
DIFF_SAFETY = ("--no-ext-diff", "--no-textconv")


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *GIT_SAFETY, *args], cwd=repo, capture_output=True, text=True, check=False,
        errors="replace",
    )
    if proc.returncode != 0:
        raise AriError((proc.stderr or proc.stdout).strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def git_ok(repo: Path, *args: str) -> str | None:
    proc = subprocess.run(
        ["git", *GIT_SAFETY, *args], cwd=repo, capture_output=True, text=True, check=False,
        errors="replace",
    )
    return proc.stdout if proc.returncode == 0 else None


def resolve_commit(repo: Path, rev: str) -> str:
    text = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    if text is None or not text.strip():
        fail(f"not a commit: {rev!r}")
    return text.strip()


def head_commit(repo: Path) -> str:
    text = git_ok(repo, "rev-parse", "--verify", "--quiet", "HEAD")
    if text is None or not text.strip():
        fail("this repository has no commits yet")
    return text.strip()


def resolve_commit_or_unborn(repo: Path, rev: str) -> str:
    """Resolve a revision; an unborn HEAD compares against Git's empty tree."""
    text = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    if text is not None and text.strip():
        return text.strip()
    if rev == "HEAD":
        return EMPTY_TREE
    return resolve_commit(repo, rev)


def resolve_base_or_empty_tree(repo: Path, rev: str) -> str:
    """Resolve a range base; `A^` for a root commit means "the empty tree"."""
    text = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    if text is not None and text.strip():
        return text.strip()
    parent = rev[:-1] if rev.endswith("^") else (rev[:-2] if rev.endswith("~1") else None)
    if parent:
        exists = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{parent}^{{commit}}")
        if exists is not None and exists.strip():
            return EMPTY_TREE
    return resolve_commit(repo, rev)


def untracked_paths(repo: Path) -> list[str]:
    raw = git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    return [path for path in raw.split("\0") if path]


# ------------------------------------------------------------------- anchors


def parse_anchor(anchor: str) -> tuple[str, int | None, int | None]:
    """Split `path:start-end` into its parts. The range is optional."""
    match = ANCHOR_RE.match(str(anchor).strip())
    if not match or not match.group("path"):
        fail(f"unparseable anchor: {anchor!r}")
    path = match.group("path")
    start = int(match.group("start")) if match.group("start") else None
    end = int(match.group("end")) if match.group("end") else start
    return path, start, end


def anchor_target(repo: Path, path: str) -> Path | None:
    """Resolve an anchor path inside the repo, refusing escapes and absolutes."""
    if os.path.isabs(path):
        return None
    candidate = (repo / path).resolve()
    try:
        candidate.relative_to(repo)
    except ValueError:
        return None
    return candidate


def check_anchor(repo: Path, anchor: str) -> str | None:
    """Structural check only: the file exists and the range is in bounds."""
    try:
        path, start, end = parse_anchor(anchor)
    except AriError as exc:
        return str(exc)
    target = anchor_target(repo, path)
    if target is None:
        return f"anchor escapes the repository: {path}"
    if not target.is_file():
        return f"missing file {path}"
    if start is None:
        return None
    end_line = start if end is None else end
    if start < 1 or end_line < 1 or end_line < start:
        return f"bad line range {start}-{end_line}"
    total = line_count(target)
    if end_line > total:
        return f"line range {start}-{end_line} beyond end of file ({total})"
    return None


def node_evidence(node: dict) -> list[dict]:
    """Every anchored statement on a node, tagged with its kind.

    An item may carry `symbol` (the declaration its anchor lives inside; the
    schema stays 1 because the key is optional) and `owner` (the mapping
    literally declares `source: owner`, which write commands refuse to touch).
    """
    out: list[dict] = []
    seen: set[tuple[str, str, str, str]] = set()

    def add(
        kind: str,
        text: str,
        anchor: str | None,
        source: str | None = None,
        symbol=None,
        owner: bool = False,
        plural: bool = False,
        index: int = 0,
    ) -> None:
        if not anchor:
            return
        symbol_text = symbol.strip() if isinstance(symbol, str) and symbol.strip() else ""
        key = (kind, str(text), str(anchor), symbol_text)
        if key in seen:
            return
        seen.add(key)
        item = {"kind": kind, "text": str(text), "anchor": str(anchor), "index": index}
        if source:
            item["source"] = source
        if symbol_text:
            item["symbol"] = symbol_text
        elif symbol is not None:
            item["symbol"] = symbol  # invalid shapes get a warning downstream
        if owner:
            item["owner"] = True
        if plural:
            item["plural"] = True
        out.append(item)

    for index, claim in enumerate(node.get("l1") or [], 1):
        add(
            "claim", claim.get("claim", ""), claim.get("anchor"),
            symbol=claim.get("symbol"), owner=claim.get("source") == "owner",
            index=index,
        )
    for index, invariant in enumerate(node.get("invariants") or [], 1):
        source = invariant.get("source", "code")
        single = [invariant["anchor"]] if invariant.get("anchor") else []
        multi = list(invariant.get("anchors") or [])
        for anchor in single:
            add(
                "invariant", invariant.get("text", ""), anchor, source,
                symbol=invariant.get("symbol"), owner=invariant.get("source") == "owner",
                index=index,
            )
        # `symbol:` names one range; on an `anchors:` list it cannot say which.
        for anchor in multi:
            add(
                "invariant", invariant.get("text", ""), anchor, source,
                symbol=invariant.get("symbol"), owner=invariant.get("source") == "owner",
                plural=True, index=index,
            )
    for index, failure in enumerate(node.get("failure_modes") or [], 1):
        # Like invariants, a failure mode may be witnessed in several files:
        # `anchors:` lists them, `anchor:` names one. Both keys contradict.
        single = [failure["anchor"]] if failure.get("anchor") else []
        multi = list(failure.get("anchors") or [])
        for anchor in single:
            add(
                "failure_mode", failure.get("text", ""), anchor,
                symbol=failure.get("symbol"), owner=failure.get("source") == "owner",
                index=index,
            )
        for anchor in multi:
            add(
                "failure_mode", failure.get("text", ""), anchor,
                symbol=failure.get("symbol"), owner=failure.get("source") == "owner",
                plural=True, index=index,
            )
    return out


def node_anchors(node: dict) -> list[str]:
    return [item["anchor"] for item in node_evidence(node)]


def node_scope_entries(node: dict) -> list[tuple[str, str | None]]:
    """(path, justification) pairs from a node's `files:` list.

    An entry is either a bare path string or a `{path: ..., note: ...}` mapping
    whose note is the justification the scope-without-anchor lint accepts —
    for a real dependency that no claim needs to cite (C-129).
    """
    entries: list[tuple[str, str | None]] = []
    for item in node.get("files") or []:
        if isinstance(item, dict):
            path = item.get("path")
            note = item.get("note") or item.get("reason")
            note_text = str(note).strip() if note is not None else ""
            entries.append((str(path).strip() if path is not None else "", note_text or None))
        else:
            entries.append((str(item), None))
    return entries


def node_paths(node: dict) -> set[str]:
    paths = {parse_anchor(anchor)[0] for anchor in node_anchors(node)}
    paths.update(path for path, _note in node_scope_entries(node))
    paths.discard("")
    return paths


def enumerable_claim_marker(text: str) -> str | None:
    """The word or phrase that makes `text` an exhaustive claim, or None.

    C-074's lesson: a false absolute still verifies structurally, so anything
    claiming a whole universe ("only", "every", "never", "always", "all",
    "no other", "English-only", or a counted plural like "12 deltas") is
    flagged for a re-read rather than inherited.
    """
    match = ENUMERABLE_WORD_RE.search(text)
    if match:
        return match.group(0)
    lowered = text.lower()
    for phrase in ENUMERABLE_PHRASES:
        if phrase in lowered:
            return phrase
    number = ENUMERABLE_NUMBER_RE.search(text)
    if number and number.group(1).lower() not in ENUMERABLE_NUMBER_TAIL_STOP:
        return "a numbered count"
    return None


def node_content_digest(repo: Path, node: dict) -> str:
    """A content identity for the files a node's review covers.

    A pending stamp is a claim about the worktree, not about a commit, so the
    identity has to be the file content itself. A later edit changes the digest
    and reopens the node.
    """
    digest = hashlib.sha256()
    for path in sorted(node_paths(node)):
        digest.update(path.encode("utf-8", "replace"))
        digest.update(b"\0")
        target = anchor_target(repo, path)
        if target is None or not target.is_file():
            digest.update(b"<missing>")
        else:
            try:
                digest.update(target.read_bytes())
            except OSError:
                digest.update(b"<unreadable>")
        digest.update(b"\0")
    return digest.hexdigest()[:16]


# ------------------------------------------------------------------------ model


@dataclass
class Model:
    dir: Path
    config: dict
    surfaces: dict[str, dict]
    nodes: list[dict]
    findings: list[dict]
    decisions: list[dict]
    reports: list[dict]
    schema: int = SCHEMA_VERSION

    @property
    def strings_patterns(self) -> list[str]:
        patterns = []
        for key in ("strings_file", "strings_glob"):
            value = self.config.get(key)
            if isinstance(value, str) and value:
                patterns.append(value)
        return patterns

    @property
    def code_extensions(self) -> tuple[str, ...]:
        declared = self.config.get("code_extensions")
        if isinstance(declared, list) and declared:
            return tuple(str(item) for item in declared)
        return DEFAULT_CODE_EXTENSIONS

    @property
    def package_root(self) -> str:
        declared = self.config.get("package_root")
        if isinstance(declared, str) and declared.strip():
            return declared.strip().rstrip("/")
        roots = [str(root).rstrip("/") for root in (self.config.get("coverage_roots") or []) if root]
        if len(roots) > 1:
            return os.path.commonpath(roots)
        return roots[0] if roots else ""

    @property
    def path_prefix(self) -> str:
        value = self.config.get("path_prefix")
        return value if isinstance(value, str) else (self.package_root + "/" if self.package_root else "")

    def by_id(self) -> dict[str, dict]:
        return {node["id"]: node for node in self.nodes}


NODE_META_FILES = {"model.yaml", "surfaces.yaml", "findings.yaml", "decisions.yaml"}


def require_mapping(value, label: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        fail(f"{label} must be a mapping")
    return value


def require_list(value, label: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        fail(f"{label} must be a list")
    return value


def load_model(repo: Path, model_dir: Path) -> Model:
    if not model_dir.is_dir():
        fail(f"model directory not found: {model_dir}")
    model_path = model_dir / "model.yaml"
    config = load_yaml(model_path) if model_path.exists() else {}
    if not isinstance(config, dict):
        fail(f"{model_path} must be a mapping")
    declared = config.get("schema", config.get("version", SCHEMA_VERSION))
    try:
        schema = int(declared)
    except (TypeError, ValueError):
        fail(f"{model_path}: schema/version must be an integer, got {declared!r}")
    if schema > SCHEMA_VERSION:
        fail(
            f"{model_path}: model schema {schema} is newer than this runtime supports "
            f"({SCHEMA_VERSION}); update the Ariadne plugin or the runtime"
        )

    surfaces: dict[str, dict] = {}
    surfaces_path = model_dir / "surfaces.yaml"
    if surfaces_path.exists():
        payload = require_mapping(load_yaml(surfaces_path), str(surfaces_path))
        for entry in require_list(payload.get("surfaces"), f"{surfaces_path}: surfaces"):
            if not isinstance(entry, dict) or not entry.get("id"):
                fail(f"{surfaces_path}: every surface needs an id")
            surfaces[str(entry["id"])] = entry

    nodes: list[dict] = []
    for path in sorted(model_dir.glob("*/*.yaml")):
        if path.name in NODE_META_FILES or path.parent.name == "reports":
            continue
        node = load_yaml(path)
        if not isinstance(node, dict) or "id" not in node:
            fail(f"{path} is not a node (missing id)")
        if not isinstance(node["id"], str) or not node["id"].strip():
            fail(f"{path}: id must be a non-empty string")
        for key in ("l1", "invariants", "failure_modes"):
            value = node.get(key)
            if value is None:
                continue
            if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
                fail(f"{path}: {key} must be a list of mappings")
        for key in ("surfaces", "depends_on"):
            value = node.get(key)
            if value is None:
                continue
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                fail(f"{path}: {key} must be a list of strings")
        files_value = node.get("files")
        if files_value is not None:
            if not isinstance(files_value, list) or any(
                not isinstance(item, (str, dict)) for item in files_value
            ):
                fail(f"{path}: files must be a list of strings or path/note mappings")
        if node.get("state") is not None and not isinstance(node["state"], dict):
            fail(f"{path}: state must be a mapping")
        node["_file"] = str(path.relative_to(model_dir))
        nodes.append(node)

    decisions: list[dict] = []
    decisions_path = model_dir / "decisions.yaml"
    if decisions_path.exists():
        payload = require_mapping(load_yaml(decisions_path), str(decisions_path))
        decisions = require_list(payload.get("decisions"), f"{decisions_path}: decisions")
        if any(not isinstance(entry, dict) for entry in decisions):
            fail(f"{decisions_path}: every decision must be a mapping")

    findings: list[dict] = []
    findings_path = model_dir / "findings.yaml"
    if findings_path.exists():
        payload = require_mapping(load_yaml(findings_path), str(findings_path))
        findings = require_list(payload.get("findings"), f"{findings_path}: findings")
        if any(not isinstance(entry, dict) for entry in findings):
            fail(f"{findings_path}: every finding must be a mapping")

    reports: list[dict] = []
    reports_dir = model_dir / "reports"
    if reports_dir.is_dir():
        for path in sorted(reports_dir.glob("*.yaml")):
            report = load_yaml(path)
            if not isinstance(report, dict) or not report.get("id"):
                fail(f"{path} is not a report (missing id)")
            report["_file"] = str(path.relative_to(model_dir))
            reports.append(report)

    return Model(
        dir=model_dir, config=config, surfaces=surfaces, nodes=nodes,
        findings=findings, decisions=decisions, reports=reports, schema=schema,
    )


# ------------------------------------------------------------------ change set


@dataclass
class Hunk:
    old: Range | None
    new: Range | None
    # The new-side line the hunk sits at, even when `new` is empty (a pure
    # deletion keeps its position so an upward scan still finds the context).
    at: int | None = None
    # The hunk's own content lines, so a hunk can be classified on its own
    # (comment-only, C-198) instead of through the per-file aggregates.
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


@dataclass
class FileChange:
    path: str
    status: str
    old_path: str | None = None
    added: int = 0
    deleted: int = 0

    def to_json(self) -> dict:
        payload = {"status": self.status, "added": self.added, "deleted": self.deleted}
        if self.old_path:
            payload["old_path"] = self.old_path
        return payload


@dataclass
class Change:
    """One diff, expressed on both sides: old paths and current paths."""

    spec: str
    kind: str
    base: str
    head: str
    files: dict[str, FileChange] = field(default_factory=dict)
    ranges: dict[str, list[Range]] = field(default_factory=dict)
    added_lines: dict[str, list[str]] = field(default_factory=dict)
    removed_lines: dict[str, list[str]] = field(default_factory=dict)
    # New-side hunks per (new) path; `ranges` mixes old-side coordinates for
    # same-name files, which an enclosing-declaration scan cannot use.
    hunks: dict[str, list[Hunk]] = field(default_factory=dict)

    @property
    def paths(self) -> set[str]:
        """Every path name the change touches, including pre-delete/pre-rename ones."""
        names: set[str] = set(self.files)
        for item in self.files.values():
            if item.old_path:
                names.add(item.old_path)
        return names

    @property
    def committed(self) -> bool:
        return self.head != WORKDIR

    def to_json(self) -> dict:
        return {
            "spec": self.spec,
            "kind": self.kind,
            "base": self.base,
            "head": self.head,
            "changed": len(self.files),
            "files": {path: item.to_json() for path, item in sorted(self.files.items())},
        }


def parse_spec(spec: str) -> tuple[str, str, str]:
    """Parse a change spec into (base rev, head rev or 'workdir', kind)."""
    text = (spec or "").strip()
    if not text:
        fail("empty change spec")
    if "..." in text:
        fail(f"three-dot ranges are not supported: {spec!r}; use A..B")
    if ".." in text:
        left, right = text.split("..", 1)
        base = left.strip() or "HEAD"
        head = right.strip()
        if not head or head.lower() in {"workdir", "worktree", "."}:
            return base, WORKDIR, "worktree"
        return base, head, "commits"
    if text.lower() in {"workdir", "worktree"}:
        return "HEAD", WORKDIR, "worktree"
    return text, WORKDIR, "worktree"


def parse_name_status(raw: str) -> list[tuple[str, str, str | None]]:
    """Decode `git diff --name-status -z` into (status, path, old_path) rows."""
    tokens = raw.split("\0")
    rows: list[tuple[str, str, str | None]] = []
    index = 0
    while index < len(tokens):
        status = tokens[index]
        if not status:
            index += 1
            continue
        letter = status[0]
        if letter in {"R", "C"}:
            if index + 2 >= len(tokens):
                break
            rows.append((status, tokens[index + 2], tokens[index + 1]))
            index += 3
        else:
            if index + 1 >= len(tokens):
                break
            rows.append((status, tokens[index + 1], None))
            index += 2
    return rows


C_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\", '"': '"'}


def unquote_diff_path(text: str) -> str:
    """Undo git's C-style quoting in `---`/`+++` headers.

    With `core.quotePath=false` only tab, newline, quote, and backslash are
    quoted, but those are exactly the names that broke path attribution: the
    `-z` name-status stream is raw, so a quoted header produced a phantom file.
    """
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return text
    body = text[1:-1]
    out: list[str] = []
    index = 0
    while index < len(body):
        char = body[index]
        if char != "\\":
            out.append(char)
            index += 1
            continue
        index += 1
        if index >= len(body):
            break
        escape = body[index]
        if escape in C_ESCAPES:
            out.append(C_ESCAPES[escape])
            index += 1
            continue
        if escape in "01234567":
            end = index
            while end < len(body) and end < index + 3 and body[end] in "01234567":
                end += 1
            out.append(chr(int(body[index:end], 8)))
            index = end
            continue
        out.append(escape)
        index += 1
    return "".join(out)


def strip_diff_path(text: str) -> str | None:
    path = unquote_diff_path(text.strip())
    if path == "/dev/null":
        return None
    if path.startswith("a/") or path.startswith("b/"):
        return path[2:]
    return path


def parse_diff(diff_text: str) -> dict[str, dict]:
    """Parse one `-U0` diff into per-file hunks, added lines, and removed lines.

    Content lines use `<`/`>` indicators (passed to git), so `---`/`+++` are
    always real headers and hunk text can never be mistaken for one.
    """
    parsed: dict[str, dict] = {}
    old_path: str | None = None
    current: dict | None = None
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            old_path = None
            current = None
            continue
        if line.startswith("--- "):
            old_path = strip_diff_path(line[4:].strip())
            continue
        if line.startswith("+++ "):
            new_path = strip_diff_path(line[4:].strip())
            path = new_path or old_path
            if path is None:
                current = None
                continue
            current = parsed.setdefault(path, {"hunks": [], "added": [], "removed": [], "old_path": old_path})
            if new_path is None:
                # `+++ /dev/null`: the file is gone; keep the old path for hunks.
                parsed[path]["old_path"] = old_path
            continue
        if line.startswith("@@"):
            match = HUNK_RE.match(line)
            if not match or current is None:
                continue
            old_start, old_count = int(match.group(1)), int(match.group(2) or 1)
            new_start, new_count = int(match.group(3)), int(match.group(4) or 1)
            old_range = (old_start, old_start + old_count - 1) if old_count > 0 else None
            new_range = (new_start, new_start + new_count - 1) if new_count > 0 else None
            current["hunks"].append(Hunk(old=old_range, new=new_range, at=new_start))
            continue
        if current is None:
            continue
        if line.startswith(">"):
            current["added"].append(line[1:])
            if current["hunks"]:
                current["hunks"][-1].added.append(line[1:])
        elif line.startswith("<"):
            current["removed"].append(line[1:])
            if current["hunks"]:
                current["hunks"][-1].removed.append(line[1:])
    return parsed


def range_len(value: Range | None) -> int:
    if value is None:
        return 0
    return max(0, value[1] - value[0] + 1)


def collect_changes(repo: Path, spec: str, *, with_content: bool = True) -> Change:
    """Collect one change set. Deletions, renames, staged files and untracked files all count."""
    base_rev, head_rev, kind = parse_spec(spec)
    if kind == "commits":
        head = resolve_commit(repo, head_rev)
        base = resolve_base_or_empty_tree(repo, base_rev)
        if base == head:
            fail(
                f"empty range: {spec} compares a commit with itself; "
                f"use {head_rev}..{WORKDIR} to include uncommitted work"
            )
        diff_args = ["diff", *DIFF_SAFETY, "-M", "--name-status", "-z", base, head]
        hunk_args = [
            "diff", *DIFF_SAFETY, "-M", "-U0", "--output-indicator-old=<", "--output-indicator-new=>", base, head,
        ]
        untracked: list[str] = []
    else:
        head = WORKDIR
        base = resolve_commit_or_unborn(repo, base_rev)
        diff_args = ["diff", *DIFF_SAFETY, "-M", "--name-status", "-z", base]
        hunk_args = [
            "diff", *DIFF_SAFETY, "-M", "-U0", "--output-indicator-old=<", "--output-indicator-new=>", base,
        ]
        untracked = untracked_paths(repo)

    change = Change(spec=spec, kind=kind, base=base, head=head)

    for status, path, old_path in parse_name_status(git(repo, *diff_args)):
        letter = status[0]
        if letter == "R":
            change.files[path] = FileChange(path=path, status="renamed", old_path=old_path)
        elif letter == "A":
            change.files[path] = FileChange(path=path, status="added")
        elif letter == "D":
            change.files[path] = FileChange(path=path, status="deleted")
        else:
            change.files[path] = FileChange(path=path, status="modified")

    if with_content:
        parsed = parse_diff(git(repo, *hunk_args))
        for path, data in parsed.items():
            record = change.files.get(path)
            if record is None:
                record = FileChange(path=path, status="modified", old_path=data.get("old_path"))
                change.files[path] = record
            for hunk in data["hunks"]:
                record.added += range_len(hunk.new)
                record.deleted += range_len(hunk.old)
                change.hunks.setdefault(path, []).append(hunk)
                if hunk.new:
                    change.ranges.setdefault(path, []).append(hunk.new)
                if hunk.old:
                    side = record.old_path or path
                    change.ranges.setdefault(side, []).append(hunk.old)
            if data["added"]:
                change.added_lines[path] = data["added"]
            if data["removed"]:
                change.removed_lines[path] = data["removed"]

    for path in untracked:
        if path in change.files:
            continue
        target = repo / path
        lines = read_lines(target) if target.is_file() else []
        change.files[path] = FileChange(path=path, status="untracked", added=len(lines))
        if lines:
            change.ranges[path] = [(1, len(lines))]
            change.added_lines[path] = lines

    return change


def changed_paths_since(repo: Path, commit: str) -> set[str]:
    """Cheap path-only change set from a commit to the working tree (inclusive)."""
    names: set[str] = set()
    for _status, path, old_path in parse_name_status(
        git(repo, "diff", *DIFF_SAFETY, "-M", "--name-status", "-z", commit)
    ):
        names.add(path)
        if old_path:
            names.add(old_path)
    names.update(untracked_paths(repo))
    return names


# ------------------------------------------------------------------- selection


def iter_code_files(repo: Path, model: Model) -> list[str]:
    out: list[str] = []
    extensions = model.code_extensions
    for root in model.config.get("coverage_roots") or []:
        base = repo / str(root)
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and path.suffix in extensions:
                out.append(str(path.relative_to(repo)))
    return out


def select_report(repo: Path, reports: list[dict], explicit: str | None = None) -> dict:
    """Choose the current report and say why. Explicit selection always wins."""
    if explicit is not None:
        if not explicit.strip():
            fail("empty report id; pass --report <id> or omit it")
        # C-067: the flag takes an id, but a report's file path names it too.
        by_file = Path(explicit.strip()).name if explicit.strip().endswith((".yaml", ".yml")) else None
        for report in reports:
            if report.get("id") == explicit or (
                by_file and Path(str(report.get("_file") or "")).name == by_file
            ):
                return {"report": report, "reason": "explicit", "ambiguous": False, "alternatives": [], "unresolved": []}
        fail(f"no report with id {explicit!r}; pass the id (for example R-001) or the report's file path")

    reachable: set[str] = set()
    raw = git_ok(repo, "rev-list", "HEAD") or ""
    reachable = {line.strip() for line in raw.splitlines() if line.strip()}

    candidates: list[tuple[int, dict]] = []
    unresolved: list[str] = []
    for report in reports:
        base = report.get("base")
        if not base:
            continue
        sha = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
        if sha is None or sha.strip() not in reachable:
            unresolved.append(str(report.get("id")))
            continue
        when = git_ok(repo, "show", "-s", "--format=%ct", sha.strip())
        try:
            candidates.append((int((when or "0").strip() or 0), report))
        except ValueError:
            continue

    if not candidates:
        fallback = reports[-1] if reports else None
        return {
            "report": fallback,
            "reason": "filename-fallback" if fallback else "none",
            "ambiguous": False,
            "alternatives": [],
            "unresolved": unresolved,
        }

    newest = max(when for when, _report in candidates)
    ties = [report for when, report in candidates if when == newest]
    unfinished = [report for report in ties if report.get("status") in {"in-progress", "partial"}]
    chosen = (unfinished or ties)[-1]
    alternatives = [report.get("id") for report in ties if report is not chosen]
    return {
        "report": chosen,
        "reason": "newest-base",
        "ambiguous": len(ties) > 1,
        "alternatives": alternatives,
        "unresolved": unresolved,
    }


def report_spec(report: dict | None) -> str | None:
    """The task range a report locks in: base..head, else base..worktree."""
    if not report or not report.get("base"):
        return None
    base = str(report["base"])
    head = report.get("head")
    if isinstance(head, str) and head.strip():
        return f"{base}..{head.strip()}"
    return f"{base}..{WORKDIR}"


def report_source(model: Model, report: dict) -> Path:
    """The report's YAML file, constrained to `system/reports/`."""
    relative = report.get("_file")
    if not isinstance(relative, str) or not relative.strip():
        fail(f"report {report.get('id')!r} has no source file{report_check_hint(report)}")
    path = (model.dir / relative).resolve()
    reports_dir = (model.dir / "reports").resolve()
    if path.parent != reports_dir and reports_dir not in path.parents:
        fail(f"report {report.get('id')!r} is outside the reports directory{report_check_hint(report, path)}")
    if not path.is_file():
        fail(f"report file not found: {path}{report_check_hint(report, path)}")
    return path


def task_review_change(repo: Path, model: Model, change: Change, report: dict | None) -> Change:
    """The change a review answer is stored against.

    An answer belongs to the task, not to the scope a reader used to look at it.
    A pane that shows the worktree therefore binds the same dispositions the
    Tasks tab wrote for `base..workdir`, instead of reporting every one of them
    stale. With no locked task range, the viewed change is the only honest basis.
    """
    spec = report_spec(report)
    if spec is None or spec == change.spec:
        return change
    try:
        return collect_changes(repo, spec)
    except AriError:
        return change



def report_dispositions(report: dict | None) -> dict[str, dict]:
    """Valid disposition entries keyed by item, tolerating older report shapes.

    `verify` is the strict gate. The impact command stays useful on a model with
    a malformed disposition: the malformed row is ignored rather than crashing
    the pane, and `verify` names it.
    """
    if not isinstance(report, dict):
        return {}
    review = report.get("review")
    if not isinstance(review, dict):
        return {}
    entries = review.get("dispositions")
    if not isinstance(entries, list):
        return {}
    out: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item = entry.get("item")
        status = entry.get("status")
        note = entry.get("note")
        if not isinstance(item, str) or not item.strip():
            continue
        if status not in REVIEW_STATUSES:
            continue
        if note is not None and not isinstance(note, str):
            continue
        if status in ("unaffected", "out-of-scope") and not (note or "").strip():
            continue
        out[item.strip()] = entry
    return out


def line_digest(lines: list[str]) -> str:
    digest = hashlib.sha256()
    for line in lines:
        digest.update(line.encode("utf-8", "replace"))
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def behavior_fingerprint_evidence(node: dict) -> dict:
    """The behavior statements a review answer depends on (C-148).

    Stamp bookkeeping (`generated_at`, `stamp`, `stamp_digest`) and pane
    organization (`title`, `group`, `order`) are deliberately absent: editing
    them cannot make a claim true or false. Claims, anchors, scoped files,
    invariants, failure modes, state, dependencies, and surface links stay in.
    """
    state = node.get("state")
    return {
        "l0": str(node.get("l0") or ""),
        "files": sorted(node_paths(node)),
        "l1": node.get("l1") or [],
        "invariants": node.get("invariants") or [],
        "failure_modes": node.get("failure_modes") or [],
        "state": state if isinstance(state, dict) else {},
        "depends_on": sorted(str(item) for item in node.get("depends_on") or []),
        "surfaces": sorted(str(item) for item in node.get("surfaces") or []),
    }


def surface_fingerprint_evidence(surface: dict) -> dict:
    """The surface definition a copy answer depends on (C-148).

    `note` and `title` annotate the card; they are not the shipped-copy claim.
    The file and key set are, because adding or removing a key changes what the
    answer covers.
    """
    return {
        "file": str(surface.get("file") or ""),
        "kind": str(surface.get("kind") or ""),
        "keys": sorted(str(key) for key in surface.get("keys") or []),
        "locales": surface.get("locales"),
    }


def fingerprint_records(change: Change, model: Model, file_keys: dict[str, list[str]]) -> dict[str, dict]:
    """The per-file records shared by the review and item fingerprints (D-49).

    A record exists for every changed path a review answer could depend on:
    modeled files, surface files, code files, and string-resource files.
    """
    modeled = {path for node in model.nodes for path in node_paths(node)}
    surface_files = {str(surface["file"]) for surface in model.surfaces.values() if surface.get("file")}
    patterns = model.strings_patterns
    extensions = model.code_extensions

    relevant: set[str] = set()
    for path, record in change.files.items():
        candidates = {path, record.old_path}
        if any(candidate and candidate in modeled for candidate in candidates):
            relevant.add(path)
        elif any(candidate and candidate in surface_files for candidate in candidates):
            relevant.add(path)
        elif Path(path).suffix in extensions:
            relevant.add(path)
        elif any(fnmatch.fnmatch(path, pattern) for pattern in patterns):
            relevant.add(path)

    files: dict[str, dict] = {}
    for path in sorted(relevant):
        record = change.files[path]
        files[path] = {
            "status": record.status,
            "old_path": record.old_path,
            "added": len(change.added_lines.get(path) or []),
            "removed": len(change.removed_lines.get(path) or []),
            "added_digest": line_digest(change.added_lines.get(path) or []),
            "removed_digest": line_digest(change.removed_lines.get(path) or []),
            "ranges": change.ranges.get(path, []),
            "old_ranges": change.ranges.get(record.old_path or "", []),
            "keys": file_keys.get(path, []),
        }
    return files


def review_fingerprint(repo: Path, change: Change, model: Model, file_keys: dict[str, list[str]] | None = None) -> str:
    """A content-sensitive identity for the review-relevant part of a diff.

    A disposition is current only while this fingerprint and the range agree.
    A worktree review therefore goes stale when the reviewed code changes, while
    an unrelated README edit does not invalidate it.
    """
    file_keys = file_keys if file_keys is not None else resource_diff(repo, change, model.strings_patterns).keys
    files = fingerprint_records(change, model, file_keys)
    canonical = json.dumps({"spec": change.spec, "files": files}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


@dataclass
class ItemInputs:
    """The slice of a change one review item answers for (D-49).

    `paths` are the changed files that produced the item's reasons; `key_lines`
    holds one `(key, path, digest)` triple per changed string key the item
    owns, where the digest covers only the changed lines that name the key —
    so re-editing an owned key's value reopens the answer while a neighbouring
    key's edit does not. `records` is the shared per-file record material of
    that change. `model` carries the item's behavior/surface statements, minus
    stamp metadata and copy annotations (C-148).
    """

    paths: set[str] = field(default_factory=set)
    key_lines: set[tuple[str, str, str]] = field(default_factory=set)
    records: dict = field(default_factory=dict)
    model: dict[str, dict] = field(default_factory=dict)


def item_fingerprint(change: Change, inputs: ItemInputs) -> str:
    """The content identity of one review item's slice of `change` (D-49).

    Same per-file records as `review_fingerprint`, restricted to the item's own
    paths, plus the changed lines naming the string keys it owns — so an edit
    that never touched either leaves the item's answer current. The model slice
    makes a claim edit reopen the answer while `stamp --pending` does not
    (C-148). Fingerprints written before the model slice existed simply miss
    the new value and can be replayed with `--reaffirm-stale`.
    """
    files = {
        path: inputs.records[path]
        for path in sorted(inputs.paths)
        if path in inputs.records
    }
    material = {"spec": change.spec, "files": files, "keys": sorted(inputs.key_lines)}
    if inputs.model:
        material["model"] = inputs.model
    canonical = json.dumps(
        material,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def bind_disposition(
    target: dict,
    dispositions: dict[str, dict],
    task_fingerprint: str,
    view_fingerprint: str,
    task_spec: str,
    view_spec: str,
    task_item_fingerprint: str | None = None,
    view_item_fingerprint: str | None = None,
) -> None:
    """Attach the report's answer for one review item, and whether it is current.

    `basis` on the stored answer says which change it was written against. New
    answers name it; older answers are inferred from their range, so an existing
    model does not need a migration pass. When a task range exists, an answer
    written there stays current in a worktree view of the same content.

    An answer that carries `item_fingerprint` (D-49) is current while the range
    rule holds *and* the item's own slice of the diff still hashes the same, so
    an unrelated edit no longer reopens it. Answers stored before the field
    existed keep the whole-review fingerprint rule.
    """
    key = str(target.get("review_key") or "")
    raw = dispositions.get(key)
    if raw is None:
        target["disposition"] = None
        target["disposition_stale"] = False
        return
    target["disposition"] = {
        field: raw.get(field)
        for field in (
            "item", "status", "note", "at", "range", "fingerprint", "item_fingerprint", "basis",
        )
        if raw.get(field) is not None
    }
    recorded_range = raw.get("range")
    recorded_fingerprint = raw.get("fingerprint")
    recorded_item_fingerprint = raw.get("item_fingerprint")
    basis = raw.get("basis")

    def fingerprint_matches(expected_item: str | None, expected_review: str) -> bool:
        if isinstance(recorded_item_fingerprint, str):
            return recorded_item_fingerprint == expected_item
        return recorded_fingerprint == expected_review

    if basis == "view":
        current = recorded_range == view_spec and fingerprint_matches(
            view_item_fingerprint, view_fingerprint)
    elif basis == "task":
        current = recorded_range == task_spec and fingerprint_matches(
            task_item_fingerprint, task_fingerprint)
    elif recorded_range == task_spec:
        current = fingerprint_matches(task_item_fingerprint, task_fingerprint)
    elif view_spec != task_spec and recorded_range == view_spec:
        current = fingerprint_matches(view_item_fingerprint, view_fingerprint)
    else:
        current = False
    target["disposition_stale"] = not current


def review_summary(
    items: list[dict],
    report: dict | None,
    spec: str,
    fingerprint: str,
) -> dict:
    required = [item for item in items if item["required"]]
    optional = [item for item in items if not item["required"]]
    answered = [item for item in required if item.get("disposition") and not item.get("disposition_stale")]
    optional_answered = [item for item in optional if item.get("disposition") and not item.get("disposition_stale")]
    unanswered = [item["key"] for item in required if not (item.get("disposition") and not item.get("disposition_stale"))]
    stale = [item["key"] for item in items if item.get("disposition_stale")]
    optional_by_kind: dict[str, int] = {}
    for item in optional:
        kind = str(item.get("kind") or "?")
        optional_by_kind[kind] = optional_by_kind.get(kind, 0) + 1
    return {
        "report": report.get("id") if isinstance(report, dict) else None,
        "range": spec,
        "fingerprint": fingerprint,
        "required_total": len(required),
        "required_answered": len(answered),
        "optional_total": len(optional),
        "optional_answered": len(optional_answered),
        "optional_by_kind": optional_by_kind,
        "unanswered": unanswered,
        "stale": stale,
        "reconciled": not unanswered,
        "items": items,
    }


def resolve_scope(repo: Path, model: Model, scope: str, report_id: str | None, spec: str | None) -> tuple[Change, dict]:
    selection = select_report(repo, model.reports, report_id)
    if spec:
        change = collect_changes(repo, spec)
        return change, {"scope": "explicit", "report": after_locked_report(repo, selection, change, report_id)}
    if scope == "task":
        selected = selection.get("report")
        task_spec = report_spec(selected)
        if task_spec is None:
            fail("no task report with a base commit; pass --report or an explicit range like A..B")
        if selection.get("reason") == "filename-fallback":
            fail(
                f"report {selected.get('id')!r}'s base is not on HEAD's history; "
                "pass --report with a reachable base or an explicit A..B range"
            )
        change = collect_changes(repo, task_spec)
        return change, {"scope": "task", "report": selection}
    change = collect_changes(repo, "HEAD")
    return change, {"scope": "worktree", "report": after_locked_report(repo, selection, change, report_id)}


def after_locked_report(repo: Path, selection: dict, change: Change, explicit: str | None) -> dict:
    """Drop an auto-selected report whose locked head precedes the viewed change.

    C-080: once `stamp --report` locks a report at its head, a diff that starts
    at that head or later is a new task. Binding the old report's answers to it
    would count another change's review as this one's. An explicit `--report`
    is the reader's call and is kept.
    """
    report = selection.get("report")
    head = report.get("head") if isinstance(report, dict) else None
    if explicit is not None or not isinstance(head, str) or not head.strip():
        return selection
    if git_ok(repo, "merge-base", "--is-ancestor", head.strip(), change.base) is None:
        return selection
    return {
        "report": None,
        "reason": "after-locked-report",
        "ambiguous": False,
        "alternatives": [],
        "unresolved": selection.get("unresolved", []),
        "previous": report.get("id"),
        "previous_head": head.strip(),
    }


def worktree_has_code_change(repo: Path, model: Model) -> bool:
    """Whether HEAD..worktree touches anything outside the model directory."""
    try:
        model_prefix = model.dir.resolve().relative_to(repo.resolve()).as_posix().rstrip("/") + "/"
    except ValueError:
        model_prefix = None
    return any(
        not (model_prefix and path.startswith(model_prefix))
        for path in changed_paths_since(repo, "HEAD")
    )


# ------------------------------------------------------------------------ verify


def head_reachable(repo: Path) -> set[str]:
    """Every commit on HEAD's history; empty when the branch is unborn."""
    head_text = git_ok(repo, "rev-parse", "--verify", "--quiet", "HEAD")
    if head_text is None or not head_text.strip():
        return set()
    reachable = {head_text.strip()}
    for line in (git_ok(repo, "rev-list", "HEAD") or "").splitlines():
        if line.strip():
            reachable.add(line.strip())
    return reachable


def resolve_reachable_commit(repo: Path, reachable: set[str], value: str) -> str | None:
    """A short or full sha naming a member of `reachable`, or None."""
    candidate = value.strip().lower()
    if candidate in reachable:
        return candidate
    if len(candidate) >= 7 and all(char in "0123456789abcdef" for char in candidate):
        for sha in reachable:
            if sha.startswith(candidate):
                return sha
        return None
    resolved = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}")
    if resolved and resolved.strip() in reachable:
        return resolved.strip()
    return None


def report_list(container: dict, key: str, label: str, errors: list[str]) -> list:
    """`container[key]` when it is a list (absent or null is empty); any other
    shape appends one error naming the field and yields nothing to iterate, so
    a string is never walked character by character (C-190)."""
    value = container.get(key)
    if value is None:
        return []
    if isinstance(value, list):
        return value
    errors.append(f"{label}.{key} must be a list, got {type(value).__name__}")
    return []


def validate_report(repo: Path, model: Model, report: dict, reachable: set[str] | None = None) -> list[str]:
    """Structural errors for one task report; `verify` runs it per report.

    Extracted so `report check` can apply the same rules to a single file —
    including one that is not the selected report — with the same messages and
    ordering the inline loop produced.
    """
    errors: list[str] = []
    if reachable is None:
        reachable = head_reachable(repo)
    by_id = model.by_id()
    surfaces = model.surfaces
    finding_ids = {finding.get("id") for finding in model.findings if finding.get("id")}

    report_id = report.get("id")
    if report.get("kind") not in {"fix", "feature", "chore", "refactor", "docs", "survey"}:
        errors.append(f"{report_id}: unknown report kind {report.get('kind')!r}")
    if report.get("status") not in {"in-progress", "partial", "done", "abandoned"}:
        errors.append(f"{report_id}: unknown report status {report.get('status')!r}")
    if not report.get("title"):
        errors.append(f"{report_id}: missing title")
    head = report.get("head")
    if head is not None:
        if not isinstance(head, str) or not head.strip():
            errors.append(f"{report_id}: head must be a non-empty commit string")
        elif resolve_reachable_commit(repo, reachable, head) is None:
            errors.append(f"{report_id}: head {head!r} is not a commit on this HEAD's history")
    summary = report.get("summary") or {}
    if not isinstance(summary, dict):
        errors.append(f"{report_id}: summary must be a mapping")
        summary = {}
    if report.get("before") is not None and not isinstance(report.get("before"), str):
        errors.append(f"{report_id}: before is not a string")
    # C-190: every list a report iterates is type-checked first, so a
    # plausible-but-wrong shape is a validation error, never a traceback.
    for index, group in enumerate(report_list(summary, "what_changed", f"{report_id}: summary", errors)):
        if not isinstance(group, dict):
            errors.append(
                f"{report_id}: summary.what_changed[{index}]: expected a {{title, items}} group, "
                f"got {type(group).__name__} {str(group)[:40]!r}"
            )
            continue
        if not isinstance(group.get("title"), str):
            errors.append(
                f"{report_id}: summary.what_changed[{index}].title: expected a string "
                "(each entry is `{title: <group>, items: [<change>]}`; or use "
                f"`ariadne report set {report_id} summary.what_changed --group <title> <text>`)"
            )
        for item_index, item in enumerate(
            report_list(group, "items", f"{report_id}: summary.what_changed[{index}]", errors)
        ):
            if not isinstance(item, str):
                errors.append(
                    f"{report_id}: summary.what_changed[{index}].items[{item_index}]: "
                    f"expected a string, got {type(item).__name__} {str(item)[:40]!r}"
                )
    for key in ("verification", "residuals"):
        for index, item in enumerate(report_list(summary, key, f"{report_id}: summary", errors)):
            if not isinstance(item, str):
                errors.append(
                    f"{report_id}: summary.{key}[{index}]: expected a string, "
                    f"got {type(item).__name__} {str(item)[:40]!r}"
                )
    manual = summary.get("manual_qa")
    if manual is not None:
        if not isinstance(manual, dict):
            errors.append(f"{report_id}: manual_qa must be a mapping")
        else:
            if manual.get("status") not in {"pending", "done", "not-needed"}:
                errors.append(
                    f"{report_id}: manual_qa status {manual.get('status')!r} is not pending, done, or not-needed"
                )
            if manual.get("notes") is not None and not isinstance(manual.get("notes"), str):
                errors.append(f"{report_id}: manual_qa notes must be a string")
            steps = manual.get("steps")
            if steps is not None:
                if not isinstance(steps, list):
                    errors.append(f"{report_id}: manual_qa steps must be a list")
                else:
                    for index, step in enumerate(steps):
                        if not isinstance(step, str):
                            errors.append(
                                f"{report_id}: summary.manual_qa.steps[{index}]: manual_qa step is not a string "
                                f"(expected a string, got {type(step).__name__} {str(step)[:40]!r})"
                            )
    survey_area_ids: set[str] = set()
    survey = report.get("survey")
    if survey is not None:
        if not isinstance(survey, dict):
            errors.append(f"{report_id}: survey must be a mapping")
        else:
            coverage = survey.get("coverage")
            if coverage is not None and coverage not in SURVEY_COVERAGE:
                errors.append(
                    f"{report_id}: survey coverage {coverage!r} is not one of {', '.join(SURVEY_COVERAGE)}"
                )
            areas = survey.get("areas")
            if areas is not None and not isinstance(areas, list):
                errors.append(f"{report_id}: survey.areas must be a list")
            elif areas:
                for index, area in enumerate(areas):
                    if not isinstance(area, dict):
                        errors.append(
                            f"{report_id}: survey.areas[{index}]: expected an {{id, status}} mapping, "
                            f"got {type(area).__name__}"
                        )
                        continue
                    area_id = area.get("id")
                    if not isinstance(area_id, str) or not area_id.strip():
                        errors.append(f"{report_id}: survey area has no id")
                        continue
                    area_id = area_id.strip()
                    if area_id in survey_area_ids:
                        errors.append(f"{report_id}: duplicate survey area {area_id}")
                    survey_area_ids.add(area_id)
                    if area.get("status") not in SURVEY_AREA_STATUSES:
                        errors.append(
                            f"{report_id}: survey area {area_id} status {area.get('status')!r} "
                            f"is not one of {', '.join(SURVEY_AREA_STATUSES)}"
                        )
                    for key in ("title", "note"):
                        value = area.get(key)
                        if value is not None and not isinstance(value, str):
                            errors.append(f"{report_id}: survey area {area_id} {key} must be a string")
                    area_nodes = area.get("nodes")
                    if area_nodes is not None and not isinstance(area_nodes, list):
                        errors.append(f"{report_id}: survey area {area_id} nodes must be a list")
                    else:
                        for node_id in area_nodes or []:
                            if not isinstance(node_id, str) or not node_id.strip():
                                errors.append(
                                    f"{report_id}: survey area {area_id} node entries must be non-empty strings"
                                )
                                continue
                            if node_id not in by_id:
                                errors.append(f"{report_id}: survey area {area_id} names unknown node {node_id}")
    review = report.get("review")
    if review is not None:
        if not isinstance(review, dict):
            errors.append(f"{report_id}: review must be a mapping")
        else:
            entries = review.get("dispositions")
            if entries is not None and not isinstance(entries, list):
                errors.append(f"{report_id}: review.dispositions must be a list")
            elif entries:
                seen_items: set[str] = set()
                for index, entry in enumerate(entries):
                    if not isinstance(entry, dict):
                        errors.append(
                            f"{report_id}: review.dispositions[{index}]: expected an "
                            f"{{item, status, note}} mapping, got {type(entry).__name__}"
                        )
                        continue
                    item = entry.get("item")
                    if not isinstance(item, str) or not item.strip():
                        errors.append(f"{report_id}: review disposition has no item")
                        continue
                    item = item.strip()
                    if item in seen_items:
                        errors.append(f"{report_id}: duplicate review disposition for {item}")
                    seen_items.add(item)
                    kind, separator, ident = item.partition(":")
                    if separator != ":" or not ident or kind not in REVIEW_ITEM_KINDS:
                        errors.append(
                            f"{report_id}: review item {item!r} must be behavior:<id>, surface:<id>, "
                            "missing-surface:<path>, gap:<path>, or area:<id>"
                        )
                    elif kind == "behavior" and ident not in by_id:
                        errors.append(f"{report_id}: review item names unknown behavior {ident}")
                    elif kind == "surface" and ident not in surfaces:
                        errors.append(f"{report_id}: review item names unknown surface {ident}")
                    elif kind == "area" and ident not in survey_area_ids:
                        errors.append(f"{report_id}: review item names unknown survey area {ident}")
                    elif kind in {"missing-surface", "gap"}:
                        candidate = Path(ident)
                        if candidate.is_absolute() or ".." in candidate.parts:
                            errors.append(f"{report_id}: review item path escapes the repository: {ident}")
                    status = entry.get("status")
                    if status not in REVIEW_STATUSES:
                        errors.append(
                            f"{report_id}: review status {status!r} is not one of {', '.join(REVIEW_STATUSES)}"
                        )
                    note = entry.get("note")
                    if note is not None and not isinstance(note, str):
                        errors.append(f"{report_id}: review note for {item} must be a string")
                    elif not (note or "").strip():
                        if status == "unaffected":
                            errors.append(f"{report_id}: unaffected review item {item} needs a reason in note")
                        elif status == "out-of-scope":
                            errors.append(f"{report_id}: out-of-scope review item {item} needs a note naming the owning task")
                    for key in ("at", "range", "fingerprint", "item_fingerprint"):
                        if entry.get(key) is not None and not isinstance(entry.get(key), str):
                            errors.append(f"{report_id}: review {key} for {item} must be a string")
    behaviors = report.get("behaviors")
    if behaviors is not None and not isinstance(behaviors, dict):
        errors.append(f"{report_id}: behaviors must be a mapping")
        behaviors = {}
    for key in ("touched", "relevant"):
        for index, node_id in enumerate(report_list(behaviors or {}, key, f"{report_id}: behaviors", errors)):
            if not isinstance(node_id, str) or not node_id.strip():
                errors.append(
                    f"{report_id}: behaviors.{key}[{index}]: expected a non-empty string, "
                    f"got {type(node_id).__name__}"
                )
                continue
            if node_id not in by_id:
                errors.append(f"{report_id}: unknown {key} node {node_id}")
    report_findings = report.get("findings")
    if report_findings is not None and not isinstance(report_findings, list):
        errors.append(f"{report_id}: findings must be a list")
        report_findings = []
    for finding_id in report_findings or []:
        if not isinstance(finding_id, str) or not finding_id.strip():
            errors.append(f"{report_id}: findings entries must be non-empty strings")
            continue
        if finding_id not in finding_ids:
            errors.append(f"{report_id}: unknown finding {finding_id}")
    return errors


def verify_model(repo: Path, model: Model) -> dict:
    """Deterministic structural validation plus needs-review state.

    This proves *structure*: anchors resolve, ids are consistent, surfaces
    exist, reports are shaped, and nodes are/are not stale. It never proves a
    claim is semantically true.
    """
    errors: list[str] = []
    warnings: list[str] = []
    info: list[str] = []

    nodes = model.nodes
    surfaces = model.surfaces
    config = model.config
    by_id = model.by_id()

    counts = Counter(node["id"] for node in nodes)
    for node_id, count in counts.items():
        if count > 1:
            errors.append(f"duplicate node id: {node_id}")

    report_ids: set[str] = set()
    for report_entry in model.reports:
        report_entry_id = report_entry.get("id")
        if not isinstance(report_entry_id, str) or not report_entry_id.strip():
            continue
        if report_entry_id in report_ids:
            # C-86: two reports sharing an id silently shadow each other —
            # every id-keyed lookup resolves first-match by filename.
            errors.append(f"duplicate report id: {report_entry_id}")
        report_ids.add(report_entry_id)

    def check_retirement(owner_id: str, entry: dict, known_targets: dict, target_kind: str) -> bool:
        """Validate optional status/retired_by/replaced_by; returns True when retired."""
        status = entry.get("status")
        if status is not None and status not in RETIREMENT_STATUSES:
            errors.append(
                f"{owner_id}: unknown status {status!r}; expected one of {', '.join(RETIREMENT_STATUSES)}"
            )
            return False
        if status != "retired":
            return False
        retired_by = entry.get("retired_by")
        if not isinstance(retired_by, str) or not retired_by.strip():
            errors.append(f"{owner_id}: status retired needs retired_by set to a report id")
        elif retired_by.strip() not in report_ids:
            errors.append(f"{owner_id}: retired_by names unknown report {retired_by!r}")
        replaced_by = entry.get("replaced_by")
        if replaced_by is not None:
            targets = [replaced_by] if isinstance(replaced_by, str) else replaced_by
            if not isinstance(targets, list) or not targets:
                errors.append(f"{owner_id}: replaced_by must be a {target_kind} id or list of ids")
            else:
                for target_id in targets:
                    if not isinstance(target_id, str) or not target_id.strip():
                        errors.append(f"{owner_id}: replaced_by entries must be non-empty strings")
                    elif target_id.strip() not in known_targets:
                        errors.append(f"{owner_id}: replaced_by names unknown {target_kind} {target_id!r}")
        return True

    strings_file = repo / config["strings_file"] if config.get("strings_file") else None
    strings_glob = config.get("strings_glob")
    prefs_file = repo / config["prefs_file"] if config.get("prefs_file") else None

    # One HEAD listing and one worktree diff, reused for every node's staleness.
    head_text = git_ok(repo, "rev-parse", "--verify", "--quiet", "HEAD")
    unborn = head_text is None or not head_text.strip()
    if unborn:
        warnings.append("repository has no commits: generated_at and staleness are not checked")
    reachable = head_reachable(repo)
    since_cache: dict[str, set[str]] = {}

    def resolve_reachable(value: str) -> str | None:
        """A short or full sha naming an ancestor of HEAD, or None."""
        return resolve_reachable_commit(repo, reachable, value)

    def changed_since(commit: str) -> set[str]:
        if commit not in since_cache:
            since_cache[commit] = changed_paths_since(repo, commit)
        return since_cache[commit]

    stale: dict[str, list[str]] = {}
    stale_detail: dict[str, dict] = {}
    pending: dict[str, list[str]] = {}
    off_history: dict[str, dict] = {}
    # Anchors whose symbol still resolves exactly once but whose range moved:
    # advisory data for the pane and `anchor --fix`, never review debt by itself.
    drifted: dict[str, list[dict]] = {}
    # One `git show` per (commit, path), shared by every drifted anchor on it.
    shown_lines: dict[tuple[str, str], list[str] | None] = {}
    pending_ok: dict[str, bool] = {}

    def git_show_lines(sha: str, path: str) -> list[str] | None:
        key = (sha, path)
        if key not in shown_lines:
            text = git_ok(repo, "show", f"{sha}:{path}")
            shown_lines[key] = text.splitlines() if text is not None else None
        return shown_lines[key]

    # Files changed in the worktree since HEAD: the part of a node's staleness
    # that is this session's uncommitted work, not yesterday's commits.
    worktree_paths = changed_since("HEAD") if not unborn else set()
    for node in nodes:
        node_id = node["id"]
        if check_retirement(node_id, node, by_id, "node"):
            for key in ("title", "l0"):
                if not node.get(key):
                    errors.append(f"{node_id}: missing {key}")
            continue
        for key in ("title", "l0", "generated_at"):
            if not node.get(key):
                errors.append(f"{node_id}: missing {key}")
        if not node.get("l1"):
            warnings.append(f"{node_id}: no l1 claims")
        else:
            for index, claim in enumerate(node["l1"], 1):
                # The plural key is invariants-only; on a claim it reads as
                # "no anchor" without naming the actual mistake, and next to a
                # real `anchor:` it is silently ignored — flag it either way.
                if claim.get("anchors"):
                    errors.append(
                        f"{node_id}: claim {index} uses `anchors:`; claims take a single "
                        f"`anchor:` ({str(claim.get('claim') or '')[:60]!r})"
                    )
                if not str(claim.get("anchor") or "").strip():
                    if not claim.get("anchors"):
                        report_text = str(claim.get("claim") or "")[:60]
                        errors.append(f"{node_id}: claim {index} has no anchor: {report_text!r}")
                kind = claim.get("kind")
                if kind is not None and kind not in CLAIM_KINDS:
                    warnings.append(
                        f"{node_id}: claim {index} has unknown kind {kind!r}; "
                        f"expected one of {', '.join(CLAIM_KINDS)}"
                    )
        for index, failure in enumerate(node.get("failure_modes") or [], 1):
            if isinstance(failure, dict) and failure.get("anchor") and failure.get("anchors"):
                errors.append(
                    f"{node_id}: failure mode {index} has both `anchor:` and "
                    "`anchors:`; pick one"
                )
        claim_count = len(node.get("l1") or [])
        # C-115: a deliberate overage is acknowledged with claim_budget:
        # {limit: N, note: "why"} — the note is the record of the decision, so
        # the warning only fires past the declared limit.
        claim_budget = node.get("claim_budget")
        declared_limit = CLAIM_BUDGET
        if claim_budget is not None:
            if (
                isinstance(claim_budget, dict)
                and isinstance(claim_budget.get("limit"), int)
                and not isinstance(claim_budget.get("limit"), bool)
            ):
                declared_limit = claim_budget["limit"]
            else:
                errors.append(
                    f"{node_id}: claim_budget must be a mapping with an integer "
                    "`limit:` (and a `note:` saying why the overage is deliberate)"
                )
        if claim_count > declared_limit:
            warnings.append(
                f"{node_id}: {claim_count} claims, over the {declared_limit}-claim budget; "
                # C-170: name all three exits — a component cannot always split.
                "split a component, narrow the behavior, or declare "
                "claim_budget: {limit, note} if the overage is deliberate"
            )
        level = node.get("level")
        if level is not None and level not in {"flow", "component"}:
            errors.append(f"{node_id}: unknown level {level!r}; expected flow or component")
        parent = node.get("parent")
        if parent is not None:
            if str(parent) not in by_id:
                errors.append(f"{node_id}: unknown parent {parent}")
            elif is_retired(by_id.get(str(parent))):
                warnings.append(f"{node_id}: parent {parent} is retired")
        title = str(node.get("title") or "")
        if len(title) > 55:
            warnings.append(f"{node_id}: title is {len(title)} chars, aim for under 55")
        for rel in node.get("files") or []:
            if isinstance(rel, dict):
                if set(rel) - {"path", "note", "reason"}:
                    errors.append(
                        f"{node_id}: files mapping knows only path/note/reason, "
                        f"got {sorted(set(rel) - {'path', 'note', 'reason'})}"
                    )
                for key in ("path", "note", "reason"):
                    if key in rel and not isinstance(rel[key], str):
                        errors.append(f"{node_id}: files mapping {key} must be a string")
                if not isinstance(rel.get("path"), str) or not rel["path"].strip():
                    errors.append(f"{node_id}: files mapping without a path")
                    continue
                rel = rel["path"]
            target = anchor_target(repo, str(rel))
            if target is None:
                errors.append(f"{node_id}: file escapes the repository {rel}")
            elif not target.is_file():
                errors.append(f"{node_id}: missing file {rel}")
        for item in node_evidence(node):
            anchor = item["anchor"]
            state = symbol_anchor_state(repo, item)
            if state["status"] == "ignored":
                warnings.append(f"{node_id}: {state['ignore']}")
            if state["status"] in {"absent", "ignored"}:
                problem = check_anchor(repo, anchor)
                if problem:
                    errors.append(f"{node_id}: {anchor}: {problem}")
                continue
            if pending_stamp_current(repo, node, pending_ok) and state["status"] == "ok":
                # The node's content was verified against this worktree. Only
                # `ok` items are attested: a drifted or failed anchor on a
                # pending node is something the fix refused, and suppressing it
                # would hide exactly what still needs a human.
                continue
            name = state["symbol"]
            spans = state["spans"]
            if state["status"] == "ok":
                # In-span is not enough: lines can move inside the symbol
                # (C-11/C-36: interior drift). The repair measures where the
                # generated_at text landed; a different range, or tracked
                # text that is simply gone from the span, means drift. When
                # history cannot be measured the anchor keeps its pass.
                repair = anchor_repair(repo, node, item, show_lines=git_show_lines)
                if repair.get("in_place") or repair.get("unmeasurable"):
                    continue
                state["status"] = "drifted"
                state["span"] = spans[0]
            elif state["status"] == "drifted":
                repair = anchor_repair(repo, node, item, show_lines=git_show_lines)
            if state["status"] == "drifted":
                span_start, span_end = state["span"]
                if repair.get("to"):
                    suggestion = f" -> {repair['to']} (symbol {name})"
                else:
                    suggestion = f" (symbol {name} at {state['path']}:{span_start}-{span_end}; {repair.get('error', 're-anchor by hand')})"
                warnings.append(f"{node_id}: anchor drifted: {anchor}{suggestion}")
                entry = {"anchor": anchor, "symbol": name, "to": repair.get("to")}
                if repair.get("error"):
                    entry["repair_error"] = repair["error"]
                drifted.setdefault(node_id, []).append(entry)
                continue
            # `failed`: the symbol itself cannot be resolved uniquely, so the
            # claim cannot be located — today's structural error plus why.
            note = state["note"]
            if state["problem"]:
                detail = state["problem"]
            elif spans:
                detail = f"symbol {name} is ambiguous ({len(spans)} declarations)"
            else:
                hint = ""
                if "." in name or "::" in name:
                    bare = name.split(".")[-1].split("::")[-1]
                    hint = f" (use the bare declaration name, e.g. {bare!r}, not a qualified path)"
                else:
                    hint = " (use the bare declaration name, not a qualified path)"
                detail = f"symbol {name} was not found in {state['path']}{hint}"
            if note not in detail:
                detail += f"; symbol {name} {note} in {state['path']}"
            errors.append(f"{node_id}: {anchor}: {detail}")

        for surface_id in node.get("surfaces") or []:
            if surface_id not in surfaces:
                errors.append(f"{node_id}: unknown surface {surface_id}")
            elif is_retired(surfaces.get(surface_id)):
                warnings.append(f"{node_id}: references retired surface {surface_id}")

        domain_of = node_id.split(".")[0]
        group = node.get("group")
        if group:
            declared = {
                declaration.get("id")
                for domain in (config.get("domains") or []) if domain.get("id") == domain_of
                for declaration in (domain.get("groups") or [])
            }
            if group not in declared:
                errors.append(f"{node_id}: unknown group {group!r} for domain {domain_of}")
        if node.get("order") is not None and not isinstance(node.get("order"), int):
            errors.append(f"{node_id}: order must be an integer")

        for dependency in node.get("depends_on") or []:
            if dependency not in by_id:
                errors.append(f"{node_id}: unknown dependency {dependency}")
            elif is_retired(by_id.get(dependency)):
                warnings.append(f"{node_id}: depends_on retired node {dependency}")

        if prefs_file is not None and prefs_file.is_file():
            prefs_text = prefs_file.read_text(encoding="utf-8", errors="replace")
            for symbol in (node.get("state") or {}).get("prefs") or []:
                if symbol not in prefs_text:
                    errors.append(f"{node_id}: pref symbol {symbol} not in {prefs_file.name}")

        stamp = node.get("stamp")
        pending_current = False
        if stamp is not None:
            if stamp not in STAMP_STATES:
                errors.append(f"{node_id}: unknown stamp {stamp!r}; expected one of {', '.join(STAMP_STATES)}")
            else:
                digest = node.get("stamp_digest")
                if not isinstance(digest, str) or not STAMP_DIGEST_RE.match(digest):
                    errors.append(
                        f"{node_id}: stamp pending needs a stamp_digest; "
                        f"run `ariadne stamp {node_id} --pending`"
                    )
                else:
                    current_digest = node_content_digest(repo, node)
                    if current_digest == digest:
                        pending_current = True
                    elif node_paths(node) & worktree_paths:
                        warnings.append(
                            f"{node_id}: pending stamp no longer matches the worktree; "
                            "re-review, then stamp it pending again"
                        )
                    else:
                        # C-135: the review's commit landed (or Git rewrote the
                        # bytes) — nothing is uncommitted, so `--pending` cannot
                        # re-record and plain `stamp` refuses the mismatch.
                        warnings.append(
                            f"{node_id}: pending stamp no longer matches the worktree "
                            "and its files are committed; re-review, then `ariadne stamp "
                            f"{node_id} --clear-pending` to drop the marker"
                        )
        elif node.get("stamp_digest") is not None:
            warnings.append(f"{node_id}: stamp_digest without stamp: pending; remove it or re-stamp")

        if unborn:
            if pending_current:
                pending[node_id] = sorted(node_paths(node))
            continue
        generated_at = str(node.get("generated_at") or "")
        commit = resolve_reachable(generated_at)
        if commit is None:
            # C-068: a squash merge or rebase leaves the stamp naming a commit
            # that still exists but is off HEAD's history. When the node's
            # files are byte-identical between that commit and the worktree,
            # the review still describes this content and `stamp` may move it.
            message = f"{node_id}: generated_at {generated_at or '(missing)'} is not a commit on this HEAD's history"
            orphan = (
                git_ok(repo, "rev-parse", "--verify", "--quiet", f"{generated_at.strip()}^{{commit}}")
                if generated_at.strip() else None
            )
            if orphan and orphan.strip():
                moved = sorted(node_paths(node) & changed_since(orphan.strip()))
                off_history[node_id] = {"commit": orphan.strip(), "unchanged": not moved, "changed": moved}
                if moved:
                    message += f"; {len(moved)} of its file(s) changed since then: re-review, then `ariadne stamp {node_id}`"
                else:
                    message += "; its files are unchanged since then: `ariadne stamp --all` moves the stamp to HEAD"
            else:
                off_history[node_id] = {"commit": None, "unchanged": False, "changed": []}
                if generated_at.strip():
                    message += f"; the commit is not in this clone: re-review, then `ariadne stamp {node_id}`"
            errors.append(message)
            continue
        touched = sorted(node_paths(node) & changed_since(commit))
        if pending_current:
            worktree_touched = sorted(set(touched) & worktree_paths)
            pending[node_id] = worktree_touched or touched
            if worktree_touched:
                warnings.append(
                    f"{node_id}: pending stamp; run `ariadne stamp {node_id}` after the commit"
                )
            else:
                warnings.append(
                    f"{node_id}: pending stamp but no uncommitted work; run `ariadne stamp {node_id}`"
                )
            continue
        if touched:
            stale[node_id] = touched
            stale_detail[node_id] = {
                "committed": sorted(set(touched) - worktree_paths),
                "worktree": sorted(set(touched) & worktree_paths),
            }

    # Per-surface state for the pane: which keys the model declares, which are
    # absent from the base strings file, and the worst locale coverage among
    # keys that do exist. The pane must not infer this from warning text.
    surface_state: dict[str, dict] = {}
    base_keys = None
    locale_keys = None
    for surface_id, surface in surfaces.items():
        if check_retirement(surface_id, surface, surfaces, "surface"):
            surface_state[surface_id] = {
                "keys": len(surface.get("keys") or []),
                "missing": [],
                "locales": None,
                "retired": True,
            }
            continue
        rel = surface.get("file")
        if rel:
            target = anchor_target(repo, str(rel))
            if target is None:
                errors.append(f"{surface_id}: surface file escapes the repository {rel}")
            elif not target.is_file():
                errors.append(f"{surface_id}: missing surface file {rel}")
        entry: dict = {"keys": len(surface.get("keys") or []), "missing": [], "locales": None}
        locale_present: int | None = None
        locale_total = 0
        weakest: str | None = None
        for key in surface.get("keys") or []:
            if strings_file is None or not strings_file.is_file():
                errors.append(f"{surface_id}: string key {key} cannot be checked (no strings_file declared)")
                continue
            if base_keys is None:
                base_keys = read_resources(repo, config["strings_file"])
            if len(base_keys.get(key, [])) > 1:
                errors.append(f"{surface_id}: ambiguous string key: {key}")
                entry["missing"].append(key)
                continue
            if key not in base_keys:
                errors.append(f"{surface_id}: string key not found: {key}")
                entry["missing"].append(key)
                continue
            if strings_glob:
                if locale_keys is None:
                    locale_keys = [
                        {k for k, records in read_resources(repo, str(path.relative_to(repo))).items() if len(records) == 1}
                        for path in sorted(repo.glob(strings_glob)) if path.is_file()
                    ]
                present, total = sum(key in keys for keys in locale_keys), len(locale_keys)
                if total and present < total:
                    warnings.append(
                        f"{surface_id}: key {key} is in {present}/{total} locale files"
                    )
                if total:
                    locale_total = max(locale_total, total)
                    if locale_present is None or present < locale_present:
                        locale_present, weakest = present, key
        if locale_present is not None:
            entry["locales"] = {"present": locale_present, "total": locale_total, "weakest": weakest}
        surface_state[surface_id] = entry

    finding_ids: set[str] = set()
    for finding in model.findings:
        finding_id = finding.get("id")
        if not finding_id:
            errors.append("finding without id")
            continue
        if finding_id in finding_ids:
            errors.append(f"duplicate finding id: {finding_id}")
        finding_ids.add(finding_id)
        if finding.get("kind") not in {"bug", "inconsistency", "contradiction", "gap", "duplication", "placement"}:
            errors.append(f"{finding_id}: unknown kind {finding.get('kind')!r}")
        if finding.get("severity") not in {"high", "medium", "low"}:
            errors.append(f"{finding_id}: unknown severity {finding.get('severity')!r}")
        status = finding.get("status")
        if status not in FINDING_STATUSES:
            errors.append(f"{finding_id}: unknown status {status!r}")
        scope = finding.get("scope")
        if scope is not None and scope not in FINDING_SCOPES:
            errors.append(
                f"{finding_id}: unknown scope {scope!r}; expected one of {', '.join(FINDING_SCOPES)}"
            )
        for key in ("resolution", "fixed_by", "fixed_at", "action", "action_note"):
            value = finding.get(key)
            if value is not None and not isinstance(value, str):
                errors.append(f"{finding_id}: {key} must be a string")
        action_status = finding.get("action_status")
        if action_status is not None and action_status not in FINDING_ACTION_STATUSES:
            errors.append(
                f"{finding_id}: unknown action_status {action_status!r}; "
                f"expected one of {', '.join(FINDING_ACTION_STATUSES)}"
            )
        if status == "corrected" and not str(finding.get("resolution") or "").strip():
            errors.append(f"{finding_id}: status corrected needs a resolution note")
        fixed_by = finding.get("fixed_by")
        if isinstance(fixed_by, str) and fixed_by.strip():
            if fixed_by.strip() not in report_ids:
                errors.append(f"{finding_id}: fixed_by names unknown report {fixed_by!r}")
        elif status == "fixed":
            errors.append(f"{finding_id}: status fixed needs fixed_by set to a report id")
        if finding.get("anchor"):
            problem = check_anchor(repo, str(finding["anchor"]))
            if problem:
                errors.append(f"{finding_id}: {finding['anchor']}: {problem}")
        finding_nodes = finding.get("nodes")
        if finding_nodes is not None and not isinstance(finding_nodes, list):
            errors.append(f"{finding_id}: nodes must be a list")
            finding_nodes = []
        for node_id in finding_nodes or []:
            if not isinstance(node_id, str) or not node_id.strip():
                errors.append(f"{finding_id}: nodes entries must be non-empty strings")
                continue
            if node_id not in by_id:
                errors.append(f"{finding_id}: unknown node {node_id}")

    for report in model.reports:
        errors.extend(validate_report(repo, model, report, reachable))
        report_id = report.get("id")
        if report.get("status") == "in-progress" and report.get("base"):
            ahead: int | None = None
            try:
                base_sha = resolve_commit(repo, str(report["base"]))
                ahead = int(git(repo, "rev-list", "--count", f"{base_sha}..HEAD").strip())
            except (AriError, ValueError):
                ahead = None
            if ahead:
                warnings.append(
                    f"{report_id}: in-progress but {ahead} commit(s) landed since base; "
                    f"mark it done or abandoned with `ariadne report close {report_id} --status done`"
                )

    domain_ids = {domain.get("id") for domain in (config.get("domains") or [])}
    decision_ids: set[str] = set()
    for decision in model.decisions:
        decision_id = decision.get("id")
        if not decision_id:
            errors.append("decision without id")
            continue
        if decision_id in decision_ids:
            errors.append(f"duplicate decision id: {decision_id}")
        decision_ids.add(decision_id)
        status = decision.get("status")
        if status not in {"decided", "open", "superseded"}:
            errors.append(f"{decision_id}: unknown status {status!r}")
        if status == "decided" and decision.get("source") != "owner":
            errors.append(f"{decision_id}: a decided decision must be sourced owner")
        if decision.get("source") not in {"owner", "agent"}:
            errors.append(f"{decision_id}: unknown source {decision.get('source')!r}")
        if not decision.get("text"):
            errors.append(f"{decision_id}: missing text")
        if decision.get("domain") and decision["domain"] not in domain_ids:
            errors.append(f"{decision_id}: unknown domain {decision['domain']}")
        decision_nodes = decision.get("nodes")
        if decision_nodes is not None and not isinstance(decision_nodes, list):
            errors.append(f"{decision_id}: nodes must be a list")
            decision_nodes = []
        for node_id in decision_nodes or []:
            if not isinstance(node_id, str) or not node_id.strip():
                errors.append(f"{decision_id}: nodes entries must be non-empty strings")
                continue
            if node_id not in by_id:
                errors.append(f"{decision_id}: unknown node {node_id}")

    for relation in config.get("relationships") or []:
        label = f"{relation.get('from')} -> {relation.get('to')}"
        if relation.get("from") not in domain_ids or relation.get("to") not in domain_ids:
            errors.append(f"relationship {label}: unknown domain")
        if relation.get("kind") not in {"reads", "writes", "calls", "gates", "shares", "drives"}:
            errors.append(f"relationship {label}: unknown kind {relation.get('kind')!r}")
        for node_id in relation.get("evidence") or []:
            if node_id not in by_id:
                errors.append(f"relationship {label}: unknown evidence node {node_id}")
        if not relation.get("via"):
            warnings.append(f"relationship {label}: missing via")

    graph = {node["id"]: list(node.get("depends_on") or []) for node in nodes}
    state: dict[str, int] = {}

    def walk(node_id: str, stack: tuple[str, ...]) -> None:
        if node_id in stack:
            errors.append(f"dependency cycle: {' -> '.join(stack + (node_id,))}")
            return
        if state.get(node_id):
            return
        state[node_id] = 1
        for dependency in graph.get(node_id, []):
            walk(dependency, stack + (node_id,))

    for node_id in graph:
        walk(node_id, ())

    modeled = {path for node in nodes for path in node_paths(node)}
    code_files = iter_code_files(repo, model)
    unmodeled = [path for path in code_files if path not in modeled]
    for root in config.get("coverage_roots") or []:
        if not (repo / str(root)).is_dir():
            warnings.append(f"coverage root missing: {root}")

    # C-065/C-072: CRLF model files look identical but defeat LF-anchored edits
    # (sed `$`, exact-match edit tools). Usually `core.autocrlf=true` at checkout.
    crlf_files: list[str] = []
    for path in sorted(model.dir.rglob("*.y*ml")):
        try:
            if path.is_file() and b"\r\n" in path.read_bytes():
                crlf_files.append(path.relative_to(model.dir).as_posix())
        except OSError:
            continue
    if crlf_files:
        try:
            model_rel = model.dir.resolve().relative_to(repo.resolve()).as_posix()
        except ValueError:
            model_rel = model.dir.name
        shown = ", ".join(crlf_files[:3]) + (f", +{len(crlf_files) - 3} more" if len(crlf_files) > 3 else "")
        warnings.append(
            f"{len(crlf_files)} model file(s) have CRLF line endings ({shown}); line-anchored edits will "
            f"silently miss them. Add `{model_rel}/** text eol=lf` to .gitattributes and re-checkout them"
        )

    # C-064/C-073/C-075/C-079/C-082: field reports 9-12 all measured deployed
    # copies two releases behind the source. A deployed copy is machine state,
    # not model data, so a stale one is advisory and never moves the exit code.
    current = version_tuple(RUNTIME_VERSION)
    source = discover_ariadne_source(repo)
    for copy_ in deployed_copies(repo):
        parsed = version_tuple(copy_["version"])
        if parsed is not None and current is not None and _at_least(parsed, current):
            continue
        label = "model runtime mirror" if copy_["kind"] == "mirror" else "skill"
        flag = " --global" if copy_["global"] else ""
        # C-140: name the discovered checkout, not just the command — an agent
        # that cannot locate the source can only ignore the warning.
        shown = display_path(copy_["path"], repo)
        if source is not None:
            hint = f"run `npm run sync -- {repo}{flag}` in {display_path(source, repo)}"
        elif copy_["kind"] == "skill":
            hint = (
                f"update or remove {shown} to match runtime {RUNTIME_VERSION} "
                f"(or run `npm run sync -- {repo}{flag}` from the ariadne checkout)"
            )
        else:
            hint = f"run `npm run sync -- {repo}{flag}` from the ariadne checkout"
        if parsed is None:
            warnings.append(f"{label} {shown} has unknown version, runtime is {RUNTIME_VERSION}; {hint}")
        else:
            warnings.append(f"{label} {shown} is {copy_['version']}, runtime is {RUNTIME_VERSION}; {hint}")

    totals = model_counts(model)
    claims, anchors = totals["claims"], totals["anchors"]
    info.append(f"nodes: {totals['nodes']}, claims: {claims}, anchors: {anchors}")
    info.append(f"surfaces: {totals['surfaces']}")
    info.append(f"modeled files under coverage roots: {len(set(code_files) & modeled)}")
    if unmodeled:
        info.append(f"unmodeled files under coverage roots: {len(unmodeled)}")
    info.append(f"reports: {len(model.reports)}, findings: {len(model.findings)}, decisions: {len(model.decisions)}")
    if pending:
        info.append(f"pending stamps: {len(pending)}")

    status = "error" if errors else ("needs-review" if stale else "ok")
    return {
        "status": status,
        "exit_code": 1 if errors else (3 if stale else 0),
        "errors": errors,
        "warnings": warnings,
        "info": info,
        "stale": stale,
        "stale_detail": stale_detail,
        "pending": pending,
        "off_history": off_history,
        "drifted": drifted,
        "unmodeled": unmodeled,
        "surface_state": surface_state,
        "claims": claims,
        "anchors": anchors,
        "modeled_files": len(set(code_files) & modeled),
        "coverage_files": len(code_files),
        "schema": model.schema,
        "runtime": RUNTIME_VERSION,
    }


CODE_LINE_RE = re.compile(r"[A-Za-z0-9_]")


def is_code_line(line: str) -> bool:
    """A crude "this line could prove something" test, used only by lint."""
    text = line.strip()
    if not text:
        return False
    for prefix in ("//", "/*", "*", "*/"):
        if text.startswith(prefix):
            return False
    return bool(CODE_LINE_RE.search(text))


def anchor_has_code(repo: Path, anchor: str, extensions: tuple[str, ...]) -> bool | None:
    """Whether a ranged anchor touches at least one non-comment code line.

    None means "not applicable": no range, a non-code file, or an unreadable
    path. Lint must not turn a missing file (which `verify` already errors on)
    into a second, confusing issue.
    """
    path, start, end = parse_anchor(anchor)
    if start is None or Path(path).suffix not in extensions:
        return None
    target = anchor_target(repo, path)
    if target is None or not target.is_file():
        return None
    lines = read_lines(target)
    if not lines or start > len(lines):
        return None
    high = min(len(lines), end if end is not None else start)
    return any(is_code_line(lines[number - 1]) for number in range(max(1, start), high + 1))


FINDING_REF_RE = re.compile(r"\bF-\d{2,4}\b")

# Top-level keys a report file may carry — the template's sections plus the
# fields the runtime reads (survey areas, files scoping, date metadata).
REPORT_KNOWN_KEYS = {
    "id", "kind", "title", "status", "base", "head", "before", "summary",
    "behaviors", "findings", "review", "survey", "files", "date",
}
# The keys `validate_report` reads under `summary:`; `report new` writes every
# one and `report check` names the container when one lands at top level (C-180).
REPORT_SUMMARY_KEYS = ("what_changed", "verification", "residuals", "manual_qa")


def misplaced_report_keys(report: dict) -> list[str]:
    """Targeted placement hints: a summary subkey at top level, or a top-level
    key nested under summary. Each is dead prose nothing reads (C-180)."""
    report_id = report.get("id") or report.get("_file") or "report"
    hints = [
        f"{report_id}: top-level `{key}` is dead prose; {key} belongs under summary: "
        "(indent it two spaces under the `summary:` key)"
        for key in REPORT_SUMMARY_KEYS if key in report
    ]
    summary = report.get("summary")
    if isinstance(summary, dict):
        hints += [
            f"{report_id}: summary.{key} is dead prose; {key} belongs at top level, not under summary:"
            for key in sorted(set(summary) & (REPORT_KNOWN_KEYS - {"summary"}))
        ]
    return hints


def base_model_at(repo: Path, model: Model, ref: str) -> tuple[Model | None, str | None]:
    """The model as committed at `ref`, read from git objects only.

    Returns (model, None), or (None, reason) when the ref has no model or it
    does not parse — the caller then prints unpartitioned output with the
    reason. C-102/C-113/C-118/C-122/C-126/C-132: the since-base partition's
    baseline is the committed map, not the moved worktree.
    """
    try:
        model_rel = model.dir.resolve().relative_to(repo.resolve()).as_posix().strip("/")
    except ValueError:
        return None, "the model does not live under the repository root"
    sha = resolve_commit(repo, ref)
    listing = git_ok(repo, "ls-tree", "-r", "--name-only", "-z", sha, "--", model_rel)
    files = [rel for rel in (listing or "").split("\0") if rel.endswith((".yaml", ".yml"))]
    if not files:
        return None, f"no model under {model_rel}/ at {ref}"
    tmp = Path(tempfile.mkdtemp(prefix="ariadne-base-"))
    for rel in files:
        text = git_ok(repo, "show", f"{sha}:{rel}")
        if text is None:
            continue
        target = tmp / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    try:
        return load_model(repo, tmp / model_rel), None
    except AriError as exc:
        return None, f"the model at {ref} does not parse ({exc})"


def partition_by_key(current: list, baseline: list, key) -> tuple[list, list, int]:
    """(new, preexisting, resolved-count): an entry is new when its key never
    appeared in the baseline. Keys are coarser than the message on purpose —
    a worsened count inside the same warning is the same issue, not a new one.
    """
    base_keys = {key(item) for item in baseline}
    new: list = []
    preexisting: list = []
    for item in current:
        (new if key(item) not in base_keys else preexisting).append(item)
    resolved = len(base_keys - {key(item) for item in current})
    return new, preexisting, resolved


# C-172/C-182: the pending-stamp reminders every mid-task run repeats. They are
# state that resolves at `stamp`, not issues a change added, so the partition
# lists them apart and a report-scoped exit code never counts them as owed. A
# pending stamp that no longer matches the worktree is real re-review, not this.
STAMP_REMINDER_RE = re.compile(
    r": pending stamp(?:; run `ariadne stamp \S+` after the commit"
    r"| but no uncommitted work; run `ariadne stamp \S+`)$"
)
# Lint checks that are advisory by design: routine for a report-scoped exit.
ADVISORY_LINT_CHECKS = {"enumerable-claim"}


def is_stamp_reminder(warning: str) -> bool:
    return bool(STAMP_REMINDER_RE.search(warning))


def lint_reminder(issue: dict) -> bool:
    return issue.get("check") == "verify" and is_stamp_reminder(str(issue.get("message") or ""))


def _is_report_error(error: str, report_id: str | None) -> bool:
    if not report_id:
        return False
    return error.startswith(f"{report_id}:") or error == f"duplicate report id: {report_id}"


def report_scope(
    repo: Path,
    model: Model,
    report,
    new_owed: list,
    *,
    owed_errors: list[str] | None = None,
    preexisting_errors: list[str] | None = None,
) -> dict | None:
    """What a `--report`-scoped run still owes, for its exit code (C-182, C-216).

    Owed: a new or target-report structural error, a non-routine `new since`
    entry, or an unanswered required review item. Pre-existing structural
    errors in other committed reports/nodes and corpus staleness stay visible
    in the output without failing this report's scoped exit; unscoped runs
    remain the corpus gate. None when the review cannot be computed; the caller
    then keeps the unscoped exit code.
    """
    if not isinstance(report, dict):
        return None
    review = task_review_summary(repo, model, report)
    if review is None:
        return None
    owed: list[str] = []
    if owed_errors:
        owed.append(f"{len(owed_errors)} structural error(s)")
    if new_owed:
        owed.append(f"{len(new_owed)} new non-routine item(s)")
    if not review["reconciled"]:
        owed.append(f"review {review['required_answered']}/{review['required_total']} required answered")
    payload = {
        "report": report.get("id"),
        "owed": owed,
        "reconciled": review["reconciled"],
    }
    if owed_errors:
        payload["owed_errors"] = list(owed_errors)
    if preexisting_errors:
        payload["preexisting_errors"] = list(preexisting_errors)
    return payload


def print_reminders(messages: list[str], indent: str, prefix: str, *, verbose: bool) -> None:
    """The C-172 reminders sub-block: a count and node ids, every line with -v."""
    if not messages:
        return
    ids = [message.partition(":")[0] for message in messages]
    shown = ", ".join(ids[:10]) + (f", +{len(ids) - 10} more" if len(ids) > 10 else "")
    print(f"{indent}reminders (resolve at stamp): {len(messages)} pending stamp(s): {shown}")
    if verbose:
        for message in messages:
            print(f"{indent}  {prefix}{message}")


def print_report_scope(scope: dict, exit_code: int) -> None:
    """The report-scoped exit verdict, after the corpus-wide detail (C-182, C-216)."""
    if scope["owed"]:
        print(f"\n{scope['report']} owes: {'; '.join(scope['owed'])} (exit {exit_code})")
    else:
        tail = ""
        pre = scope.get("preexisting_errors") or []
        if pre:
            tail = f"; {len(pre)} pre-existing structural error(s) outside this report"
        print(
            f"\n{scope['report']}: nothing owed; review reconciled and every new item is a "
            f"routine reminder or advisory{tail} (exit {exit_code})"
        )


def lint_issue_key(issue: dict) -> tuple:
    """The since-partition identity of one lint issue (D-66, C-154).

    Digits normalize to '#': a worsened count inside the same warning is the
    same issue, not a new one — but a different path in the message is.
    """
    if issue.get("check") == "duplicate-anchor":
        # C-154: the target is the shared range, so a remap moving an inherited
        # pair in lockstep re-keyed it as new+resolved. The identity is the
        # file plus the citing claims, never the line numbers.
        path = re.sub(r":\d+(?:-\d+)?$", "", str(issue.get("target") or ""))
        owner_text = str(issue.get("message") or "").partition(": ")[2]
        owners = ", ".join(sorted(owner_text.split(", ")))
        return ("duplicate-anchor", path, owners)
    return (
        str(issue.get("check")),
        str(issue.get("target")),
        re.sub(r"\d+", "#", str(issue.get("message") or "")),
    )


def warning_subject(warning: str) -> tuple:
    """The stable parts of a verify warning for since-base partitioning:
    the leading `id:`/`path:` token when there is one, plus a digits-normalized
    remainder so a worsened count is the same warning."""
    head, _, tail = warning.partition(":")
    if head and " " not in head and len(head) <= 64 and any(c in head for c in ".~/"):
        return (head, re.sub(r"\d+", "#", tail))
    return (warning, "")


def since_base_model(repo: Path, model: Model, args, selection: dict) -> tuple[str | None, Model | None, str | None]:
    """Resolve the since-base ref and load the baseline model.

    `--since <ref>` names the ref directly; `--since` bare (or `--report`
    alone on lint) uses the selected report's recorded base. Returns
    (ref-label, base-model-or-None, note-or-None).
    """
    ref = getattr(args, "since", None) or None
    # Only an explicitly named report seeds the baseline — the auto-selected
    # fallback must not silently turn plain `lint` into a partitioned run.
    if ref is None and getattr(args, "report", None):
        selected = selection.get("report") if isinstance(selection, dict) else None
        if isinstance(selected, dict) and selected.get("base"):
            ref = str(selected["base"])
    if ref is None:
        return None, None, None
    base_model, note = base_model_at(repo, model, ref)
    if base_model is None:
        return ref, None, note or "the baseline could not be loaded; output is unpartitioned"
    return ref, base_model, None


def lint_model(repo: Path, model: Model, verify_report: dict) -> dict:
    """Authoring hygiene, separate from verify's structural gate.

    These are the checks a reader would otherwise do by hand across the YAML:
    claim density, duplicate anchors, scope/citation drift, comment-only
    citations, dangling finding references, fixes that no report lists, and
    component nesting the dock cannot render. They are warnings by nature, so
    `lint` exits 1 when it has any but never changes a model.
    """
    issues: list[dict] = []

    def add(check: str, target: str, message: str) -> None:
        issues.append({"check": check, "target": target, "message": message, "severity": "warning"})

    for warning in verify_report.get("warnings") or []:
        add("verify", "", warning)

    by_id = model.by_id()
    active_nodes = [node for node in model.nodes if not is_retired(node)]
    extensions = model.code_extensions

    # A claim anchored twice is usually the same behavior copied into two cards,
    # or a claim repeated inside one card. Either way a reader cannot tell which
    # card owns the statement.
    anchor_owners: dict[str, list[str]] = defaultdict(list)
    for node in active_nodes:
        for index, claim in enumerate(node.get("l1") or [], 1):
            anchor = str(claim.get("anchor") or "").strip()
            if anchor:
                anchor_owners[anchor].append(f"{node['id']} claim {index}")
    for anchor, owners in sorted(anchor_owners.items()):
        if len(owners) > 1:
            add("duplicate-anchor", anchor, f"l1 anchor is claimed {len(owners)} times: {', '.join(owners)}")

    # An absolute or counted claim states a whole universe; a re-stamp that
    # inherits it instead of re-proving it is how a false claim keeps passing
    # (C-074). Advisory only — the warning names the marker it matched.
    for node in active_nodes:
        for index, claim in enumerate(node.get("l1") or [], 1):
            marker = enumerable_claim_marker(str(claim.get("claim") or ""))
            if marker is not None:
                add(
                    "enumerable-claim",
                    f"{node['id']} claim {index}",
                    f"states an exhaustive property ({marker!r}); re-read on re-stamp",
                )

    # An acknowledged overage must say why, and must still be needed — a
    # claim_budget without a note is an unexplained exemption, and one a node
    # no longer needs is dead prose that hides a re-budgeted count.
    for node in active_nodes:
        claim_budget = node.get("claim_budget")
        if not isinstance(claim_budget, dict):
            continue
        # C-174: the exemption is bounded — a limit past the ceiling silences
        # the budget at any size, which no note can make one behavior.
        limit = claim_budget.get("limit")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            add(
                "claim-budget",
                node["id"],
                f"claim_budget.limit {limit!r} is not a positive integer",
            )
        elif limit > CLAIM_BUDGET_CEILING:
            add(
                "claim-budget",
                node["id"],
                f"claim_budget.limit {limit} is past {CLAIM_BUDGET_CEILING} (2x the default "
                f"{CLAIM_BUDGET}-claim budget); a node that dense is two behaviors, split it "
                "or lower the limit to what the node needs",
            )
        if not str(claim_budget.get("note") or "").strip():
            add(
                "claim-budget",
                node["id"],
                "claim_budget declares a limit but no note; the note is the "
                "acknowledgment, write why the overage is deliberate",
            )
        elif len(node.get("l1") or []) <= CLAIM_BUDGET:
            add(
                "claim-budget",
                node["id"],
                "claim_budget is declared but the node is within the default "
                "8-claim budget; remove the dead declaration",
            )

    # A disputed action must never be followed silently; the dispute is
    # visible wherever the finding is listed. Lint only warns when the
    # evidence is missing — a disputed action with no action_note explains
    # nothing.
    for finding in model.findings:
        if finding.get("action_status") == "disputed" and not str(
            finding.get("action_note") or ""
        ).strip():
            add(
                "disputed-action",
                str(finding.get("id") or "finding"),
                "action disputed with no action_note; say why it is disputed",
            )

    # `files` is impact scope, not a citation. A file in scope with no anchor is
    # how a finding about "two files" is mistaken for a duplicated rule. A
    # `{path:, note:}` entry is the declared exception: the note is the
    # justification, so the check stays quiet about deliberate scope (C-129).
    for node in active_nodes:
        try:
            anchored = {parse_anchor(anchor)[0] for anchor in node_anchors(node)}
        except AriError:
            continue
        for path, note in node_scope_entries(node):
            if note is not None:
                continue
            if path not in anchored:
                add(
                    "scope-without-anchor",
                    node["id"],
                    f"{path} is in scope but no claim, invariant, or failure mode anchors it; "
                    "intentional scope, or a missing claim?",
                )

    # A range that only contains comments proves a location, not a behavior.
    def inspect_anchor(owner: str, anchor) -> None:
        try:
            has_code = anchor_has_code(repo, str(anchor), extensions)
        except AriError:
            return
        if has_code is False:
            add(
                "comment-only-anchor",
                owner,
                f"{anchor} covers only comments and blank lines; anchor the code that proves it, "
                "or say in the claim why the comment is the evidence",
            )

    for node in active_nodes:
        for item in node_evidence(node):
            inspect_anchor(node["id"], item["anchor"])
    for finding in model.findings:
        if finding.get("anchor"):
            inspect_anchor(str(finding.get("id") or "finding"), finding["anchor"])

    # Finding ids are the join key between cards, reports, and the backlog.
    known_findings = {str(finding.get("id")) for finding in model.findings if finding.get("id")}

    def inspect_references(owner: str, text) -> None:
        for reference in sorted(set(FINDING_REF_RE.findall(str(text or "")))):
            if reference not in known_findings:
                add("unknown-finding-ref", owner, f"cites {reference}, which is not in findings.yaml")

    for node in active_nodes:
        inspect_references(node["id"], node.get("title"))
        inspect_references(node["id"], node.get("l0"))
        for item in node_evidence(node):
            inspect_references(node["id"], item["text"])
    for decision in model.decisions:
        inspect_references(str(decision.get("id") or "decision"), decision.get("text"))
        inspect_references(str(decision.get("id") or "decision"), decision.get("rationale"))
    for finding in model.findings:
        owner = str(finding.get("id") or "finding")
        inspect_references(owner, finding.get("text"))
        inspect_references(owner, finding.get("action"))

    # A fix whose proving report does not list it breaks the audit trail in the
    # one direction verify does not check (fixed_by is checked; the reverse is not).
    reports_by_id = {
        entry.get("id"): entry
        for entry in model.reports
        if entry.get("id")
    }
    for finding in model.findings:
        finding_id = str(finding.get("id") or "")
        fixed_by = finding.get("fixed_by")
        if finding.get("status") != "fixed" or not isinstance(fixed_by, str) or not fixed_by.strip():
            continue
        proving_report = reports_by_id.get(fixed_by.strip())
        if proving_report is None:
            continue
        listed = {str(item) for item in proving_report.get("findings") or []}
        if finding_id not in listed:
            add(
                "unlisted-fix",
                finding_id,
                f"{fixed_by} proves this fix by fixed_by but does not list it in its findings list",
            )

    # A survey without areas has nothing for the owner to answer on model-only
    # work; an area marked residual or owner-decision without a note is not
    # actionable.
    for report in model.reports:
        report_id = str(report.get("id") or "report")
        survey = report.get("survey")
        areas = survey.get("areas") if isinstance(survey, dict) else None
        if report.get("kind") == "survey" and not (isinstance(areas, list) and areas):
            add(
                "survey-areas",
                report_id,
                "survey report has no survey.areas; a model-only task returns no review items",
            )
        if isinstance(areas, list):
            for area in areas:
                if not isinstance(area, dict):
                    continue
                status = area.get("status")
                if status in {"residual", "owner-decision"} and not str(area.get("note") or "").strip():
                    add(
                        "survey-area-note",
                        f"{report_id}/{area.get('id')}",
                        f"area is {status} without a note",
                    )

    # C-87/C-124: report files load permissively — any mapping with an id —
    # so a typo or a legacy-shaped block (residuals outside summary, a
    # findings list under the wrong name) dies silently as dead prose.
    # Top-level keys outside the known set are warned, never errored: old
    # reports keep their history but the drift is named.
    for report in model.reports:
        unknown = sorted(set(report) - REPORT_KNOWN_KEYS - {"_file"})
        if unknown:
            nested = [key for key in unknown if key in REPORT_SUMMARY_KEYS]
            add(
                "corpus-keys",
                str(report.get("id") or report.get("_file") or "report"),
                f"unknown top-level key(s) {', '.join(unknown)}; "
                "the report template names its sections and anything else is dead prose"
                + (
                    " (" + "; ".join(f"{key} belongs under summary:" for key in nested) + ")"
                    if nested else ""
                ),
            )

    # The dock renders one level: flow -> component. Anything deeper (or a
    # component with no parent) is a card the reader cannot place.
    for node in active_nodes:
        level = node.get("level")
        parent = node.get("parent")
        if level == "component" and not parent:
            add("component-parent", node["id"], "component names no parent; the dock shows it as unattached")
        if parent:
            parent_node = by_id.get(str(parent))
            if parent_node is None:
                continue  # verify already reports the dangling id
            if level != "component":
                add("component-parent", node["id"], f"only a component may name a parent ({parent})")
            elif parent_node.get("level") == "component":
                add(
                    "component-depth",
                    node["id"],
                    f"parent {parent} is a component; the dock supports one nesting level",
                )

    unique: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for issue in issues:
        key = (issue["check"], issue["target"], issue["message"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return {
        "runtime": RUNTIME_VERSION,
        "schema": SCHEMA_VERSION,
        "model_schema": model.schema,
        "ok": not unique and not verify_report.get("errors"),
        "errors": verify_report.get("errors") or [],
        "issues": unique,
        "counts": dict(sorted(Counter(issue["check"] for issue in unique).items())),
    }


@dataclass
class Resource:
    start: int
    end: int
    element: ET.Element

    def content(self) -> str:
        return ET.tostring(self.element, encoding="unicode")


def android_resources(text: str, path: str) -> dict[str, list[Resource]]:
    """Index top-level resources once, preserving source lines and duplicate names."""
    parser = expat.ParserCreate()
    tree = ET.TreeBuilder()
    stack: list[int] = []
    entries: dict[str, list[Resource]] = defaultdict(list)

    def start(tag: str, attrs: dict) -> None:
        if not stack and tag != "resources":
            fail(f"{path}: expected a <resources> root")
        stack.append(parser.CurrentLineNumber)
        tree.start(tag, attrs)

    def end(tag: str) -> None:
        element = tree.end(tag)
        first = stack.pop()
        key = element.get("name")
        if len(stack) == 1 and tag in ("string", "plurals") and key:
            entries[key].append(Resource(first, parser.CurrentLineNumber, element))

    def reject_doctype(*_args) -> None:
        fail(f"{path}: XML document types are unsupported")

    parser.StartDoctypeDeclHandler = reject_doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = tree.data
    try:
        parser.Parse(text, True)
    except expat.ExpatError as exc:
        fail(f"{path}: invalid Android XML: {exc}")
    for values in entries.values():
        for resource in values:
            resource.element.tail = None  # whitespace between declarations belongs to neither
    return dict(entries)


def read_resources(repo: Path, path: str, rev: str = WORKDIR) -> dict[str, list[Resource]]:
    target = anchor_target(repo, path)
    if target is None:
        fail(f"resource path escapes repository: {path}")
    if rev == WORKDIR:
        text = target.read_text(encoding="utf-8") if target.is_file() else None
    else:
        text = git_ok(repo, "show", f"{rev}:{path}")
    return android_resources(text, path) if text is not None else {}


# ------------------------------------------------------------------------- impact


def change_status(change: Change, path: str) -> str:
    """Status of a path on either side of a rename."""
    record = change.files.get(path)
    if record is not None:
        return record.status
    for item in change.files.values():
        if item.old_path == path:
            return "renamed-from"
    return "unknown"


def overlaps(left: Range, right: Range) -> bool:
    return left[0] <= right[1] and right[0] <= left[1]


def merged_ranges(ranges: list[Range]) -> list[list[int]]:
    """Coalesce and sort changed ranges so the pane shows one span, not hunks."""
    if not ranges:
        return []
    ordered = sorted(set(ranges))
    out: list[list[int]] = [[ordered[0][0], ordered[0][1]]]
    for start, end in ordered[1:]:
        if start <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


def gap(left: Range, right: Range) -> int:
    if overlaps(left, right):
        return 0
    return min(abs(left[0] - right[1]), abs(right[0] - left[1]))


@dataclass
class ResourceDiff:
    keys: dict[str, list[str]] = field(default_factory=dict)
    current: dict[str, dict[str, list[Resource]]] = field(default_factory=dict)
    digests: dict[tuple[str, str], str] = field(default_factory=dict)


def resource_diff(repo: Path, change: Change, patterns: list[str]) -> ResourceDiff:
    """Compare declarations, including edits that never touch the opening tag."""
    result = ResourceDiff()
    for path, record in change.files.items():
        old_path = record.old_path or path
        if not (is_strings_path(path, patterns) or is_strings_path(old_path, patterns)):
            continue
        before = read_resources(repo, old_path, change.base) if record.status not in ("added", "untracked") else {}
        after = read_resources(repo, path, change.head) if record.status != "deleted" else {}
        result.current[path] = after
        for key in sorted(before.keys() | after.keys()):
            old, new = before.get(key, []), after.get(key, [])
            left, right = [r.content() for r in old], [r.content() for r in new]
            if left == right:
                continue
            result.keys.setdefault(path, []).append(key)
            # Retain existing single-line fingerprints. Multiline values need
            # both sides, even when the edited line never mentions the key.
            if any(r.start != r.end for r in old + new):
                result.digests[path, key] = line_digest([json.dumps([left, right])])
    return result


# C-199/C-206: an Android locale mirror (`values-de`, `values-pt-rBR`,
# `values-b+sr+Latn`, `values-de-night`) answers for the base `values/` file.
# The first qualifier must be a language, so `values-night` or `values-v21`
# stay their own files.
ANDROID_LOCALE_MIRROR_RE = re.compile(
    r"^(?P<head>(?:.*/)?values)-(?:[a-z]{2,3}(?:-r[A-Z]{2})?|b\+[A-Za-z0-9+]+)(?:-[^/]+)?(?P<tail>/[^/]+)$"
)


def locale_mirror_base(path: str, model: Model) -> str | None:
    """The base strings file a locale mirror translates, or None (C-199).

    Android resource qualifiers are recognized directly; a layout the regex
    does not know still collapses when it matches the model's `strings_glob`
    and a `strings_file` is declared.
    """
    match = ANDROID_LOCALE_MIRROR_RE.match(path)
    if match:
        return match.group("head") + match.group("tail")
    base = model.config.get("strings_file")
    glob_pattern = model.config.get("strings_glob")
    # Android `values-*` qualifiers the locale regex did not accept are not
    # locales (`values-night`, `values-v21`, `values-w600dp`). Do not let the
    # broad configured glob reclassify them; the glob fallback is for custom
    # non-Android layouts only.
    if re.match(r"^(?:.*/)?values-[^/]+/", path):
        return None
    if (
        isinstance(base, str) and base and isinstance(glob_pattern, str) and glob_pattern
        and path != base and fnmatch.fnmatch(path, glob_pattern)
    ):
        return base
    return None


# C-198: comment syntax by suffix. A suffix in neither set has no comment-only
# classification, so every hunk in it counts as code.
SLASH_COMMENT_SUFFIXES = {
    ".kt", ".kts", ".java", ".swift", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".scala", ".groovy", ".gradle", ".go", ".dart", ".rs", ".cs", ".c", ".cc", ".cpp",
    ".h", ".hpp", ".m", ".mm",
}
HASH_COMMENT_SUFFIXES = {".py", ".yaml", ".yml", ".sh", ".bash", ".zsh", ".rb", ".toml"}
COMMENT_ONLY_REASON = "comment-only change"


def _non_comment_lines(suffix: str, lines: list[str]) -> list[str] | None:
    """The stripped code lines left once blank and comment lines go (C-198).

    Line-local on purpose: a line is a comment only when it is blank, starts
    with `//` or `/*`, is a KDoc/Javadoc continuation (`*`, `* text`, `*/`),
    sits inside a block opened earlier in the same hunk, or (hash languages)
    starts with `#`. A trailing `// note` after code keeps the line code, and
    so does a block-comment body line with no leading `*`. None means the
    language is not classified.
    """
    slash = suffix in SLASH_COMMENT_SUFFIXES
    if not slash and suffix not in HASH_COMMENT_SUFFIXES:
        return None
    out: list[str] = []
    in_block = False
    for line in lines:
        text = line.strip()
        if in_block:
            close = text.find("*/")
            if close == -1:
                continue
            in_block = False
            text = text[close + 2:].strip()
        if not text:
            continue
        if not slash:
            if not text.startswith("#"):
                out.append(text)
            continue
        if text.startswith("//"):
            continue
        if text.startswith("/*"):
            close = text.find("*/", 2)
            if close == -1:
                in_block = True
                continue
            rest = text[close + 2:].strip()
            if rest and not rest.startswith("//"):
                out.append(rest)
            continue
        if text == "*" or text.startswith(("* ", "*\t", "*/")):
            rest = text[2:].strip() if text.startswith("*/") else ""
            if rest and not rest.startswith("//"):
                out.append(rest)
            continue
        out.append(text)
    return out


def hunk_is_comment_only(suffix: str, hunk: Hunk) -> bool:
    """True when a hunk changes only comments or whitespace (C-198).

    Conservative: any code line that is not re-indented verbatim keeps the
    hunk code. Re-indentation only counts for brace languages, where leading
    whitespace carries no meaning; Python and YAML indentation does.
    """
    added = _non_comment_lines(suffix, hunk.added)
    removed = _non_comment_lines(suffix, hunk.removed)
    if added is None or removed is None:
        return False
    if not added and not removed:
        return True
    return suffix in SLASH_COMMENT_SUFFIXES and added == removed


def comment_only_evidence(change: Change) -> tuple[set[str], dict[str, list[Range]]]:
    """(files whose every hunk is comment-only, code ranges per mixed file).

    Only plain modifications qualify: an added, deleted, or renamed file
    changed more than its comments. The second map holds, for each modified
    file with at least one comment-only hunk, the ranges (both sides, like
    `change.ranges`) of its code hunks — an anchor overlapping none of them
    was touched by comments alone.
    """
    whole: set[str] = set()
    code_ranges: dict[str, list[Range]] = {}
    for path, hunks in change.hunks.items():
        record = change.files.get(path)
        if record is None or record.status != "modified" or not hunks:
            continue
        suffix = Path(path).suffix
        flags = [hunk_is_comment_only(suffix, hunk) for hunk in hunks]
        if not any(flags):
            continue
        if all(flags):
            whole.add(path)
        code_ranges[path] = [
            side for hunk, flag in zip(hunks, flags) if not flag
            for side in (hunk.new, hunk.old) if side is not None
        ]
    return whole, code_ranges


def pref_matcher(
    repo: Path,
    model: Model,
    change: Change,
    lines_cache: dict[str, list[str]],
):
    """A predicate: does the diff to the prefs file touch this pref name? (C-204)

    Generous on purpose, since a miss demotes a required item: a pref counts
    as touched when a changed line of `prefs_file` names it (case-insensitive
    substring, so `setTtsEngineKind` touches `ttsEngineKind`), when a changed
    declaration's name contains it, or when a changed line names a
    SCREAMING_CASE constant used inside a declaration named after the pref
    (`Keys.TTS_ENGINE` in `val ttsEngineKind`). Returns None when no prefs
    file is configured or it did not change.
    """
    prefs_path = model.config.get("prefs_file")
    if not isinstance(prefs_path, str) or prefs_path not in change.files:
        return None
    changed = (change.added_lines.get(prefs_path) or []) + (change.removed_lines.get(prefs_path) or [])
    changed_lower = "\n".join(changed).lower()
    lines = read_path_lines(repo, lines_cache, prefs_path)
    decl_re = SYMBOL_DECLARATION_RES.get(Path(prefs_path).suffix)
    symbols = [name.lower() for name in changed_file_symbols(change, prefs_path, lines, decl_re)] if decl_re else []
    declarations = [
        (number, match.group(1), line_indent(lines[number - 1]))
        for number in range(1, len(lines) + 1)
        if decl_re and (match := decl_re.search(lines[number - 1]))
    ]
    constant_re = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")

    def constants_for(low: str) -> list[str]:
        found: set[str] = set()
        for position, (number, name, indent) in enumerate(declarations):
            if low not in name.lower():
                continue
            end = next(
                (later for later, _n, later_indent in declarations[position + 1:] if later_indent <= indent),
                len(lines) + 1,
            )
            for text in lines[number - 1:end - 1]:
                found.update(constant_re.findall(text))
        return sorted(found)

    def touches(pref: str) -> bool:
        low = pref.lower()
        if low in changed_lower or any(low in name for name in symbols):
            return True
        constants = constants_for(low)
        return bool(constants) and any(identifier_pattern(constants).search(line) for line in changed)

    return touches


def pref_filter_symbols(
    repo: Path,
    node: dict,
    prefs_path: str,
    lines_cache: dict[str, list[str]],
) -> list[str]:
    """Symbols a node cares about in the shared prefs file (C-204).

    `state.prefs` is the declaration. When it is absent or empty, the fallback
    is deliberately narrow: `symbol:` metadata, declaration names, and
    SCREAMING_CASE keys inside the node's anchored ranges *in that same prefs
    file*. Anchors in other files prove nothing about which preference keys the
    node reads, so they do not license a downgrade.
    """
    declared = [
        str(name).strip()
        for name in ((node.get("state") or {}).get("prefs") or [])
        if str(name).strip()
    ]
    if declared:
        return sorted(dict.fromkeys(declared))
    out: list[str] = []
    seen: set[str] = set()
    decl_re = SYMBOL_DECLARATION_RES.get(Path(prefs_path).suffix)
    constant_re = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")

    def add(name: str) -> None:
        if name and name not in seen:
            seen.add(name)
            out.append(name)

    lines = read_path_lines(repo, lines_cache, prefs_path)
    for item in node_evidence(node):
        path, start, end = parse_anchor(item["anchor"])
        if path != prefs_path or start is None or start < 1:
            continue
        symbol = item.get("symbol")
        if isinstance(symbol, str):
            add(symbol.strip())
        last = end if end is not None else start
        for text in lines[start - 1:last]:
            if decl_re:
                for match in decl_re.finditer(text):
                    add(match.group(1))
            for constant in constant_re.findall(text):
                add(constant)
    return sorted(out)


TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:test|tests|androidTest|sharedTest|testFixtures|integrationTest|__tests__|spec|specs)/"
    r"|(?:^|/)test_[^/]*\.py$|_test\.(?:py|go)$"
    r"|[^/]*(?:Test|Tests|Spec)\.(?:kt|kts|java|swift|scala)$|\.(?:test|spec)\.[cm]?[jt]sx?$"
)


def is_test_path(path: str) -> bool:
    """Test sources stay out of the unmodeled-share arithmetic (C-150)."""
    return bool(TEST_PATH_RE.search(path))


UNMODELED_SUGGEST_LINES = 500
UNMODELED_SUGGEST_SHARE = 0.5


def unmodeled_share(change: Change, unmodeled: list[str], extensions: tuple[str, ...], excluded: set[str]) -> dict:
    """How much of the task's production diff sits outside the model (C-150/C-177/C-197).

    Lines are added + deleted per changed code file, tests excluded. The
    one-line modeling suggestion fires when the unmodeled side is over 500
    lines or over half the production diff.
    """
    outside = set(unmodeled)
    total = 0
    lines_out = 0
    directories: dict[str, list[int]] = {}
    for path, record in change.files.items():
        if Path(path).suffix not in extensions or path in excluded or is_test_path(path):
            continue
        lines = record.added + record.deleted
        total += lines
        if path in outside:
            lines_out += lines
            bucket = directories.setdefault(Path(path).parent.as_posix(), [0, 0])
            bucket[0] += lines
            bucket[1] += 1
    share = lines_out / total if total else 0.0
    ranked = sorted(directories.items(), key=lambda item: (-item[1][0], item[0]))
    return {
        "lines": lines_out,
        "total": total,
        "share": round(share, 3),
        "suggest": lines_out > UNMODELED_SUGGEST_LINES or share > UNMODELED_SUGGEST_SHARE,
        "directories": [
            {"path": path, "lines": lines, "files": files} for path, (lines, files) in ranked[:5]
        ],
    }


def strings_filter_keys(
    resources: ResourceDiff,
    model: Model,
    node: dict,
    strings_path: str,
) -> list[str]:
    """String keys a node cares about in a shared strings file (C-210).

    Keys come from active surfaces linked to this node plus any `<string>` /
    `<plurals>` declarations inside anchored ranges in `strings_path`. When a
    node declares neither, returns [] so the caller fails safe toward required.
    """
    keys: set[str] = set()
    for surface_id in node.get("surfaces") or []:
        surface = model.surfaces.get(surface_id)
        if not isinstance(surface, dict) or is_retired(surface):
            continue
        for key in surface.get("keys") or []:
            text = str(key).strip()
            if text:
                keys.add(text)
    declarations = resources.current.get(strings_path, {})
    for item in node_evidence(node):
        path, start, end = parse_anchor(item["anchor"])
        if path != strings_path or start is None or start < 1:
            continue
        last = end if end is not None else start
        for key, records in declarations.items():
            if any(overlaps((start, last), (r.start, r.end)) for r in records):
                keys.add(key)
    return sorted(keys)


def is_strings_path(path: str, patterns: list[str]) -> bool:
    return bool(patterns) and any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def build_reverse_deps(model: Model) -> dict[str, list[str]]:
    reverse: dict[str, list[str]] = defaultdict(list)
    for node in model.nodes:
        if is_retired(node):
            continue
        for dependency in node.get("depends_on") or []:
            reverse[str(dependency)].append(node["id"])
    return reverse


def line_indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def identifier_pattern(names: list[str]) -> re.Pattern:
    """Whole-identifier matcher, same rule the surface-key check uses."""
    return re.compile(
        r"(?<![A-Za-z0-9_])(?:"
        + "|".join(re.escape(name) for name in names)
        + r")(?![A-Za-z0-9_])"
    )


def read_path_lines(repo: Path, cache: dict[str, list[str]], path: str) -> list[str]:
    if path not in cache:
        target = anchor_target(repo, path)
        cache[path] = read_lines(target) if target is not None else []
    return cache[path]


def changed_file_symbols(
    change: Change,
    path: str,
    lines: list[str],
    decl_re: re.Pattern,
) -> list[str]:
    """The shallow set of symbols a diff changed in one code file (step 8).

    Three sources, in order: declarations on added/removed lines, the
    enclosing declaration of each changed hunk in the new file, and one
    same-file expansion — a declaration whose body names a changed symbol is a
    caller of it (that is what links `DISTINCT_DESCRIPTOR_ROLE_WORDS` to
    `isDistinctPersonDescriptor` in the gold evidence). Deterministic order;
    names under SYMBOL_MIN_LENGTH are dropped and the set caps at
    SYMBOL_CAP_PER_FILE.
    """
    symbols: list[str] = []
    seen: set[str] = set()

    def add(name: str | None) -> None:
        if name is not None and len(name) >= SYMBOL_MIN_LENGTH and name not in seen:
            seen.add(name)
            symbols.append(name)

    for line in (change.added_lines.get(path) or []) + (change.removed_lines.get(path) or []):
        for match in decl_re.finditer(line):
            add(match.group(1))

    def hunk_indent(start: int, end: int) -> int:
        for number in range(max(start, 1), min(end, len(lines)) + 1):
            if lines[number - 1].strip():
                return line_indent(lines[number - 1])
        return line_indent(lines[start - 1]) if 0 < start <= len(lines) else 0

    def enclosing(start: int, indent: int) -> None:
        for number in range(min(start, len(lines)), 0, -1):
            match = decl_re.search(lines[number - 1])
            if match and line_indent(lines[number - 1]) <= indent:
                add(match.group(1))
                return

    for hunk in change.hunks.get(path) or []:
        if not lines:
            break
        if hunk.new is not None:
            start, end = hunk.new
            enclosing(start, hunk_indent(start, end))
        elif hunk.at is not None and hunk.at >= 1:
            # A pure deletion keeps its new-side position; the line just above
            # the gap stands in for the removed hunk's own indentation.
            point = min(hunk.at, len(lines))
            enclosing(point, line_indent(lines[point - 1]))

    if lines and symbols:
        mentions = identifier_pattern(symbols)
        declarations = [
            (number, match.group(1), line_indent(lines[number - 1]))
            for number in range(1, len(lines) + 1)
            if (match := decl_re.search(lines[number - 1]))
        ]
        for position, (number, name, indent) in enumerate(declarations):
            body_end = next(
                (
                    declarations[later][0]
                    for later in range(position + 1, len(declarations))
                    if declarations[later][2] <= indent
                ),
                len(lines) + 1,
            )
            if any(mentions.search(text) for text in lines[number:body_end - 1]):
                add(name)

    return symbols[:SYMBOL_CAP_PER_FILE]


def changed_symbols_by_path(
    repo: Path,
    model: Model,
    change: Change,
    wanted: set[str],
    lines_cache: dict[str, list[str]],
) -> dict[str, list[str]]:
    """Changed symbols per changed code file, keyed under both rename sides."""
    extensions = model.code_extensions
    out: dict[str, list[str]] = {}
    for path, record in change.files.items():
        if path not in wanted and (record.old_path or "") not in wanted:
            continue
        decl_re = SYMBOL_DECLARATION_RES.get(Path(path).suffix)
        if decl_re is None or Path(path).suffix not in extensions:
            continue
        if not (
            change.added_lines.get(path)
            or change.removed_lines.get(path)
            or change.hunks.get(path)
        ):
            continue
        symbols = changed_file_symbols(
            change, path, read_path_lines(repo, lines_cache, path), decl_re
        )
        if not symbols:
            continue
        out[path] = symbols
        if record.old_path:
            out.setdefault(record.old_path, symbols)
    return out


def anchored_range_text(
    repo: Path, node: dict, lines_cache: dict[str, list[str]]
) -> str:
    """The current text of every ranged anchor on a node, in any file."""
    chunks: list[str] = []
    for anchor in node_anchors(node):
        path, start, end = parse_anchor(anchor)
        if start is None or start < 1:
            continue
        lines = read_path_lines(repo, lines_cache, path)
        last = end if end is not None else start
        chunks.append("\n".join(lines[start - 1:last]))
    return "\n".join(chunks)


# -------------------------------------------------------------- symbol anchors

# C-11/C-36/C-62/C-77 (D-56): a claim, invariant, or failure mode may carry
# `symbol: <name>` next to its `anchor:`, naming the declaration the range sits
# inside. When the lines move, the symbol usually survives; the machinery below
# reuses step 8's declaration regexes and enclosing-span rule to find it again.


def _code_lines(lines: list[str]) -> list[str]:
    """Lines with comments and string contents blanked, for declaration scans.

    The declaration regexes match `fun|val|class …` anywhere on a line; without
    this, a comment or string literal containing one manufactures a phantom
    declaration — a false ambiguity error or a wrong span. Line count is
    preserved so every result still names original line numbers.
    """
    out: list[str] = []
    in_block = False
    for line in lines:
        result: list[str] = []
        index = 0
        while index < len(line):
            if in_block:
                close = line.find("*/", index)
                if close == -1:
                    index = len(line)
                else:
                    in_block = False
                    index = close + 2
                continue
            if line[index:index + 2] == "//":
                break
            if line[index:index + 2] == "/*":
                in_block = True
                index += 2
                continue
            if line[index:index + 3] == '"""':
                close = line.find('"""', index + 3)
                index = len(line) if close == -1 else close + 3
                continue
            char = line[index]
            if char in {'"', "'"}:
                end = index + 1
                while end < len(line) and line[end] != char:
                    end += 2 if line[end] == "\\" else 1
                index = end + 1
                continue
            result.append(char)
            index += 1
        out.append("".join(result))
    return out


def _declarations(scan: list[str], decl_re: re.Pattern) -> list[tuple[int, str, int, str]]:
    """(line, name, indent, kind) for every declaration in sanitized lines."""
    return [
        (number, match.group(1), line_indent(scan[number - 1]), match.group(0).split()[0])
        for number in range(1, len(scan) + 1)
        if (match := decl_re.search(scan[number - 1]))
    ]


def _span_end(decls: list[tuple[int, str, int, str]], position: int, total: int) -> int:
    """The inclusive end of a declaration's span: before the next same-or-lower
    indented declaration, or the end of the file."""
    indent = decls[position][2]
    return next(
        (decls[later][0] - 1 for later in range(position + 1, len(decls)) if decls[later][2] <= indent),
        total,
    )


# A val/var/const declared inside a `fun` body is a local: its name collides
# trivially and its "span" ends at the next same-indent line, so it is never a
# suggestion. A member val inside a class/object body is still a real symbol.
_LOCAL_VALUE_KINDS = {"val", "var", "const"}


def _is_local_value(decls, position, spans) -> bool:
    """Whether decls[position] is a val/var/const inside a `fun` body."""
    if decls[position][3] not in _LOCAL_VALUE_KINDS:
        return False
    number = decls[position][0]
    innermost = min(
        (other for other, span in enumerate(spans) if span[0] < number <= span[1]),
        key=lambda other: spans[other][1] - spans[other][0],
        default=None,
    )
    return innermost is not None and decls[innermost][3] == "fun"


def symbol_spans(lines: list[str], decl_re: re.Pattern | None, name: str) -> list[Range]:
    """Every declaration span of `name` in `lines`, as inclusive (start, end).

    A span runs from the declaration line to just before the next declaration
    at the same or lower indentation — step 8's body rule, applied to lookup
    rather than diff extraction. Comments and strings are blanked first so a
    `fun` inside a comment cannot fabricate a declaration. Empty for
    unsupported files or empty names.
    """
    if decl_re is None or not name:
        return []
    scan = _code_lines(lines)
    declarations = _declarations(scan, decl_re)
    spans: list[Range] = []
    for position, (number, decl_name, indent, _kind) in enumerate(declarations):
        if decl_name != name:
            continue
        spans.append((number, _span_end(declarations, position, len(lines))))
    return spans
    spans: list[Range] = []
    for position, (number, decl_name, indent) in enumerate(declarations):
        if decl_name != name:
            continue
        end = next(
            (
                declarations[later][0] - 1
                for later in range(position + 1, len(declarations))
                if declarations[later][2] <= indent
            ),
            len(lines),
        )
        spans.append((number, end))
    return spans


def resolve_symbol(repo: Path, path: str, name: str) -> list[Range]:
    """Declaration spans of `name` in the repo file; [] when unresolvable."""
    decl_re = SYMBOL_DECLARATION_RES.get(Path(path).suffix)
    if decl_re is None:
        return []
    target = anchor_target(repo, path)
    if target is None or not target.is_file():
        return []
    return symbol_spans(read_lines(target), decl_re, name)


def enclosing_symbol(
    lines: list[str], decl_re: re.Pattern | None, start: int, end: int
) -> tuple[str, Range] | None:
    """The innermost declaration whose span contains [start, end], or None.

    Local val/var declarations are not candidates: they name a line, not a
    unit of behavior, and their names collide too easily to anchor on.
    """
    if decl_re is None or start < 1 or end < start:
        return None
    scan = _code_lines(lines)
    declarations = _declarations(scan, decl_re)
    spans = [
        (declarations[position][0], _span_end(declarations, position, len(lines)))
        for position in range(len(declarations))
    ]
    best: tuple[str, Range, int] | None = None
    for position, (number, decl_name, indent, _kind) in enumerate(declarations):
        if _is_local_value(declarations, position, spans):
            continue
        span_end = spans[position][1]
        if number <= start and end <= span_end:
            if best is None or indent > best[2]:
                best = (decl_name, (number, span_end), indent)
    return (best[0], best[1]) if best is not None else None


def symbol_anchor_state(repo: Path, item: dict) -> dict:
    """Where one evidence item's `symbol:` anchor stands against the worktree.

    `absent`/`ignored` mean "behave exactly like an anchor without `symbol:`"
    (ignored also carries a warning-worthy `ignore` reason). `ok` is in bounds
    inside the unique span, `drifted` is broken or off a unique span, and
    `failed` is zero or ambiguous declarations — the error case.
    """
    symbol = item.get("symbol")
    if symbol is None:
        return {"status": "absent"}
    try:
        path, start, end = parse_anchor(item["anchor"])
    except AriError:
        # The structural check reports the malformed anchor itself.
        return {"status": "absent"}
    if not isinstance(symbol, str) or not symbol.strip():
        return {"status": "ignored", "ignore": f"symbol must be a non-empty string, got {symbol!r}; ignored"}
    name = symbol.strip()
    if item.get("plural"):
        return {
            "status": "ignored",
            "ignore": f"symbol {name} is ignored on an `anchors:` list; it can only name a single `anchor:` range",
        }
    if start is None:
        return {
            "status": "ignored",
            "ignore": f"symbol {name} on {item['anchor']} is ignored: the anchor has no line range",
        }
    suffix = Path(path).suffix
    if suffix not in SYMBOL_DECLARATION_RES:
        return {
            "status": "ignored",
            "ignore": f"symbol {name} on {item['anchor']} is ignored: no declaration rules for {suffix or 'this file type'}",
        }
    end_line = end if end is not None else start
    problem = check_anchor(repo, item["anchor"])
    spans = resolve_symbol(repo, path, name)
    state = {
        "symbol": name, "path": path, "start": start, "end": end_line,
        "spans": spans, "problem": problem,
    }
    if problem and problem.startswith("bad line range"):
        # A structurally impossible range is a model typo, not drift: keep it
        # an error even when the symbol resolves.
        state["status"] = "failed"
        state["note"] = problem
        return state
    if len(spans) == 1:
        span_start, span_end = spans[0]
        if problem is None and span_start <= start and end_line <= span_end:
            state["status"] = "ok"
        else:
            state["status"] = "drifted"
            state["span"] = spans[0]
        return state
    state["status"] = "failed"
    state["note"] = "not found" if not spans else f"ambiguous ({len(spans)} declarations)"
    return state


def repair_anchor_in_lines(
    old_lines: list[str],
    new_lines: list[str],
    decl_re: re.Pattern | None,
    name: str,
    start: int,
    end: int,
) -> dict:
    """Repair a drifted symbol anchor against two versions of one file.

    The repair keeps the range length. With a unique span on both sides it
    first tries the anchor's offset inside the symbol's old span; when the
    tracked text is no longer there (it moved inside the symbol, or the name
    now resolves to several declarations) it searches every candidate span
    for the anchored text. A repair is only ever returned when exactly one
    landing spot holds the tracked text — a wrong anchor is worse than a
    refusal.
    """
    new_spans = symbol_spans(new_lines, decl_re, name)
    if not new_spans:
        return {"error": f"symbol {name} was not found", "cause": "edited-in-range"}
    tracked = old_lines[start - 1:end]
    first = tracked[0] if tracked else ""
    length = end - start

    old_spans = symbol_spans(old_lines, decl_re, name)
    if len(new_spans) == 1 and len(old_spans) == 1:
        new_start, new_end = new_spans[0]
        old_start, _old_end = old_spans[0]
        candidate = new_start + (start - old_start)
        if (
            old_start <= start
            and new_start <= candidate
            and candidate + length <= new_end
            and candidate + length <= len(new_lines)
            and new_lines[candidate - 1:candidate + length] == tracked
        ):
            return {"start": candidate, "end": candidate + length, "how": "offset"}
        if (
            old_start <= start
            and 1 <= candidate <= len(new_lines)
            and new_lines[candidate - 1] == first
            and candidate + length <= new_end
            and candidate + length <= len(new_lines)
        ):
            # The offset holds for the first line; later lines were edited.
            return {"start": candidate, "end": candidate + length, "how": "offset-first"}
    # The content moved inside the symbol, or the symbol is ambiguous: find
    # the anchored block, then its first line, inside each candidate span.
    repairs: list[tuple[int, str]] = []
    ambiguous_spans = 0
    tight_spans = 0
    for span_start, span_end in new_spans:
        span_lines = new_lines[span_start - 1:span_end]
        block_hits = [
            index
            for index in range(0, len(span_lines) - length)
            if span_lines[index:index + length + 1] == tracked
        ]
        if len(block_hits) == 1:
            repairs.append((span_start + block_hits[0], "content"))
            continue
        if len(block_hits) > 1:
            ambiguous_spans += 1
            continue
        if not first.strip():
            continue
        line_hits = [
            number
            for number in range(span_start, min(span_end, len(new_lines)) + 1)
            if new_lines[number - 1] == first
        ]
        if len(line_hits) == 1:
            if line_hits[0] + length <= span_end:
                repairs.append((line_hits[0], "first-line"))
            else:
                tight_spans += 1
        elif len(line_hits) > 1:
            ambiguous_spans += 1
    if len(repairs) == 1:
        found, how = repairs[0]
        return {"start": found, "end": found + length, "how": how}
    if len(repairs) > 1:
        return {
            "error": f"the anchored text appears in {len(repairs)} "
            f"declarations named {name}",
            "cause": "ambiguous",
        }
    if ambiguous_spans:
        return {
            "error": f"the anchored text appears repeatedly inside {name}; "
            "re-anchor by hand",
            "cause": "ambiguous",
        }
    if tight_spans:
        return {
            "error": f"the anchored first line survives inside {name} "
            "but the range no longer fits; re-anchor by hand",
            "cause": "edited-in-range",
        }
    return {
        "error": f"the anchored lines are gone from {name}'s span; re-anchor by hand",
        "cause": "edited-in-range",
    }


def anchor_repair(
    repo: Path,
    node: dict,
    item: dict,
    *,
    rev: str | None = None,
    show_lines=None,
) -> dict:
    """The repair for a drifted symbol anchor, or a refusal.

    The anchor's tracked content is its range at the commit the node was
    verified against (`generated_at`, or `rev`); the repair locates that
    content inside the symbol's current span, keeping the range length. A
    refusal explains why the repair is not safe to write.
    """
    path, start, end = parse_anchor(item["anchor"])
    end = end if end is not None else start
    name = str(item.get("symbol") or "").strip()
    base = (rev if rev is not None else str(node.get("generated_at") or "")).strip()
    if not base:
        return {
            "error": f"node {node.get('id')} has no generated_at to measure drift from",
            "unmeasurable": True, "cause": "stale-at-base",
        }
    resolved = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    if resolved is None or not resolved.strip():
        return {
            "error": f"generated_at {base} is not a commit in this repository",
            "unmeasurable": True, "cause": "stale-at-base",
        }
    sha = resolved.strip()

    def default_show(rev_sha: str, rel: str) -> list[str] | None:
        text = git_ok(repo, "show", f"{rev_sha}:{rel}")
        return text.splitlines() if text is not None else None

    show = show_lines or default_show
    old_lines = show(sha, path)
    if old_lines is None:
        return {
            "error": f"{path} did not exist at {sha[:8]}",
            "unmeasurable": True, "cause": "stale-at-base",
        }
    target = anchor_target(repo, path)
    if target is None or not target.is_file():
        return {"error": f"{path} is gone from the worktree", "cause": "gone"}
    new_lines = read_lines(target)
    result = repair_anchor_in_lines(
        old_lines, new_lines, SYMBOL_DECLARATION_RES.get(Path(path).suffix), name, start, end
    )
    if "error" in result:
        return result
    new_start, new_end = result["start"], result["end"]
    if new_start == start and new_end == end:
        return {"error": "the computed repair is the anchor it replaces", "in_place": True}
    return {"start": new_start, "end": new_end, "to": f"{path}:{new_start}-{new_end}", "how": result.get("how")}


# --------------------------------------------------------- moved-code (D-58)
#
# A file that is added while the same diff removes a large block elsewhere is
# usually a move, not new code — and `git diff -M` only scores renames, so the
# new path arrives unattributed. The check below is deliberately stricter than
# git's own: an added file is a move target only when at least MOVED_MIN_LINES
# identical nonblank lines reappear from one removed modeled file AND those
# lines are MOVED_MIN_RATIO of everything the file adds. Shared imports,
# license headers, and short boilerplate can never qualify.


MOVED_MIN_LINES = 20
MOVED_MIN_RATIO = 0.30

_MOVED_CALL_RE = re.compile(r"(?<![\w.])(\w+)\.(\w+)\s*\(")
_RECEIVER_TYPE_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*:\s*([A-Z][A-Za-z0-9_]*)")
_CALLABLE_DECL_KINDS = {"fun", "class", "object", "interface", "typealias", "enum"}
_TYPE_DECL_KINDS = {"class", "object", "interface", "enum"}
# A member named `resolve`, `persist`, or `run` is a claim about vocabulary,
# not about one behavior — half the codebase declares one. The link needs a
# distinctive name or it is noise, so these never seed a `moved-call` reason.
MOVED_CALL_STOPWORDS = {
    "add", "apply", "close", "contains", "count", "decide", "drop", "equals",
    "exists", "find", "first", "get", "hashcode", "insert", "isnotblank",
    "isnotempty", "label", "length", "persist", "resolve", "run", "set",
    "size", "split", "startsWith".lower(), "take", "tostring", "trim",
    "update", "valueof",
}


def _moved_line_ok(line: str) -> bool:
    """A line distinctive enough to count toward a move.

    Short lines (`}`, `else`, `continue;`) cannot witness that two files
    share code, and imports/package declarations repeat across every file a
    module owns — they boilerplate-match any refactor, so they never count.
    """
    if len(line) < 8:
        return False
    return not line.startswith(("import ", "package "))


def detect_moved_files(change: Change, modeled_paths: set[str]) -> dict[str, dict[str, list[str]]]:
    """Added file -> {removed-from path -> matching lines}, per D-58.

    Only removals from a *modeled* file count: code that moved out of an
    unmodeled file tells the reviewer nothing about the mapped behaviors.
    """
    removed = {
        path: {line.strip() for line in lines if _moved_line_ok(line.strip())}
        for path, lines in change.removed_lines.items()
        if path in modeled_paths
    }
    removed = {path: lines for path, lines in removed.items() if lines}
    if not removed:
        return {}
    moves: dict[str, dict[str, list[str]]] = {}
    for path, record in change.files.items():
        # `untracked` is the worktree-side name for a not-yet-added file.
        if record.status not in {"added", "untracked"}:
            continue
        # Distinct lines only: a file that repeats one boilerplate line many
        # times must not multiply its way over the thresholds.
        added = list(dict.fromkeys(
            line.strip()
            for line in change.added_lines.get(path) or []
            if _moved_line_ok(line.strip())
        ))
        if not added:
            continue
        sources = {
            source: matched
            for source, rset in removed.items()
            if len(matched := [line for line in added if line in rset]) >= MOVED_MIN_LINES
            and len(matched) / len(added) >= MOVED_MIN_RATIO
        }
        if sources:
            moves[path] = sources
    return moves


def moved_type_files(
    repo: Path, modeled_paths: set[str], lines_cache: dict[str, list[str]]
) -> dict[str, str]:
    """Type name -> modeled file that declares it, for receiver resolution.

    A name declared in two modeled files resolves to neither: ambiguity is
    answered with silence, not a guess. Declaration lookups always read the
    worktree: for a `commits`-spec diff a file edited since `head` can yield
    stale or missing declarations — a missed `moved-call`, never a wrong one.
    """
    files: dict[str, str] = {}
    ambiguous: set[str] = set()
    for path in sorted(modeled_paths):
        decl_re = SYMBOL_DECLARATION_RES.get(Path(path).suffix)
        if decl_re is None:
            continue
        scan = _code_lines(read_path_lines(repo, lines_cache, path))
        for _num, name, _indent, kind in _declarations(scan, decl_re):
            if kind not in _TYPE_DECL_KINDS or len(name) < SYMBOL_MIN_LENGTH:
                continue
            if name in files and files[name] != path:
                ambiguous.add(name)
            else:
                files[name] = path
    for name in ambiguous:
        files.pop(name, None)
    return files


def anchored_declarations(
    repo: Path, node: dict, lines_cache: dict[str, list[str]]
) -> dict[str, str]:
    """Callable/type declarations whose declaration line sits inside one of the
    node's anchors — the interface the claim's evidence actually names. Reads
    the worktree, so a `commits`-spec diff against an older head can miss a
    declaration added since; a miss is a lost link, not a wrong one."""
    out: dict[str, str] = {}
    for anchor in node_anchors(node):
        path, start, end = parse_anchor(anchor)
        if start is None:
            continue
        decl_re = SYMBOL_DECLARATION_RES.get(Path(path).suffix)
        if decl_re is None:
            continue
        scan = _code_lines(read_path_lines(repo, lines_cache, path))
        last = end if end is not None else start
        for number, name, _indent, kind in _declarations(scan, decl_re):
            if (
                kind in _CALLABLE_DECL_KINDS
                and len(name) >= SYMBOL_MIN_LENGTH
                and start <= number <= last
            ):
                out.setdefault(name, path)
    return out


def moved_calls(
    lines: list[str],
) -> dict[str, set[str]]:
    """Member name -> receiver types called in an added file's lines.

    Receivers are resolved two ways, both shallow and documented: a `name:
    Type` binding anywhere in the file (ctor params, fields, locals), and a
    receiver that is itself capitalized (an object or class call). Nothing is
    resolved from imports. Comments and strings are blanked first so a call
    written in prose cannot seed a `moved-call` link.
    """
    lines = _code_lines(lines)
    bindings: dict[str, str] = {}
    for line in lines:
        for match in _RECEIVER_TYPE_RE.finditer(line):
            bindings.setdefault(match.group(1), match.group(2))
    calls: dict[str, set[str]] = {}
    for match in _MOVED_CALL_RE.finditer("\n".join(lines)):
        receiver, member = match.group(1), match.group(2)
        if len(member) < SYMBOL_MIN_LENGTH or member.lower() in MOVED_CALL_STOPWORDS:
            continue
        rtype = bindings.get(receiver) or (receiver if receiver[:1].isupper() else None)
        if rtype:
            calls.setdefault(member, set()).add(rtype)
    return calls


def compute_impact(
    repo: Path,
    model: Model,
    change: Change,
    report: dict | None = None,
    review_change: Change | None = None,
) -> dict:
    """One deterministic answer: why each behavior/behavior-adjacent item matters.

    `review_change` is the change a disposition is stored against: normally the
    selected report's task range, even when the caller is viewing `HEAD`. It
    affects only the review block; every behavior, surface, and gap describes
    the viewed `change`.
    """
    by_id = model.by_id()
    active_nodes = [node for node in model.nodes if not is_retired(node)]
    active_surfaces = {
        surface_id: surface
        for surface_id, surface in model.surfaces.items()
        if not is_retired(surface)
    }
    resources = resource_diff(repo, change, model.strings_patterns)
    file_keys = resources.keys
    # C-198: hunks that only move comments or whitespace still list what they
    # reach, but their reasons carry `optional_reason` and stop requiring an
    # answer or seeding the dependency walk.
    comment_only_files, code_ranges = comment_only_evidence(change)

    behaviors: dict[str, dict] = {}
    reasons_by_id: dict[str, list[dict]] = defaultdict(list)
    touched_by_id: dict[str, set[str]] = defaultdict(set)
    evidence_paths: dict[str, set[str]] = defaultdict(set)
    reread_by_id: dict[str, list[dict]] = defaultdict(list)

    # 1. Evidence: changed lines under a claim, invariant, or failure mode.
    # Every hit also lands on the behavior's re-read list (D-57): the answer to
    # "does this claim still hold" starts by re-reading the claims whose
    # evidence just changed, not by trusting the card.
    for node in active_nodes:
        node_id = node["id"]
        for item in node_evidence(node):
            path, start, end = parse_anchor(item["anchor"])
            if start is None or start < 1 or (end if end is not None else start) < start:
                continue
            hits = [rng for rng in change.ranges.get(path, []) if overlaps((start, end if end is not None else start), rng)]
            if not hits:
                continue
            reason = {
                "kind": item["kind"],
                "confidence": "direct",
                "text": item["text"],
                "anchor": item["anchor"],
                "changed": merged_ranges(hits),
            }
            if item.get("source"):
                reason["source"] = item["source"]
            span = (start, end if end is not None else start)
            if path in code_ranges and not any(overlaps(span, rng) for rng in code_ranges[path]):
                reason["optional_reason"] = COMMENT_ONLY_REASON
            reasons_by_id[node_id].append(reason)
            touched_by_id[node_id].add(path)
            evidence_paths[node_id].add(path)
            reread_by_id[node_id].append({
                "kind": item["kind"],
                "index": item["index"],
                "text": item["text"],
                "anchor": item["anchor"],
            })

    # 2. Scope: a node names the changed file, but no anchored line matched.
    for node in active_nodes:
        node_id = node["id"]
        in_scope = sorted(change.paths & node_paths(node))
        if not in_scope:
            continue
        extra = [path for path in in_scope if path not in evidence_paths[node_id]]
        touched_by_id[node_id].update(in_scope)
        for path in extra[:8]:
            reason = {
                "kind": "scope",
                "confidence": "broad",
                "path": path,
                "status": change_status(change, path),
            }
            # Exact changed lines turn "this file is in scope" into something the
            # developer can check. No anchored line on those ranges keeps the
            # reason broad; the pane says that instead of implying an anchor hit.
            ranges = change.ranges.get(path, [])
            if ranges:
                reason["changed"] = merged_ranges(ranges)
            if path in comment_only_files:
                reason["optional_reason"] = COMMENT_ONLY_REASON
            reasons_by_id[node_id].append(reason)

    # 3. Surfaces: a surface file changed, or keys it owns were added/removed.
    surfaces: dict[str, dict] = {}
    for surface_id, surface in active_surfaces.items():
        reasons: list[dict] = []
        rel = surface.get("file")
        if isinstance(rel, str) and rel in change.paths:
            reason = {
                "kind": "surface-file",
                "confidence": "direct",
                "path": rel,
                "status": change_status(change, rel),
            }
            ranges = change.ranges.get(rel, [])
            if ranges:
                reason["changed"] = merged_ranges(ranges)
            declared = [str(key) for key in (surface.get("keys") or [])]
            if declared:
                # A file-scope hit only counts as direct when a changed line
                # names one of the surface's keys; any other edit is broad.
                pattern = re.compile(
                    r"(?<![A-Za-z0-9_])(?:"
                    + "|".join(re.escape(key) for key in declared)
                    + r")(?![A-Za-z0-9_])"
                )
                touched = change.added_lines.get(rel, []) + change.removed_lines.get(rel, [])
                found = sorted({key for line in touched for key in pattern.findall(line)})
                if rel in resources.current:
                    found = sorted(set(declared).intersection(file_keys.get(rel, [])))
                if found:
                    reason["keys"] = found
                else:
                    reason["confidence"] = "broad"
                    reason["text"] = "the file changed, but no changed line mentions this surface's keys"
                    if is_strings_path(rel, model.strings_patterns) and rel in file_keys:
                        reason["optional_reason"] = "no changed string key belongs to this surface"
            if rel in comment_only_files:
                reason["optional_reason"] = COMMENT_ONLY_REASON
            reasons.append(reason)
        owned = [key for key in (surface.get("keys") or []) if any(key in keys for keys in file_keys.values())]
        if owned:
            reasons.append({"kind": "surface-key", "confidence": "direct", "keys": sorted(set(owned))})
        if not reasons:
            continue
        surfaces[surface_id] = {
            "id": surface_id,
            "title": surface.get("title", ""),
            "kind": surface.get("kind", ""),
            "file": surface.get("file", ""),
            "keys": surface.get("keys") or [],
            "note": surface.get("note", ""),
            "confidence": min(
                (reason["confidence"] for reason in reasons),
                key=lambda value: CONFIDENCE_RANK.get(value, 9),
            ),
            "reasons": reasons,
            "behaviors": [],
        }

    # 3b. Copy added or removed under a changed string key with no modeled
    # surface is an explicit gap, not a silently unmodeled file.
    claimed_keys = {
        str(key)
        for surface in active_surfaces.values()
        for key in (surface.get("keys") or [])
    }
    # Locale mirrors collapse onto their base file (C-199): one item per base,
    # listing every unclaimed key changed in the base or any mirror; locale
    # parity stays `verify`'s missing-locale-key check. A group that only
    # deletes keys is optional (C-206) — dead copy has no surface to register.
    missing_groups: dict[str, dict[str, list[str]]] = {}
    for path, keys in sorted(file_keys.items()):
        unclaimed = [key for key in keys if str(key) not in claimed_keys]
        if unclaimed:
            base = locale_mirror_base(path, model) or path
            missing_groups.setdefault(base, {})[path] = unclaimed
    missing_surfaces: list[dict] = []
    missing_key_inputs: dict[str, set[tuple[str, str, str]]] = {}
    for base, members in sorted(missing_groups.items()):
        unclaimed = sorted({key for keys in members.values() for key in keys})
        mirrors = sorted(path for path in members if path != base)
        added_keys = {key for path in members for key in resources.current[path]}
        reason = {
            "kind": "missing-surface",
            "confidence": "direct",
            "path": base,
            "keys": unclaimed,
            "status": change_status(change, base) if base in change.paths else "unchanged",
            "changed": merged_ranges(change.ranges.get(base, [])),
            "text": "changed string keys are not declared by any mapped surface",
        }
        entry = {
            "id": base,
            "file": base,
            "title": f"copy with no surface: {base}",
            "keys": unclaimed,
            "confidence": "direct",
            "reasons": [reason],
            "behaviors": [],
            "review_key": f"missing-surface:{base}",
        }
        if mirrors:
            reason["mirrors"] = entry["mirrors"] = mirrors
        if not added_keys & set(unclaimed):
            reason["optional_reason"] = entry["optional_reason"] = "only deletes string keys"
        # The answer binds to the base file's diff plus the changed lines for
        # each unclaimed key. The key-line digests matter most when only a
        # mirror changed: the unchanged base file then contributes no record,
        # but editing the translation still reopens the answer.
        key_inputs: set[tuple[str, str, str]] = set()
        for path, keys in members.items():
            changed_lines = (change.added_lines.get(path) or []) + (change.removed_lines.get(path) or [])
            for key in keys:
                owned_lines = [line for line in changed_lines if key in line]
                digest = resources.digests.get((path, key))
                if digest or owned_lines:
                    key_inputs.add((key, path, digest or line_digest(owned_lines)))
        missing_key_inputs[base] = key_inputs
        missing_surfaces.append(entry)

    # 4. A surface-only change still names the behaviors that describe it.
    # Only a direct surface hit promotes the behavior: a file that moved without
    # touching the surface's keys is weak evidence that the copy drifted.
    for node in active_nodes:
        node_id = node["id"]
        linked = [surface_id for surface_id in node.get("surfaces") or [] if surface_id in surfaces]
        if not linked:
            continue
        for surface_id in linked:
            surfaces[surface_id]["behaviors"].append(node_id)
            if not any(
                reason["confidence"] == "direct" and not reason.get("optional_reason")
                for reason in surfaces[surface_id]["reasons"]
            ):
                continue
            # A comment-only reason (C-198) does not count as a changed behavior.
            if any(not reason.get("optional_reason") for reason in reasons_by_id[node_id]):
                continue
            reasons_by_id[node_id].append({
                "kind": "surface",
                "confidence": "surface",
                "surface": surface_id,
                "text": "this behavior ships the copy in that surface",
            })

    # 4c. Moved code: an added file that is mostly lines removed from a modeled
    # file in the same diff is that file's code at a new address, not unmodeled
    # new code (D-58). Two attributions follow, both at `broad`: every node
    # that models the source file gets a `moved-from` reason, and a node whose
    # anchors declare a member the moved code calls gets a `moved-call`
    # reason — the moved block is a caller of that behavior's interface, which
    # is how a refactor's impact reaches nodes that never named either file.
    modeled_paths = {path for node in active_nodes for path in node_paths(node)}
    for record in change.files.values():
        if record.old_path and record.old_path in modeled_paths:
            modeled_paths.add(record.path)
    moves = detect_moved_files(change, modeled_paths)
    if moves:
        move_lines_cache: dict[str, list[str]] = {}
        type_files = moved_type_files(repo, modeled_paths, move_lines_cache)
        declarations = {
            node["id"]: anchored_declarations(repo, node, move_lines_cache)
            for node in active_nodes
        }
        for added_path, sources in sorted(moves.items()):
            modeled_paths.add(added_path)
            changed_ranges = merged_ranges(change.ranges.get(added_path, []))
            for source in sorted(sources):
                for node in active_nodes:
                    if source not in node_paths(node):
                        continue
                    touched_by_id[node["id"]].add(added_path)
                    reasons_by_id[node["id"]].append({
                        "kind": "moved-from",
                        "confidence": "broad",
                        "path": added_path,
                        "from": source,
                        "changed": changed_ranges,
                        "text": f"code moved from {source} into {added_path}",
                    })
            calls = moved_calls(change.added_lines.get(added_path) or [])
            for member, rtypes in sorted(calls.items()):
                for rtype in sorted(rtypes):
                    decl_file = type_files.get(rtype)
                    if decl_file is None or decl_file == added_path:
                        continue
                    for node in active_nodes:
                        node_id = node["id"]
                        if declarations[node_id].get(member) != decl_file:
                            continue
                        touched_by_id[node_id].add(added_path)
                        reasons_by_id[node_id].append({
                            "kind": "moved-call",
                            "confidence": "broad",
                            "path": added_path,
                            "from": sorted(sources),
                            "member": member,
                            "changed": changed_ranges,
                            "text": (
                                f"code moved into {added_path} calls {member} "
                                f"in {decl_file}"
                            ),
                        })

    # 5. Reverse dependencies: a changed behavior moves everything downstream.
    # Keep the confidence of the node that started the chain: a dependent of a
    # file-scope hit is weaker evidence than a dependent of an anchored change,
    # and the pane must be able to say which one it is showing. Only a behavior
    # change seeds the walk — a direct root propagates without bound, a broad
    # (file-scope) root reaches one step, and a surface-only root does not
    # propagate at all. When paths compete, the strongest root wins, then the
    # shortest path (D-47). A comment-only reason (C-198) seeds nothing.
    reverse = build_reverse_deps(model)
    direct_ids = set(reasons_by_id)
    root_confidence = {
        node_id: min(
            (reason["confidence"] for reason in reasons if not reason.get("optional_reason")),
            key=lambda value: CONFIDENCE_RANK.get(value, 9),
            default="optional",
        )
        for node_id, reasons in reasons_by_id.items()
    }
    broad_rank = CONFIDENCE_RANK["broad"]
    seeds = sorted(
        (node_id for node_id in reasons_by_id if root_confidence.get(node_id) in {"direct", "broad"}),
        key=lambda node_id: (CONFIDENCE_RANK.get(root_confidence[node_id], 9), node_id),
    )
    dependents: dict[str, list[str]] = {}
    best: dict[str, tuple[int, int]] = {}
    queue: deque[tuple[str, list[str], int]] = deque(
        (seed, [seed], CONFIDENCE_RANK.get(root_confidence[seed], 9)) for seed in seeds
    )
    while queue:
        current, path, root_rank = queue.popleft()
        for dependent in reverse.get(current, []):
            depth = len(path)
            if root_rank == broad_rank and depth > 1:
                continue
            score = (root_rank, depth)
            if best.get(dependent, (9, len(model.nodes) + 1)) <= score:
                continue
            best[dependent] = score
            dependents[dependent] = path + [dependent]
            queue.append((dependent, path + [dependent], root_rank))

    for node_id, path in dependents.items():
        if node_id in direct_ids:
            # Already reported with direct evidence; the indirect path adds no review item.
            continue
        origin = path[0]
        confidence = root_confidence.get(origin, "broad")
        origin_reason = next(
            (reason for reason in reasons_by_id.get(origin, []) if reason["confidence"] == confidence),
            {},
        )
        reasons_by_id[node_id].append({
            "kind": "dependent",
            "confidence": "indirect",
            "via": path,
            "behavior": node_id,
            "origin": origin,
            "origin_confidence": confidence,
            "origin_kind": origin_reason.get("kind", ""),
            "text": f"depends on {path[-2]}",
        })

    # 6. Assemble behaviors with their reason sets and surfaces.
    for node_id, reasons in reasons_by_id.items():
        node = by_id.get(node_id, {})
        confidence = min((reason["confidence"] for reason in reasons), key=lambda value: CONFIDENCE_RANK.get(value, 9))
        evidence = [reason for reason in reasons if reason["confidence"] == "direct"]
        behaviors[node_id] = {
            "id": node_id,
            "title": node.get("title", ""),
            "l0": str(node.get("l0", "")).strip(),
            "level": node.get("level", "flow"),
            "group": node.get("group"),
            "generated_at": node.get("generated_at"),
            "confidence": confidence,
            "reasons": reasons,
            "touched": sorted(touched_by_id.get(node_id, set())),
            "claims_touched": [reason for reason in reasons if reason["kind"] == "claim"],
            "invariants_touched": [reason for reason in reasons if reason["kind"] == "invariant"],
            "failure_modes_touched": [reason for reason in reasons if reason["kind"] == "failure_mode"],
            "surfaces": [
                {**model.surfaces[surface_id], "id": surface_id}
                for surface_id in node.get("surfaces") or []
                if surface_id in model.surfaces
            ],
        }

    # 5b. Rank file-scope hits by changed-symbol use (experimental, D-51): when
    # a broad behavior's anchored code names a symbol the diff touched, the
    # scope reason names the link and the hit sorts above plain scope rows.
    # Ranking and explanation only — `required`, `reconciled`, and the returned
    # set do not move.
    scope_paths = {
        str(reason["path"])
        for reasons in reasons_by_id.values()
        for reason in reasons
        if reason.get("kind") == "scope" and reason.get("path")
    }
    # The changed-symbol set is also the re-read signal for `symbol:` anchors
    # (D-57): an item whose declaration changed belongs on the list even when
    # its own lines did not.
    symbol_evidence_paths = {
        parse_anchor(item["anchor"])[0]
        for node in model.nodes
        for item in node_evidence(node)
        if isinstance(item.get("symbol"), str) and item["symbol"].strip()
    }
    symbol_paths = scope_paths | symbol_evidence_paths
    path_lines_cache: dict[str, list[str]] = {}
    symbols_by_path = (
        changed_symbols_by_path(repo, model, change, symbol_paths, path_lines_cache)
        if symbol_paths
        else {}
    )
    if symbols_by_path:
        anchor_texts: dict[str, str] = {}
        for behavior in behaviors.values():
            if behavior["confidence"] != "broad":
                continue
            for reason in behavior["reasons"]:
                if reason.get("kind") != "scope":
                    continue
                candidates = symbols_by_path.get(str(reason.get("path") or ""))
                if not candidates:
                    continue
                if behavior["id"] not in anchor_texts:
                    anchor_texts[behavior["id"]] = anchored_range_text(
                        repo, by_id.get(behavior["id"], {}), path_lines_cache
                    )
                if not anchor_texts[behavior["id"]]:
                    continue
                matched = sorted(
                    set(identifier_pattern(candidates).findall(anchor_texts[behavior["id"]]))
                )
                if matched:
                    reason["symbols"] = matched
                    named = ", ".join(f"`{name}`" for name in matched[:6])
                    reason["text"] = f"anchored code uses changed {named}" + (
                        f", +{len(matched) - 6} more" if len(matched) > 6 else ""
                    )

    # 5c. Shared prefs file (C-204): a node that declares `state.prefs` answers
    # for a file-scope hit on `prefs_file` only when the diff touches one of
    # those prefs. No anchored overlap and no changed-symbol link (5b) are
    # preconditions. When `prefs` is undeclared or empty, symbols in anchored
    # ranges inside the prefs file are the conservative fallback.
    prefs_path = model.config.get("prefs_file")
    touches_pref = (
        pref_matcher(repo, model, change, path_lines_cache)
        if isinstance(prefs_path, str) and prefs_path in scope_paths
        else None
    )
    if touches_pref is not None:
        for behavior in behaviors.values():
            node = by_id.get(behavior["id"]) or {}
            prefs = pref_filter_symbols(repo, node, prefs_path, path_lines_cache)
            if not prefs or any(touches_pref(name) for name in prefs):
                continue
            for reason in behavior["reasons"]:
                if (
                    reason.get("kind") == "scope" and reason.get("path") == prefs_path
                    and not reason.get("symbols") and not reason.get("optional_reason")
                ):
                    shown = ", ".join(prefs[:4]) + (f", +{len(prefs) - 4} more" if len(prefs) > 4 else "")
                    reason["optional_reason"] = f"no changed line touches this node's prefs ({shown})"

    # 5d. Shared strings files (C-210): a behavior listing `strings.xml` in
    # `files:` answers for a file-scope hit only when the diff touches a key
    # declared by its linked surfaces (or anchored inside that strings file).
    # Unclaimed new keys already surface as a required `missing-surface` item.
    strings_scope_paths = [
        path for path in scope_paths
        if is_strings_path(path, model.strings_patterns) and path in file_keys
    ]
    if strings_scope_paths:
        for strings_path in strings_scope_paths:
            changed_keys_set = set(file_keys[strings_path])
            changed_lines = (
                (change.added_lines.get(strings_path) or [])
                + (change.removed_lines.get(strings_path) or [])
            )
            for behavior in behaviors.values():
                node = by_id.get(behavior["id"]) or {}
                node_keys = strings_filter_keys(resources, model, node, strings_path)
                if not node_keys:
                    continue
                if any(key in changed_keys_set for key in node_keys):
                    continue
                pattern = identifier_pattern(node_keys)
                if any(pattern.search(line) for line in changed_lines):
                    continue
                for reason in behavior["reasons"]:
                    if (
                        reason.get("kind") == "scope" and reason.get("path") == strings_path
                        and not reason.get("symbols") and not reason.get("optional_reason")
                    ):
                        shown = ", ".join(node_keys[:4]) + (
                            f", +{len(node_keys) - 4} more" if len(node_keys) > 4 else ""
                        )
                        reason["optional_reason"] = (
                            f"no changed string key belongs to this node ({shown})"
                        )

    # A behavior whose every own reason is optional (C-198, C-204, C-210) is
    # listed but owes no answer — unless copy it ships changed directly.
    for behavior in behaviors.values():
        own = [reason for reason in behavior["reasons"] if reason["confidence"] != "indirect"]
        if not own or not all(reason.get("optional_reason") for reason in own):
            continue
        linked_direct = any(
            reason["confidence"] == "direct" and not reason.get("optional_reason")
            for surface_id in (by_id.get(behavior["id"]) or {}).get("surfaces") or []
            for reason in (surfaces.get(surface_id) or {}).get("reasons") or []
        )
        if not linked_direct:
            behavior["optional_reason"] = "; ".join(
                dict.fromkeys(str(reason["optional_reason"]) for reason in own)
            )

    ordered = sorted(
        behaviors.values(),
        key=lambda item: (
            CONFIDENCE_RANK.get(item["confidence"], 9),
            0 if any(reason.get("symbols") for reason in item["reasons"]) else 1,
            -len([reason for reason in item["reasons"] if reason["confidence"] == "direct"]),
            -len(item["touched"]),
            item["id"],
        ),
    )

    # 6a. Re-read entries whose `symbol` (C1) is in the changed-symbol set even
    # though the anchor's own lines did not overlap — the declaration moved or
    # was edited around the claim, which is exactly the drift an agent must not
    # inherit (D-57).
    if symbols_by_path:
        for node in active_nodes:
            node_id = node["id"]
            if node_id not in behaviors:
                continue
            seen = {
                (item["kind"], item["index"], item["anchor"]): item
                for item in reread_by_id[node_id]
            }
            for item in node_evidence(node):
                key = (item["kind"], item["index"], item["anchor"])
                symbol = item.get("symbol")
                if not isinstance(symbol, str) or not symbol.strip():
                    continue
                if symbol not in (symbols_by_path.get(parse_anchor(item["anchor"])[0]) or []):
                    continue
                existing = seen.get(key)
                if existing is not None:
                    # Anchored by changed lines AND by a changed declaration:
                    # keep both signals on the one entry.
                    existing["symbol"] = symbol
                    if existing.get("via") != "symbol":
                        existing["via"] = "anchor+symbol"
                    continue
                entry = {
                    "kind": item["kind"],
                    "index": item["index"],
                    "text": item["text"],
                    "anchor": item["anchor"],
                    "symbol": symbol,
                    "via": "symbol",
                }
                reread_by_id[node_id].append(entry)
                seen[key] = entry
    for behavior in ordered:
        behavior["reread"] = reread_by_id.get(behavior["id"], [])

    # 6b. Every returned behavior puts its shipped copy into the review set, even
    # when the copy file itself did not change. Downstream dependents inherit the
    # dependency path so the reviewer can see why the copy is in the set.
    for behavior in ordered:
        node = by_id.get(behavior["id"]) or {}
        dependent = next(
            (reason for reason in behavior["reasons"] if reason["kind"] == "dependent"),
            None,
        )
        for surface_id in node.get("surfaces") or []:
            surface = active_surfaces.get(surface_id)
            if surface is None:
                continue
            entry = surfaces.get(surface_id)
            if entry is None:
                entry = {
                    "id": surface_id,
                    "title": surface.get("title", ""),
                    "kind": surface.get("kind", ""),
                    "file": surface.get("file", ""),
                    "keys": surface.get("keys") or [],
                    "note": surface.get("note", ""),
                    "confidence": behavior["confidence"],
                    "reasons": [],
                    "behaviors": [],
                }
                surfaces[surface_id] = entry
            if behavior["id"] not in entry["behaviors"]:
                entry["behaviors"].append(behavior["id"])
            if dependent is not None:
                reason = {
                    "kind": "dependent-surface",
                    "confidence": "indirect",
                    "via": dependent.get("via", []),
                    "behavior": behavior["id"],
                    "text": f"copy linked through downstream behavior {behavior['id']}",
                }
            else:
                confidence = "surface" if behavior["confidence"] in {"direct", "surface"} else behavior["confidence"]
                reason = {
                    "kind": "behavior",
                    "confidence": confidence,
                    "behavior": behavior["id"],
                    "text": f"{behavior['id']} changed; review whether this copy still describes it",
                }
                if behavior.get("optional_reason"):
                    reason["optional_reason"] = behavior["optional_reason"]
            if not any(
                item.get("kind") == reason["kind"] and item.get("behavior") == reason["behavior"]
                for item in entry["reasons"]
            ):
                entry["reasons"].append(reason)
            entry["confidence"] = min(
                (item["confidence"] for item in entry["reasons"]),
                key=lambda value: CONFIDENCE_RANK.get(value, 9),
            )

    # 7. Only active findings belong in review, even on the same lines.
    near: list[dict] = []
    for finding in model.findings:
        status = finding.get("status")
        if status not in ("open", "confirmed"):
            continue
        anchor = finding.get("anchor")
        if not anchor:
            continue
        path, start, end = parse_anchor(str(anchor))
        if start is None or start < 1 or (end if end is not None else start) < start:
            continue
        ranges = change.ranges.get(path)
        if not ranges:
            continue
        distance = min(gap((start, end if end is not None else start), rng) for rng in ranges)
        if distance > 40:
            continue
        entry = {
            "id": finding.get("id"),
            "severity": finding.get("severity", "low"),
            "status": status,
            "kind": finding.get("kind"),
            "text": finding.get("text", ""),
            "action": finding.get("action", ""),
            "anchor": anchor,
            "gap": distance,
            "nodes": finding.get("nodes") or [item["id"] for item in ordered if path in item["touched"]],
        }
        if finding.get("action_status") is not None:
            entry["action_status"] = finding["action_status"]
        if finding.get("action_note") is not None:
            entry["action_note"] = finding["action_note"]
        near.append(entry)
    near.sort(key=lambda item: (item["gap"], str(item["id"])))

    # 8. Modeled paths vs blind spots. A renamed file inherits its old path's
    # model; `modeled_paths` already carries that inheritance plus any moved
    # files from step 4c.
    surface_files = {str(surface.get("file")) for surface in active_surfaces.values() if surface.get("file")}
    outside = sorted(change.paths - modeled_paths - surface_files)
    extensions = model.code_extensions
    # The model's own YAML is data this tool just read, not a blind spot in the
    # code. Counting it as "unmodeled" makes every model refresh look like a
    # coverage failure, so it gets its own list.
    try:
        model_root = model.dir.resolve().relative_to(repo.resolve()).as_posix().strip("/")
    except ValueError:
        model_root = ""
    model_files = [
        path for path in outside
        if model_root and (path == model_root or path.startswith(model_root + "/"))
    ]
    unmodeled_other = [
        path for path in outside
        if path not in model_files and Path(path).suffix not in extensions
    ]

    claims_touched = sum(len(item["claims_touched"]) for item in ordered)
    surface_list = sorted(
        surfaces.values(),
        key=lambda item: (
            CONFIDENCE_RANK.get(item["confidence"], 9),
            0 if item["confidence"] == "direct" else 1,
            item["id"],
        ),
    )
    for behavior in ordered:
        behavior["review_key"] = f"behavior:{behavior['id']}"
    for surface in surface_list:
        surface["review_key"] = f"surface:{surface['id']}"

    # 9. Changed code with no modeled behavior is an optional review gap. It is
    # listed separately from modeled impact and can be dispositioned as
    # `needs-model-coverage`, but it does not block reconciliation of the
    # behaviors and surfaces that do exist (OD-05 keeps docs/tests out).
    unmodeled = [
        path for path in outside
        if path not in model_files and Path(path).suffix in extensions
    ]
    unmodeled_code = set(unmodeled)
    all_code_unmodeled = all(
        path in unmodeled_code
        for path in change.files
        if Path(path).suffix in extensions and path not in model_files
    )
    gaps = []
    for path in unmodeled:
        reason = {
            "kind": "unmodeled",
            "confidence": "direct",
            "path": path,
            "status": change_status(change, path),
            "text": "changed code is outside the mapped behaviors",
        }
        ranges = change.ranges.get(path, [])
        if ranges:
            reason["changed"] = merged_ranges(ranges)
        gaps.append({
            "id": path,
            "path": path,
            "status": change_status(change, path),
            "confidence": "gap",
            "title": path,
            "reasons": [reason],
            "review_key": f"gap:{path}",
        })
    unmodeled_lines = unmodeled_share(change, unmodeled, extensions, set(model_files))

    # 10. Review state: each required behavior and surface owes one disposition,
    # recorded in the selected task report. The task range and a content
    # fingerprint make an old answer visibly stale instead of silently current.
    # A worktree view binds the same answers, so switching scope cannot make a
    # finished review look unfinished.
    basis = review_change or change
    if basis is change:
        task_fingerprint = review_fingerprint(repo, change, model, file_keys)
        view_fingerprint = task_fingerprint
    else:
        task_fingerprint = review_fingerprint(repo, basis, model)
        view_fingerprint = review_fingerprint(repo, change, model, file_keys)
    dispositions = report_dispositions(report)
    review_items: list[dict] = []

    # Per-item fingerprints (D-49): each review item answers for the changed
    # paths and owned string-key lines that produced its reasons, so an
    # unrelated edit leaves its answer current instead of staling the whole
    # review.
    view_records = fingerprint_records(change, model, file_keys)

    # `file_keys` lists the string keys each file added or removed; an owned
    # changed key answers for the changed lines that name it, digested with
    # the same whole-identifier rule the surface-file check uses. Re-editing
    # an owned key's value therefore reopens the surface's answer while a
    # neighbouring key's edit does not.
    key_paths: dict[str, list[str]] = {}
    for path, changed_keys in file_keys.items():
        for changed_key in changed_keys:
            key_paths.setdefault(changed_key, []).append(path)
    owned_key_inputs_cache: dict[str, set[tuple[str, str, str]]] = {}

    def owned_key_inputs(key: str) -> set[tuple[str, str, str]]:
        """(key, path, line-digest) triples for one owned changed key."""
        cached = owned_key_inputs_cache.get(key)
        if cached is not None:
            return cached
        pattern = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(key) + r"(?![A-Za-z0-9_])")
        out: set[tuple[str, str, str]] = set()
        for path in key_paths.get(key, []):
            lines = [
                line
                for line in (change.added_lines.get(path) or []) + (change.removed_lines.get(path) or [])
                if pattern.search(line)
            ]
            out.add((key, path, resources.digests.get((path, key)) or line_digest(lines)))
        owned_key_inputs_cache[key] = out
        return out

    node_fp_evidence = {
        str(node.get("id")): behavior_fingerprint_evidence(node)
        for node in model.nodes
        if node.get("id")
    }
    surface_fp_evidence = {
        surface_id: surface_fingerprint_evidence(surface)
        for surface_id, surface in model.surfaces.items()
    }

    def behavior_model_inputs(node_id: str) -> dict[str, dict]:
        evidence = node_fp_evidence.get(node_id)
        return {f"behavior:{node_id}": evidence} if evidence is not None else {}

    def surface_model_inputs(surface_id: str) -> dict[str, dict]:
        evidence = surface_fp_evidence.get(surface_id)
        return {f"surface:{surface_id}": evidence} if evidence is not None else {}

    InputTuple = tuple[set[str], set[tuple[str, str, str]], dict[str, dict]]
    behavior_inputs: dict[str, InputTuple] = {}
    for behavior in ordered:
        own_model = behavior_model_inputs(behavior["id"])
        if behavior["confidence"] in {"direct", "broad"}:
            # C-210: a strings-file scope hit on a node with known string keys
            # binds to those keys' digests rather than the whole strings file,
            # so editing an unrelated key does not stale this node or its surfaces.
            touched_paths = set(behavior["touched"])
            key_lines: set[tuple[str, str, str]] = set()
            node = by_id.get(behavior["id"]) or {}
            direct_strings = {
                parse_anchor(str(reason.get("anchor") or ""))[0]
                for reason in behavior["reasons"]
                if reason.get("anchor") and not reason.get("optional_reason")
            }
            for reason in behavior["reasons"]:
                if reason.get("kind") != "scope":
                    continue
                rel = str(reason.get("path") or "")
                if not is_strings_path(rel, model.strings_patterns) or rel not in file_keys or rel in direct_strings:
                    continue
                node_keys = strings_filter_keys(resources, model, node, rel)
                if reason.get("optional_reason") or node_keys:
                    touched_paths.discard(rel)
                    changed_set = set(file_keys[rel])
                    for key in node_keys:
                        if key in changed_set:
                            key_lines |= owned_key_inputs(key)
            behavior_inputs[behavior["id"]] = (touched_paths, key_lines, own_model)
        else:
            behavior_inputs[behavior["id"]] = (set(), set(), own_model)
    for behavior in ordered:
        if behavior["confidence"] != "indirect":
            continue
        origin = next(
            (
                str(reason.get("origin"))
                for reason in behavior["reasons"]
                if reason.get("kind") == "dependent" and reason.get("origin")
            ),
            "",
        )
        origin_paths, origin_keys, origin_model = behavior_inputs.get(origin, (set(), set(), {}))
        merged_model = behavior_model_inputs(behavior["id"])
        merged_model.update(origin_model)
        behavior_inputs[behavior["id"]] = (set(origin_paths), set(origin_keys), merged_model)

    surface_inputs: dict[str, InputTuple] = {}
    for surface_id, entry in surfaces.items():
        paths: set[str] = set()
        key_lines: set[tuple[str, str, str]] = set()
        declared_keys = bool(entry.get("keys"))
        for reason in entry.get("reasons") or []:
            if reason.get("kind") == "surface-file" and reason.get("path"):
                rel = str(reason["path"])
                if is_strings_path(rel, model.strings_patterns) and declared_keys:
                    # C-210: key-scoped digest instead of whole strings.xml so
                    # editing an unrelated key does not stale this surface.
                    for matched_key in reason.get("keys") or []:
                        key_lines |= owned_key_inputs(str(matched_key))
                else:
                    paths.add(rel)
            elif reason.get("kind") == "surface-key":
                for owned_key in reason.get("keys") or []:
                    key_lines |= owned_key_inputs(str(owned_key))
        surface_inputs[surface_id] = (paths, key_lines, surface_model_inputs(surface_id))

    # A surface inherits the inputs of the behaviors that linked it, and a
    # surface-linked behavior inherits its surfaces' inputs. The two closures
    # feed each other, so settle them with a small fixpoint.
    for _round in range(len(ordered) + len(surfaces) + 2):
        dirty = False
        for surface_id, entry in surfaces.items():
            paths, key_lines, model_inputs = surface_inputs[surface_id]
            merged_paths = set(paths)
            merged_keys = set(key_lines)
            merged_model = dict(model_inputs)
            for reason in entry.get("reasons") or []:
                if reason.get("kind") not in {"behavior", "dependent-surface"}:
                    continue
                linked = behavior_inputs.get(str(reason.get("behavior") or ""))
                if linked is not None:
                    merged_paths |= linked[0]
                    merged_keys |= linked[1]
                    merged_model.update(linked[2])
            if merged_paths != paths or merged_keys != key_lines or merged_model != model_inputs:
                surface_inputs[surface_id] = (merged_paths, merged_keys, merged_model)
                dirty = True
        for behavior in ordered:
            if behavior["confidence"] != "surface":
                continue
            current_paths, current_keys, current_model = behavior_inputs[behavior["id"]]
            merged_paths = set()
            merged_keys = set()
            merged_model = dict(current_model)
            for reason in behavior["reasons"]:
                if reason.get("kind") != "surface":
                    continue
                linked = surface_inputs.get(str(reason.get("surface") or ""))
                if linked is not None:
                    merged_paths |= linked[0]
                    merged_keys |= linked[1]
                    merged_model.update(linked[2])
            if merged_paths != current_paths or merged_keys != current_keys or merged_model != current_model:
                behavior_inputs[behavior["id"]] = (merged_paths, merged_keys, merged_model)
                dirty = True
        if not dirty:
            break

    # The basis-side fingerprint is the item's slice of the diff the answer
    # binds to — the reasons a behavior has inside the task range are not the
    # reasons it has in this view, so they are computed by the task's own
    # impact pass, the same one `record_disposition` stores from.
    task_item_fingerprints: dict[str, str] = {}
    if basis is not change:
        task_impact = compute_impact(repo, model, basis, report, review_change=basis)
        task_item_fingerprints = {
            entry["key"]: entry["item_fingerprint"]
            for entry in task_impact["review"]["items"]
            if isinstance(entry.get("item_fingerprint"), str)
        }

    def item_fingerprints(key: str, inputs: ItemInputs | None) -> tuple[str | None, str | None]:
        """(view, task) fingerprint pair for one review item."""
        if inputs is None:
            # A survey area answers for the task itself, not one file.
            return view_fingerprint, task_fingerprint
        view_fp = item_fingerprint(change, inputs)
        if basis is change:
            return view_fp, view_fp
        return view_fp, task_item_fingerprints.get(key)

    def add_review_item(
        target: dict,
        kind: str,
        ident: str,
        title: str,
        required: bool,
        fingerprints: tuple[str | None, str | None],
    ) -> None:
        view_fp, task_fp = fingerprints
        bind_disposition(
            target, dispositions,
            task_fingerprint, view_fingerprint,
            basis.spec, change.spec,
            task_item_fingerprint=task_fp,
            view_item_fingerprint=view_fp,
        )
        target["item_fingerprint"] = view_fp
        review_items.append({
            "key": target["review_key"],
            "kind": kind,
            "id": ident,
            "title": title,
            "required": required,
            "confidence": target.get("confidence", ""),
            "item_fingerprint": view_fp,
            "disposition": target.get("disposition"),
            "disposition_stale": target.get("disposition_stale", False),
        })
        if target.get("optional_reason"):
            review_items[-1]["optional_reason"] = target["optional_reason"]

    # A survey owes its owner a review of the areas it claims to cover, even
    # when the task changed only `system/` and the code diff is empty. The areas
    # are review items only in the report's own task scope; a worktree view must
    # not invent owner work for a report it is not reviewing.
    survey = report.get("survey") if isinstance(report, dict) else None
    survey_payload: dict | None = None
    if isinstance(survey, dict):
        survey_payload = {"coverage": survey.get("coverage"), "areas": []}
        if report_spec(report) == change.spec:
            for area in survey.get("areas") or []:
                if not isinstance(area, dict):
                    continue
                area_id = str(area.get("id") or "").strip()
                if not area_id:
                    continue
                entry = {
                    "id": area_id,
                    "title": str(area.get("title") or area_id),
                    "status": area.get("status"),
                    "note": area.get("note"),
                    "nodes": area.get("nodes") or [],
                    "review_key": f"area:{area_id}",
                    "confidence": "survey",
                }
                add_review_item(
                    entry, "area", area_id, entry["title"], True,
                    item_fingerprints(entry["review_key"], None))
                survey_payload["areas"].append(entry)

    # Downstream items stay returned and visible but stop blocking `reconciled`
    # (D-48): an indirect behavior, and copy linked only through a dependent or
    # a file-scope surface hit, is optional. Copy tied to a changed behavior —
    # a `behavior` reason only ever comes from a non-indirect one — still owes
    # an answer.
    def surface_is_required(surface: dict) -> bool:
        # A reason that is itself optional (comment-only file, optional
        # behavior: C-198, C-204) cannot make the copy owe an answer.
        listed = surface.get("reasons") or []
        reasons = [reason for reason in listed if not reason.get("optional_reason")]
        if listed and not reasons:
            surface["optional_reason"] = "; ".join(
                dict.fromkeys(str(reason["optional_reason"]) for reason in listed)
            )
            return False
        if reasons and all(reason.get("kind") == "dependent-surface" for reason in reasons):
            return False
        if any(reason.get("kind") == "behavior" for reason in reasons):
            return True
        strongest = min(
            (reason.get("confidence") for reason in reasons),
            key=lambda value: CONFIDENCE_RANK.get(value, 9),
            default=None,
        )
        return strongest != "broad"

    for behavior in ordered:
        behavior["required"] = behavior["confidence"] != "indirect" and not behavior.get("optional_reason")
        paths, key_lines, model_inputs = behavior_inputs.get(behavior["id"], (set(), set(), {}))
        add_review_item(
            behavior,
            "behavior",
            behavior["id"],
            behavior["title"],
            behavior["required"],
            item_fingerprints(behavior["review_key"], ItemInputs(
                paths=set(paths), key_lines=set(key_lines), records=view_records, model=dict(model_inputs))),
        )
    for surface in surface_list:
        surface["required"] = surface_is_required(surface)
        paths, key_lines, model_inputs = surface_inputs.get(surface["id"], (set(), set(), {}))
        add_review_item(
            surface,
            "surface",
            surface["id"],
            surface.get("title") or surface["id"],
            surface["required"],
            item_fingerprints(surface["review_key"], ItemInputs(
                paths=set(paths), key_lines=set(key_lines), records=view_records, model=dict(model_inputs))),
        )
    for surface in missing_surfaces:
        surface["required"] = not surface.get("optional_reason")
        add_review_item(
            surface,
            "missing-surface",
            surface["file"],
            f"copy with no surface: {surface['file']}",
            surface["required"],
            item_fingerprints(surface["review_key"], ItemInputs(
                {surface["file"]}, set(missing_key_inputs.get(surface["file"]) or ()), view_records)),
        )
    for gap_item in gaps:
        add_review_item(
            gap_item,
            "gap",
            gap_item["path"],
            gap_item["path"],
            False,
            item_fingerprints(gap_item["review_key"], ItemInputs({gap_item["path"]}, set(), view_records)),
        )

    review = review_summary(review_items, report, basis.spec, task_fingerprint)
    task_spec = report_spec(report)
    review["view_range"] = change.spec
    review["view_fingerprint"] = view_fingerprint
    review["basis"] = "task" if task_spec is not None and basis.spec == task_spec else "view"

    payload = change.to_json()
    payload.update({
        "runtime": RUNTIME_VERSION,
        "schema": model.schema,
        "complete": True,
        "behaviors": ordered,
        "hits": ordered,  # compatibility with older pane code
        "dependents": [
            {"id": node_id, "via": path} for node_id, path in sorted(dependents.items())
        ],
        "surfaces": surface_list,
        "missing_surfaces": missing_surfaces,
        "gaps": gaps,
        "surface_keys_changed": file_keys,
        "unmodeled": unmodeled,
        "unmodeled_share": unmodeled_lines,
        "unmodeled_other": unmodeled_other,
        "all_code_unmodeled": all_code_unmodeled,
        "model_files": model_files,
        "findings_near": near,
        "claims_touched": claims_touched,
        "findings_matched": len(near),
        "survey": survey_payload,
        "review": review,
        "counts": {
            "changed": len(change.files),
            "behaviors": len(ordered),
            "direct_behaviors": len([item for item in ordered if item["confidence"] == "direct"]),
            "dependents": len(dependents),
            "surfaces": len(surface_list),
            "missing_surfaces": len(missing_surfaces),
            "gaps": len(gaps),
            "claims": claims_touched,
            "unmodeled": len(unmodeled),
            "unmodeled_lines": unmodeled_lines["lines"],
            "unmodeled_other": len(unmodeled_other),
            "model_files": len(model_files),
            "review_required": review["required_total"],
            "review_answered": review["required_answered"],
        },
    })
    return payload


# Additional data for the worktree viewer only. Ordinary impact and disposition
# commands never scan unchanged screens or send their wording to the agent.
ANDROID_BASE = re.compile(r"^(?P<module>.*?)(?:^|/)src/main/res/values/strings\.xml$")
ANDROID_SOURCE = re.compile(r"^(?P<module>.*?)(?:^|/)src/[^/]+/")
RESOURCE_REFERENCE = re.compile(
    r'//[^\n]*|/\*.*?\*/|""".*?"""|"(?:\\.|[^"\\])*"|'
    r'(?<![\w.])R\.(?P<kind>string|plurals)\.(?P<name>\w+)', re.DOTALL,
)


def screen_references(repo: Path, path: str) -> dict[tuple[str, str], list[str]]:
    """Literal reference candidates only. Do not evaluate a runtime argument."""
    target = anchor_target(repo, path)
    if target is None or not target.is_file() or target.suffix not in (".kt", ".java", ".xml"):
        return {}
    text = target.read_text(encoding="utf-8", errors="replace")
    pattern = RESOURCE_REFERENCE if target.suffix != ".xml" else re.compile(
        r'<!--.*?-->|@(?P<kind>string|plurals)/(?P<name>\w+)', re.DOTALL,
    )
    references = defaultdict(list)
    previous, line = 0, 1
    for match in pattern.finditer(text):
        if match["name"]:
            line += text.count("\n", previous, match.start())
            previous = match.start()
            references[match["kind"], match["name"]].append(f"{path}:{line}")
    return references


def worktree_evidence(repo: Path, model: Model, change: Change, payload: dict) -> dict:
    """Keep references separate from impact reasons and review fingerprints."""
    if change.committed:
        fail("--evidence requires a worktree comparison")
    path = model.config.get("strings_file") or ""
    base = ANDROID_BASE.match(path)
    module = base["module"] if base else None

    def outside(file: str) -> bool:
        source = ANDROID_SOURCE.match(file)
        return module is not None and source is not None and source["module"] != module

    files = {}
    for file, record in change.files.items():
        hunks = change.hunks.get(file, [])
        ranges = [h.new for h in hunks if h.new]
        if record.status == "untracked":
            ranges = change.ranges.get(file, [])
        files[file] = {
            "ranges": merged_ranges(ranges),
            "removed": merged_ranges([h.old for h in hunks if h.old and not h.new]),
            "outside": outside(file),
        }

    # Nearby declarations are context, never a direct match or a new obligation.
    by_id = model.by_id()
    for behavior in payload["behaviors"]:
        scoped = {r["path"] for r in behavior["reasons"] if r["kind"] == "scope"}
        if not scoped:
            continue
        nearest = {}
        for item in node_evidence(by_id[behavior["id"]]):
            file, start, end = parse_anchor(item["anchor"])
            if file not in scoped or not start or file not in files:
                continue
            distance = min((gap((start, end or start), span) for span in files[file]["ranges"]), default=41)
            if 0 < distance <= 40 and distance < nearest.get((file, item["kind"]), (41,))[0]:
                nearest[file, item["kind"]] = distance, item
        for (file, kind), (distance, item) in nearest.items():
            files[file].setdefault("context", []).append({
                "behavior": behavior["id"], "kind": kind, "distance": distance,
                "text": item["text"], "anchor": item["anchor"],
            })

    direct = {b["id"] for b in payload["behaviors"] if b["confidence"] == "direct"}
    # A short preview for each direct rule. The complete changed ranges
    # remain available separately, including hunks outside any citation.
    previews = {}
    for behavior in payload["behaviors"]:
        if behavior["id"] not in direct:
            continue
        for reason in behavior["reasons"]:
            if not reason.get("anchor") or reason.get("optional_reason"):
                continue
            file, start, end = parse_anchor(reason["anchor"])
            edit = next((h for h in change.hunks.get(file, [])
                         if h.new and start and overlaps(h.new, (start, end or start))), None)
            if edit:
                def preview(lines: list[str]) -> str:
                    sample = "\n".join(lines[:4])
                    return sample[:320] + ("…" if len(sample) > 320 or len(lines) > 4 else "")
                previews[behavior["id"]] = {
                    "anchor": reason["anchor"], "edit": f"{file}:{edit.new[0]}-{edit.new[1]}",
                    "before": preview(edit.removed), "after": preview(edit.added),
                }
                break
    wording = {}
    screens = {}
    declarations = None
    for surface in payload["surfaces"]:
        if not direct.intersection(surface["behaviors"]) or not surface["keys"]:
            continue
        file = surface["file"] or ""
        if outside(file):
            wording[surface["id"]] = [{"warning": f"{file} is outside the configured module"}]
            continue
        if declarations is None:
            declarations = read_resources(repo, path) if path else {}
        if file not in screens:
            screens[file] = screen_references(repo, file)
        rows = []
        for key in surface["keys"]:
            matches = declarations.get(key, [])
            if len(matches) != 1:
                rows.append({"key": key, "warning": "Ambiguous resource" if matches else "Missing base resource"})
                continue
            resource = matches[0]
            element = resource.element
            if element.tag == "plurals":
                value = "\n".join(f"{item.get('quantity', '?')}: {''.join(item.itertext())}" for item in element.findall("item"))
            else:
                value = "".join(element.itertext())
            uses = screens[file].get((element.tag, key), [])
            row = {"key": key, "value": value, "anchor": f"{path}:{resource.start}-{resource.end}", "uses": uses}
            if len(uses) != 1:
                row["warning"] = "Multiple references" if uses else "No literal reference in the mapped screen"
            rows.append(row)
        wording[surface["id"]] = rows
    return {"files": files, "wording": wording, "module": module, "previews": previews}


def write_report_yaml(path: Path, payload: dict) -> None:
    """Atomically replace one report's YAML, preserving its mode."""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment problem
        fail("PyYAML is required to write a report (python3 -m pip install pyyaml)")
        raise exc
    try:
        text = yaml.safe_dump(
            payload,
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        )
        # The dump is LF-only; a CRLF report file stays CRLF.
        try:
            raw = path.read_bytes()
        except OSError:
            raw = b""
        if b"\r\n" in raw:
            text = text.replace("\n", "\r\n")
        mode = path.stat().st_mode & 0o777
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                if not text.endswith("\n"):
                    handle.write("\n")
            os.chmod(temporary, mode)
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except OSError as exc:
        fail(f"cannot write report {path}: {exc}")
    except yaml.YAMLError as exc:
        fail(f"cannot serialize report {path}: {exc}")


def node_source(model: Model, node: dict) -> Path:
    """The node's YAML file, constrained to the model directory."""
    relative = node.get("_file")
    if not isinstance(relative, str) or not relative.strip():
        fail(f"node {node.get('id')!r} has no source file")
    path = (model.dir / relative).resolve()
    if model.dir.resolve() not in path.parents:
        fail(f"node {node.get('id')!r} is outside the model directory")
    if not path.is_file():
        fail(f"node file not found: {path}")
    return path


def write_node_stamp(
    model: Model,
    node: dict,
    *,
    generated_at: str | None,
    pending: bool,
    digest: str | None,
) -> None:
    """Edit one node's `generated_at` / `stamp` lines without rewriting the card.

    A node is hand-authored YAML with comments and block styles a PyYAML dump
    would destroy. Only the three stamp lines are touched.
    """
    path = node_source(model, node)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        fail(f"cannot read {path}: {exc}")
    # Bytes, not text mode: a CRLF node file keeps its CRLF lines.
    eol = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8", "replace").splitlines()
    out: list[str] = []
    generated_index: int | None = None
    for line in lines:
        if re.match(r"^generated_at\s*:", line):
            generated_index = len(out)
            out.append(f"generated_at: {generated_at}" if generated_at is not None else line)
        elif re.match(r"^stamp(_digest)?\s*:", line):
            continue
        else:
            out.append(line)
    if generated_index is None:
        if generated_at is None:
            fail(f"{path}: no top-level generated_at line to stamp")
        insert_after = next(
            (idx for idx, line in enumerate(out) if re.match(r"^title\s*:", line)),
            next((idx for idx, line in enumerate(out) if re.match(r"^id\s*:", line)), -1),
        )
        generated_index = insert_after + 1
        out.insert(generated_index, f"generated_at: {generated_at}")
    if pending:
        if not digest:
            fail(f"{path}: a pending stamp needs a digest")
        insert_at = generated_index + 1
        out[insert_at:insert_at] = ["stamp: pending", f"stamp_digest: {digest}"]
    text = eol.join(out) + eol
    mode = path.stat().st_mode & 0o777
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except OSError as exc:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        fail(f"cannot write node {path}: {exc}")
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_text_atomic(path: Path, text: str, mode: int | None = None) -> None:
    """Atomically replace `path` with `text`; same discipline as write_report_yaml."""
    if mode is None:
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            mode = 0o644
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                if not text.endswith("\n"):
                    handle.write("\n")
            os.chmod(temporary, mode)
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except OSError as exc:
        fail(f"cannot write {path}: {exc}")


def report_check_hint(report: dict | None, path: Path | None = None) -> str:
    """The `report check` pointer appended to malformed-report failures."""
    if path is not None:
        return f"; run `ariadne report check {path}`"
    target = (report or {}).get("id")
    return f"; run `ariadne report check {target}`" if target else "; run `ariadne report check`"


def _pathish(target: str) -> bool:
    """Whether a positional report target names a file rather than an id."""
    return target.endswith((".yaml", ".yml")) or "/" in target or "\\" in target


def resolve_report_path(repo: Path, model_dir: Path, target: str) -> Path:
    """A path argument names a file under `system/reports/`, never anywhere else."""
    candidate = Path(target)
    options = (
        [candidate]
        if candidate.is_absolute()
        else [repo / candidate, model_dir / "reports" / candidate.name]
    )
    resolved = next((option.resolve() for option in options if option.is_file()), None)
    if resolved is None:
        fail(f"report file not found: {candidate}")
    reports_dir = (model_dir / "reports").resolve()
    if resolved.parent != reports_dir and reports_dir not in resolved.parents:
        fail(f"{target} is outside the reports directory")
    return resolved


def find_report_file(model_dir: Path, report_id: str) -> Path | None:
    """The `reports/*.yaml` file whose `id:` line names `report_id`, or None."""
    reports_dir = model_dir / "reports"
    if not reports_dir.is_dir():
        return None
    wanted = report_id.strip()
    for path in sorted(reports_dir.glob("*.yaml")):
        for line in read_lines(path):
            match = re.match(r"""^id\s*:\s*["']?([^\s"']+)""", line)
            if match:
                if match.group(1) == wanted:
                    return path
                break
    return None


def yaml_hint(problem: str, mark, context_mark, lines: list[str]) -> tuple[str, int | None]:
    """Classify a PyYAML error into the hand-edit breakage classes of C-063/71/76/81.

    Returns (hint, 0-based line index to print). The four classes: an unquoted
    `: ` inside a plain scalar, a ` #` that truncates a scalar (the error then
    lands on the continuation line), a leading `*`/`&`/`!`/`%`/`@`/`` ` `` read
    as an alias/anchor/tag, and an under-indented continuation.
    """

    def at(m) -> int | None:
        return m.line if m is not None and 0 <= m.line < len(lines) else None

    mark_line = at(mark)
    context_line = at(context_mark)
    shown = mark_line if mark_line is not None else context_line
    low = problem.lower()

    if "mapping values are not allowed" in low:
        return (
            "an unquoted `: ` inside a plain scalar splits the value into a key and a value; "
            "quote the item, or use a block scalar `- >-` and indent",
            shown,
        )
    if (
        "expected alphabetic or numeric character" in low
        or "cannot start any token" in low
        or "could not determine a constructor for the tag" in low
        or "found undefined alias" in low
    ):
        return (
            "a value starting with `*`, `&`, `!`, `%`, `@`, or `` ` `` reads as an alias, "
            "anchor, or tag; quote the item",
            shown,
        )
    if "expected <block end>" in low or "could not find expected ':'" in low:
        indices = [index for index in (context_line, mark_line) if index is not None]
        window = range(min(indices), max(indices) + 1) if indices else range(0)
        hash_line = next(
            (index for index in window if re.search(r"\S +#", lines[index])),
            None,
        )
        if hash_line is not None:
            return (
                "a ` #` inside a scalar starts a comment and truncates the value; "
                "quote the item, or use a block scalar `- >-` and indent",
                hash_line,
            )
        # "could not find expected ':'" marks the line after the offender; its
        # context mark is the under-indented line itself.
        shown_line = context_line if context_line is not None else mark_line
        return (
            "this continuation sits at or above the item's indentation; "
            "use a block scalar `- >-` and indent the wrapped text",
            shown_line,
        )
    return (
        "quote scalars containing `: ` or ` #`, keep continuation lines indented "
        "under their item, and prefer a block scalar `- >-` for wrapped prose",
        shown,
    )


def diagnose_report_yaml(path: Path) -> bool:
    """True when the report file does not parse; the diagnosis is printed first.

    Runs before `load_model`, because a broken report file aborts the model
    load and `report check <path>` is precisely the way to see why.
    """
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment problem
        fail("PyYAML is required to read the model (python3 -m pip install pyyaml)")
        raise exc
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"cannot read {path}: {exc}")
    try:
        loader = strict_loader(yaml)(text)
        loader.source = str(path)
        try:
            loader.get_single_data()
        finally:
            loader.dispose()
    except yaml.YAMLError as exc:
        problem = str(getattr(exc, "problem", "") or exc)
        hint, line_index = yaml_hint(
            problem, getattr(exc, "problem_mark", None), getattr(exc, "context_mark", None), text.splitlines()
        )
        label = f"{path}:{line_index + 1}" if line_index is not None else str(path)
        print(f"{label}: {problem}")
        lines = text.splitlines()
        if line_index is not None and line_index < len(lines):
            print(f"  {lines[line_index].rstrip()}")
        print(f"  hint: {hint}")
        return True
    except AriError as exc:
        # strict_loader's duplicate-key failure already names file, line, key.
        print(f"{exc}")
        return True
    return False


def orphaned_dispositions(
    repo: Path, model: Model, report: dict, impact: dict | None = None,
) -> list[str]:
    """Task-basis dispositions whose item left the report's diff (C-218)."""
    dispositions = report_dispositions(report)
    if not dispositions:
        return []
    spec = report_spec(report)
    if spec is None:
        return []
    if impact is None:
        try:
            change = collect_changes(repo, spec)
            impact = compute_impact(repo, model, change, report, review_change=change)
        except AriError:
            return []
    active_keys = {entry["key"] for entry in impact["review"]["items"]}
    return sorted(
        item for item, entry in dispositions.items()
        if entry.get("basis") != "view" and item not in active_keys
    )


def report_check(repo: Path, model: Model, selection: dict, args: argparse.Namespace) -> int:
    """Run the report validator on one report: an id, a file path, or the selection.

    C-180 adds placement hints for sections written at the wrong level; the
    structural rules themselves stay identical to `verify`.
    """
    target = getattr(args, "target", None)
    if target and _pathish(str(target)):
        path = resolve_report_path(repo, model.dir, str(target))
        raw = load_yaml(path)
        if not isinstance(raw, dict):
            fail(f"{path} is not a report mapping")
        report = dict(raw)
        report["_file"] = path.relative_to(model.dir.resolve()).as_posix()
    elif target:
        report = next(
            (entry for entry in model.reports if entry.get("id") == str(target).strip()),
            None,
        )
        if report is None:
            fail(f"no report with id {target!r}")
    else:
        report = selection.get("report")
        if not isinstance(report, dict):
            fail("no report is selected; pass a report id or a file path under system/reports")
    label = str(report.get("id") or report.get("_file") or target)
    subject = report if report.get("id") else {**report, "id": label}
    errors = validate_report(repo, model, subject)
    # C-180: verify keeps a misplaced section a lint `corpus-keys` warning (old
    # reports keep their history, D-68); the author's own check names the fix.
    errors += misplaced_report_keys(subject)
    if not report.get("id"):
        errors.insert(0, f"{label}: report has no id")
    warnings: list[str] = []
    if not errors and subject.get("status") in {"in-progress", "partial"}:
        orphaned = orphaned_dispositions(repo, model, subject)
        if orphaned:
            warnings.append(
                f"{label}: {len(orphaned)} orphaned disposition(s) no longer in diff "
                f"({_listed(orphaned)}); run `ariadne disposition --report {label} --prune`"
            )
    if getattr(args, "json", False):
        payload = {
            "id": report.get("id"), "file": report.get("_file"),
            "valid": not errors, "errors": errors,
        }
        if warnings:
            payload["warnings"] = warnings
        print(json.dumps(payload, indent=2))
    elif errors:
        for error in errors:
            print(f"  error: {error}")
        for warning in warnings:
            print(f"  warn: {warning}")
    else:
        for warning in warnings:
            print(f"  warn: {warning}")
        print(f"{label}: valid")
    return 1 if errors else 0


def next_numbered_id(prefix: str, ids) -> str:
    """The next `prefix-NNN` after the highest existing id, keeping its padding."""
    highest = 0
    width = 0
    pattern = re.compile(NUMBERED_ID_RE.format(prefix=re.escape(prefix)))
    for value in ids:
        match = pattern.match(str(value or "").strip())
        if match:
            highest = max(highest, int(match.group(1)))
            width = max(width, len(match.group(1)))
    return f"{prefix}-{highest + 1:0{max(width, 3)}d}"


def existing_report_ids(model: Model) -> list[str]:
    """Loaded report ids, plus `id:` lines from files that failed to parse."""
    ids = [str(report.get("id")) for report in model.reports if report.get("id")]
    reports_dir = model.dir / "reports"
    if reports_dir.is_dir():
        for path in sorted(reports_dir.glob("*.yaml")):
            for line in read_lines(path):
                match = re.match(r"""^id\s*:\s*["']?(R-\d+)\b""", line)
                if match:
                    ids.append(match.group(1))
                    break
    return ids


def report_skeleton(report_id: str, kind: str, title: str, base: str, survey: str | None) -> str:
    """A schema-valid report: block scalars for prose, every summary subkey present (C-180)."""
    lines = [
        f"id: {report_id}",
        f"kind: {kind}",
        f"title: {json.dumps(title, ensure_ascii=False)}",
        "status: in-progress",
        f"base: {base}",
        f"# head: written by `ariadne stamp --report {report_id}` once the task commits;",
        "# until then the pane reads base..worktree.",
        "# For a fix: the bug, naming the finding. For a feature: what was missing.",
        "before: >-",
        "  <one sentence>",
        "# summary: holds all four sections below; keep each indented under it.",
        "# A what_changed, verification, residuals, or manual_qa key at top level",
        "# is dead prose nothing reads (`ariadne report check` names it).",
        "summary:",
        "  what_changed: []",
        "  # - title: The subsystem or seam that changed",
        "  #   items:",
        "  #     - \"What changed, in behavior terms.\"",
        "  verification: []",
        "  # - \"python3 scripts/ariadne.py verify; `ariadne report check` passes on this file.\"",
        "  residuals: []",
        "  # - \"What stays unverified or unmapped, and why.\"",
        "  manual_qa:",
        "    status: not-needed        # pending | done | not-needed",
        "    # notes: why no manual check is needed, or what ran; indent the text",
        "    # under the `>-` so a `: ` inside it cannot split the value.",
        "    notes: >-",
        "    steps: []",
        "    # - A step a human runs on a device.",
        "behaviors:",
        "  touched: []",
        "  #   - domain.behavior-this-task-changed",
        "  relevant: []",
        "  #   - domain.behavior-related-but-untouched",
        "findings: []",
        "  # - F-001   # a finding this report fixes names it in fixed_by; an opened one stays open",
        "review:",
        "  dispositions: []",
        "  # - item: behavior:domain.behavior   # written by `ariadne disposition`, not by hand",
        "  #   status: updated                  # updated | unaffected | needs-owner-decision | needs-model-coverage | out-of-scope",
        "  #   note: The reason this answer holds.",
    ]
    if survey:
        lines += [
            "survey:",
            f"  coverage: {survey}              # domain | boundary",
            "  areas: []",
            "  # - id: dispatch",
            "  #   title: Dispatch and queueing",
            "  #   status: covered             # covered | residual | owner-decision",
            "  #   note: Where it is mapped, or why it stays unpainted.",
        ]
    return "\n".join(lines) + "\n"


def shared_worktree_warning(repo: Path, model: Model) -> str | None:
    """C-178: warn when a second open report inherits a shared dirty worktree."""
    open_ids = [
        str(report.get("id"))
        for report in model.reports
        if report.get("status") in {"in-progress", "partial"}
        and not str(report.get("head") or "").strip()
        and report.get("id")
    ]
    if not open_ids or not outside_model_changes(repo, model, changed_paths_since(repo, "HEAD")):
        return None
    subject = f"{open_ids[0]} is" if len(open_ids) == 1 else f"{', '.join(open_ids)} are"
    return (
        f"{subject} still open and unlocked over uncommitted outside-model changes; "
        "a shared worktree serializes both reports at lock time — separate "
        "`git worktree` checkouts avoid it"
    )


def report_new(repo: Path, model: Model, args: argparse.Namespace) -> int:
    """Write a valid skeleton with the next R-NNN; the agent fills the prose."""
    slug = str(args.slug or "").strip()
    if not slug or not KEBAB_SLUG_RE.match(slug):
        fail(f"report slug {slug!r} is not kebab-case (lowercase words joined by single '-')")
    title = str(args.title or "").strip() or " ".join(
        part.capitalize() for part in slug.split("-")
    )
    today = datetime.now(timezone.utc).date().isoformat()
    reports_dir = model.dir / "reports"
    path = reports_dir / f"{today}-{slug}.yaml"
    if path.exists():
        fail(f"report file already exists: {path}")
    base = head_commit(repo)
    report_id = next_numbered_id("R", existing_report_ids(model))
    try:
        reports_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        fail(f"cannot create {reports_dir}: {exc}")
    write_text_atomic(path, report_skeleton(report_id, args.kind, title, base, args.survey), mode=0o644)
    try:
        shown = path.resolve().relative_to(repo).as_posix()
    except ValueError:
        shown = str(path)
    warning = shared_worktree_warning(repo, model)
    if getattr(args, "json", False):
        payload = {"id": report_id, "path": shown}
        if warning:
            payload["shared_worktree_warning"] = warning
        print(json.dumps(payload, indent=2))
    else:
        print(f"wrote {shown} ({report_id})")
        if warning:
            print(f"warning: {warning}")
    return 0


def _append_note_line(lines: list[str], status_index: int, note: str) -> None:
    """Append a closing note under `notes:` without rewriting the card."""
    note_lines = [f"  {line}" for line in note.splitlines()] or [f"  {note}"]
    notes_index = next(
        (index for index, line in enumerate(lines) if re.match(r"^notes\s*:", line)),
        None,
    )
    if notes_index is None:
        lines[status_index + 1:status_index + 1] = ["notes: >-", *note_lines]
        return
    value = lines[notes_index].split(":", 1)[1].strip()
    if value.startswith((">", "|")):
        # Block scalar: append after its last content line, at the scalar's
        # own indent (read from its first content line, default two spaces).
        end = notes_index
        indent = None
        for probe in range(notes_index + 1, len(lines)):
            if lines[probe].startswith((" ", "\t")) or not lines[probe].strip():
                if lines[probe].strip():
                    end = probe
                    if indent is None:
                        indent = lines[probe][: len(lines[probe]) - len(lines[probe].lstrip())]
                continue
            break
        body = [f"{indent or '  '}{line.lstrip()}" for line in note_lines]
        lines[end + 1:end + 1] = body
        return
    if not value:
        # Bare `notes:`: a list gets a new item; scalar continuations become `>-`.
        # PyYAML dumps list items at column 0, so `^- ` lines are content too.
        end = notes_index
        item_indent = None
        content_indent = None
        for probe in range(notes_index + 1, len(lines)):
            line = lines[probe]
            if not line.strip():
                continue
            if line.startswith((" ", "\t")) or line.lstrip().startswith("-"):
                end = probe
                if line.lstrip().startswith("-"):
                    if item_indent is None:
                        item_indent = re.match(r"^(\s*)-\s", line)
                elif content_indent is None:
                    content_indent = line[: len(line) - len(line.lstrip())]
                continue
            break
        if item_indent is not None:
            lines[end + 1:end + 1] = [
                f"{item_indent.group(1)}- {json.dumps(note, ensure_ascii=False)}"
            ]
        else:
            # Scalar continuations fold into `>-`; a mapping cannot be
            # appended to without changing its type, so it is refused.
            try:
                import yaml

                parsed = yaml.safe_load("\n".join(lines[notes_index:end + 1]))
            except Exception:
                parsed = None
            existing = parsed.get("notes") if isinstance(parsed, dict) else None
            if existing is not None and not isinstance(existing, str):
                fail("notes: is not a string or a list; append the note by hand")
            lines[notes_index] = "notes: >-"
            body = [f"{content_indent or '  '}{line.lstrip()}" for line in note_lines]
            lines[end + 1:end + 1] = body
        return
    # `notes: <scalar>`: fold the existing value into a block scalar and append.
    if next(
        (
            line for line in lines[notes_index + 1:]
            if line.strip() and not line.lstrip().startswith("#")
        ),
        "",
    ).startswith((" ", "\t")):
        fail("notes: spans continuation lines; append the note by hand")
    try:
        import yaml

        parsed = yaml.safe_load(lines[notes_index])
    except Exception:
        parsed = None
    existing = parsed.get("notes") if isinstance(parsed, dict) else None
    if not isinstance(existing, str):
        fail("notes: is not a string; append the note by hand")
    lines[notes_index:notes_index + 1] = ["notes: >-", f"  {existing}", *note_lines]


def validate_report_before_write(
    repo: Path, model: Model, report: dict, path: Path, *, reachable: set[str] | None = None,
) -> None:
    """C-216: refuse locking or closing `done` on a schema-invalid report."""
    errors = validate_report(repo, model, report, reachable=reachable)
    if errors:
        label = report.get("id") or path.name
        fail(
            f"report {label!r} has validation error(s): "
            + "; ".join(errors[:3])
            + report_check_hint(report, path)
        )


def report_close(repo: Path, model: Model, args: argparse.Namespace) -> int:
    """Surgically rewrite a report's `status:` line to done or abandoned."""
    target = str(args.target or "").strip()
    report = next((entry for entry in model.reports if entry.get("id") == target), None)
    if report is None:
        fail(f"no report with id {target!r}")
    status = str(args.status)
    current = report.get("status")
    if current in {"done", "abandoned"} and current == status:
        print(f"{report.get('id')} is already {current}")
        return 0
    if status == "done":
        validate_report_before_write(repo, model, {**report, "status": status}, report_source(model, report))
    write_report_status(model, report, status, str(args.note or "").strip())
    print(f"closed {report.get('id')}: status {status}")
    return 0


REPORT_SET_SCALARS = {
    "title": None,
    "summary.manual_qa.status": {"pending", "done", "not-needed"},
    "summary.manual_qa.notes": None,
}
REPORT_SET_LISTS = {"summary.verification", "summary.residuals", "summary.manual_qa.steps"}


def report_set(repo: Path, model: Model, args: argparse.Namespace) -> int:
    """Write one report field through the validated path (C-175/C-196).

    Summary fields are the only model surface with no CLI write path, so they
    are exactly where the reserialize race fired: hand-edit, then a
    `disposition` rewrite, then a stale hand-edit. Scalar keys assign; list
    keys append, since these fields accrete over a report's life.
    """
    target = str(args.target or "").strip()
    report = next((entry for entry in model.reports if entry.get("id") == target), None)
    if report is None:
        fail(f"no report with id {target!r}")
    key = str(args.key or "").strip()
    value = str(args.value)
    group = str(args.group or "").strip()

    if key == "status":
        # The status line already has a surgical writer; reserializing for it
        # would be the cost this command exists to avoid.
        if value not in {"in-progress", "partial", "done", "abandoned"}:
            fail("status must be in-progress, partial, done, or abandoned")
        write_report_status(model, report, value)
        print(f"set {report.get('id')} status: {value}")
        return 0

    if key in REPORT_SET_SCALARS:
        allowed = REPORT_SET_SCALARS[key]
        if allowed is not None and value not in allowed:
            fail(f"{key} must be one of {', '.join(sorted(allowed))}")
    elif key in REPORT_SET_LISTS or key == "summary.what_changed":
        pass
    else:
        fail(
            f"unknown report key {key!r}; settable: title, status, summary.manual_qa.status, "
            "summary.manual_qa.notes, summary.verification, summary.residuals, "
            "summary.manual_qa.steps, summary.what_changed"
        )

    path = report_source(model, report)
    raw = load_yaml(path)
    if not isinstance(raw, dict):
        fail(f"{path} must be a mapping")
    before_errors = validate_report(repo, model, raw)

    summary = raw.setdefault("summary", {})
    if not isinstance(summary, dict):
        fail(f"{path}: summary must be a mapping; fix it by hand")

    def manual_qa() -> dict:
        manual = summary.setdefault("manual_qa", {})
        if not isinstance(manual, dict):
            fail(f"{path}: summary.manual_qa must be a mapping; fix it by hand")
        # The validator requires a status once the block exists; a fresh block
        # starts at the scaffold default rather than inventing a result.
        manual.setdefault("status", "pending")
        return manual

    changed: str
    if key == "title":
        raw["title"] = value
        changed = "title"
    elif key == "summary.manual_qa.status":
        manual_qa()["status"] = value
        changed = key
    elif key == "summary.manual_qa.notes":
        manual_qa()["notes"] = value
        changed = key
    elif key in REPORT_SET_LISTS:
        if key == "summary.manual_qa.steps":
            items = manual_qa().setdefault("steps", [])
        else:
            items = summary.setdefault(key.split(".")[-1], [])
        if not isinstance(items, list):
            fail(f"{path}: {key} must be a list; fix it by hand")
        items.append(value)
        changed = f"{key} += 1"
    else:
        if not group:
            fail("summary.what_changed appends to a group; pass --group <title>")
        groups = summary.setdefault("what_changed", [])
        if not isinstance(groups, list):
            fail(f"{path}: summary.what_changed must be a list; fix it by hand")
        target_group = next(
            (entry for entry in groups if isinstance(entry, dict) and entry.get("title") == group),
            None,
        )
        if target_group is None:
            target_group = {"title": group, "items": []}
            groups.append(target_group)
        items = target_group.setdefault("items", [])
        if not isinstance(items, list):
            fail(f"{path}: group {group!r} items must be a list; fix it by hand")
        items.append(value)
        changed = f"summary.what_changed[{group!r}] += 1"

    after_errors = validate_report(repo, model, raw)
    if len(after_errors) > len(before_errors):
        new_errors = after_errors[len(before_errors):]
        fail("the write would invalidate the report: " + "; ".join(new_errors[:3]))
    write_report_yaml(path, raw)
    if getattr(args, "json", False):
        print(json.dumps({
            "report": report.get("id"), "key": key, "changed": changed,
            "rewrote": display_path(path, repo), "runtime": RUNTIME_VERSION,
        }, indent=2))
    else:
        print(f"set {report.get('id')}: {changed}")
        print(report_rewrite_notice(repo, path))
    return 0


def write_report_status(model: Model, report: dict, status: str, note: str = "") -> None:
    """Rewrite only a report's `status:` line; shared by `report close` and the lock (C-205)."""
    path = report_source(model, report)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        fail(f"cannot read {path}: {exc}")
    # Bytes, not text mode: CRLF must survive the join below.
    eol = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8", "replace").splitlines()
    status_index = next(
        (index for index, line in enumerate(lines) if re.match(r"^status\s*:", line)),
        None,
    )
    if status_index is None:
        fail(f"{path}: no top-level status line{report_check_hint(report, path)}")
    lines[status_index] = re.sub(
        r"^(status\s*:\s*)\S+", rf"\g<1>{status}", lines[status_index]
    )
    if note:
        _append_note_line(lines, status_index, note)
    text = eol.join(lines) + eol
    # A close must never write a file it cannot parse back.
    try:
        import yaml

        yaml.safe_load(text)
    except Exception:
        fail(f"{path}: the edit would produce invalid YAML; close it by hand")
    write_text_atomic(path, text)
    report["status"] = status


def finding_new(repo: Path, model: Model, args: argparse.Namespace) -> int:
    """Append a block-scalar finding under `findings:` with the next F-NNN."""
    path = model.dir / "findings.yaml"
    if path.is_file():
        payload = load_yaml(path)
        if not isinstance(payload, dict) or (
            payload.get("findings") is not None and not isinstance(payload.get("findings"), list)
        ):
            fail(f"{path} must be a mapping with a top-level findings: list")
    try:
        raw = path.read_bytes() if path.is_file() else b"findings:\n"
    except OSError as exc:
        fail(f"cannot read {path}: {exc}")
    eol = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8", "replace").splitlines()
    top_index = next(
        (index for index, line in enumerate(lines) if re.match(r"^findings\s*:", line)),
        None,
    )
    if top_index is None:
        fail(f"{path}: no top-level findings: list")
    if re.match(r"^findings\s*:\s*\[\s*\]", lines[top_index]):
        lines[top_index] = "findings:"
    # The entry lands at the end of the list: after the last content line,
    # before any trailing comments or the next top-level key. PyYAML dumps
    # list items at column 0, so `^- ` lines are content too. Track the
    # shallowest bullet indent so a deeper nested list (e.g. `nodes:` at 4
    # spaces under a 2-space finding) never overwrites top-level indent (C-215).
    item_indent: str | None = None
    end = top_index
    for probe in range(top_index + 1, len(lines)):
        line = lines[probe]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")) and not line.startswith("-"):
            break
        end = probe
        match = re.match(r"^(\s*)-\s", line)
        if match:
            indent = match.group(1)
            if item_indent is None or len(indent) < len(item_indent):
                item_indent = indent
    if item_indent is None:
        item_indent = "  "
    insert_at = end + 1
    text_lines: list[str] = []
    for paragraph in str(args.text).splitlines():
        wrapped = textwrap.fill(paragraph, width=max(40, 78 - len(item_indent) - 4))
        text_lines.extend(wrapped.splitlines() or [""])
    finding_id = next_numbered_id("F", [finding.get("id") for finding in model.findings])
    finding = {
        "id": finding_id, "kind": args.kind, "severity": args.severity,
        "status": "open",
    }
    if getattr(args, "scope", None):
        finding["scope"] = args.scope
    finding["text"] = str(args.text)
    if getattr(args, "anchor", None):
        finding["anchor"] = str(args.anchor)
    if getattr(args, "action", None):
        finding["action"] = str(args.action)

    # The readable emit: a `>-` block scalar so prose reads like prose.
    entry = [
        f"{item_indent}- id: {finding_id}",
        f"{item_indent}  kind: {args.kind}",
        f"{item_indent}  severity: {args.severity}",
        f"{item_indent}  status: open",
    ]
    if getattr(args, "scope", None):
        entry.append(f"{item_indent}  scope: {args.scope}")
    entry.append(f"{item_indent}  text: >-")
    entry.extend(f"{item_indent}    {line}" for line in text_lines)
    if getattr(args, "anchor", None):
        entry.append(f"{item_indent}  anchor: {json.dumps(str(args.anchor), ensure_ascii=False)}")
    if getattr(args, "action", None):
        entry.append(f"{item_indent}  action: >-")
        for paragraph in str(args.action).splitlines():
            wrapped = textwrap.fill(paragraph, width=max(40, 78 - len(item_indent) - 4))
            entry.extend(f"{item_indent}    {line}" for line in wrapped.splitlines())

    import yaml  # lazy, like load_yaml — PyYAML stays an optional import

    last_error: list[Exception] = []

    def attempt(entry_lines: list[str]) -> str | None:
        merged = lines[:insert_at] + entry_lines + lines[insert_at:]
        candidate = eol.join(merged) + eol
        try:
            yaml.safe_load(candidate)
        except Exception as exc:
            last_error[:] = [exc]
            return None
        return candidate

    text = attempt(entry)
    if text is None:
        # C-84/C-130: refusing into a hand-edit pushes the agent to the one
        # path with no schema checks. Let the library emit the same entry —
        # safe_dump quotes and escapes whatever the hand-emit broke — and
        # only refuse when even that cannot land.
        dumped = yaml.safe_dump(
            [finding], sort_keys=False, allow_unicode=True, width=78
        ).splitlines()
        entry = [f"{item_indent}{line}" if line.strip() else line for line in dumped]
        text = attempt(entry)
    if text is None:
        detail = f" ({last_error[0]})" if last_error else ""
        fail(f"{path}: the entry would produce invalid YAML{detail}; add the finding by hand")
    write_text_atomic(path, text)
    print(finding_id)
    return 0


def outside_model_changes(repo: Path, model: Model, paths: set[str]) -> list[str]:
    """The changed paths that are not under the model directory."""
    try:
        model_root = model.dir.resolve().relative_to(repo.resolve()).as_posix().strip("/")
    except ValueError:
        model_root = ""
    return [
        path for path in paths
        if not (model_root and (path == model_root or path.startswith(model_root + "/")))
    ]


def dirty_path_allowance(repo: Path, raw_value) -> set[str] | None:
    """C-171: normalize `--allow-dirty`; None means bare/all, a set exact files.

    argparse stores one entry per repeatable flag: True for the bare form, a
    string for `--allow-dirty PATH`. Exact repo-relative paths keep the bypass
    narrow; a bare flag anywhere in the repeat keeps the pre-0.22 meaning.
    """
    if raw_value in (None, False):
        return set()
    values = raw_value if isinstance(raw_value, list) else [raw_value]
    if any(value is True for value in values):
        return None
    allowed: set[str] = set()
    for value in values:
        if value in (None, False):
            continue
        text = str(value).strip()
        if not text:
            fail("--allow-dirty PATH must be non-empty")
        if os.path.isabs(text):
            try:
                relative = Path(text).resolve().relative_to(repo.resolve()).as_posix()
            except ValueError:
                fail(f"--allow-dirty path escapes the repository: {text}")
        else:
            normalized = os.path.normpath(text)
            if normalized in {"", ".", ".."} or normalized.startswith(f"..{os.sep}"):
                fail(f"--allow-dirty PATH must stay inside the repository: {text}")
            relative = Path(normalized).as_posix()
        if relative in {"", "."}:
            fail("--allow-dirty PATH must name a file, not the repository root")
        allowed.add(relative)
    return allowed


def lock_outside_dirt(repo: Path, model: Model, args: argparse.Namespace) -> list[str]:
    """Uncommitted outside-model paths a lock tolerates; refuses unallowed ones."""
    outside = outside_model_changes(repo, model, changed_paths_since(repo, "HEAD"))
    allowance = dirty_path_allowance(repo, getattr(args, "allow_dirty", None))
    blocked = [] if allowance is None else sorted(path for path in outside if path not in allowance)
    if blocked:
        # C-101/C-102/C-125/C-137: untracked debris and unrelated owner work
        # both trip the same refusal. Say which kind each path is so the agent
        # can see whether the worktree is genuinely carrying task content, and
        # name both escapes instead of forcing an unrelated commit order.
        untracked = untracked_paths(repo)
        tracked = sorted(path for path in blocked if path not in untracked)
        new_files = sorted(path for path in blocked if path in untracked)
        parts = []
        if tracked:
            parts.append("modified: " + _listed(tracked, limit=30))
        if new_files:
            parts.append("untracked: " + _listed(new_files, limit=30))
        fail(
            "uncommitted changes outside the model; commit them first, "
            "pass --allow-dirty to tolerate all, or repeat --allow-dirty PATH "
            "for each exact file the lock may ignore (" + "; ".join(parts) + ")"
        )
    return outside


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    """Whether `older` is `newer` or one of its ancestors."""
    return git_ok(repo, "merge-base", "--is-ancestor", older, newer) is not None


def scope_paths_equal(repo: Path, older: str, newer: str, paths: list[str]) -> bool:
    """Whether the node's scope files are byte- and mode-identical at two commits."""
    diff = git_ok(repo, "diff", *DIFF_SAFETY, "--name-only", "-z", older, newer, "--", *paths)
    return diff == ""


def scope_landing_commit(repo: Path, node: dict, at: str) -> str:
    """C-173: the commit a finished pending review lands on.

    `stamp` has already proved that the pending digest matches a clean `at`,
    so a commit whose scope tree is identical to `at` matches that digest too.
    The newest scope-touching commit is the cheap linear-history answer and is
    one diff away. Only when merge-history path filtering makes it lie do we
    walk backwards for the first commit of the contiguous identical tree state;
    using that first match keeps a later foreign commit out of provenance while
    never landing before a metadata change `verify` would still count.
    """
    paths = sorted(node_paths(node))
    if not paths:
        return at
    touching = [
        line.strip()
        for line in (git_ok(repo, "rev-list", at, "--", *paths) or "").splitlines()
        if line.strip()
    ]
    fallback = touching[0] if touching else at
    if scope_paths_equal(repo, fallback, at, paths):
        return fallback

    matches = []
    for commit in (git_ok(repo, "rev-list", at) or "").splitlines():
        commit = commit.strip()
        if not commit or not scope_paths_equal(repo, commit, at, paths):
            break
        matches.append(commit)
    return matches[-1] if matches else fallback


def _anchors_at_commit(repo: Path, model: Model, node: dict, rev: str) -> set[str] | None:
    """Anchors recorded in `node`'s YAML file at `rev`, or None if unreadable."""
    try:
        rel = node_source(model, node).resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return None
    committed = git_ok(repo, "show", f"{rev}:{rel}")
    if committed is None:
        return None
    try:
        import yaml

        parsed = yaml.safe_load(committed)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    return set(node_anchors(parsed))


def unaffected_advances(
    repo: Path, model: Model, report: dict, base_sha: str, at: str,
) -> tuple[list[str], list[tuple[str, str]]]:
    """C-198/C-220: stale nodes the report answered `unaffected` that the lock may advance.

    An `unaffected` answer is the review attestation for the task's diff, so a
    node whose only changes since `generated_at` lie inside `base..at` can move
    to `at` the way `stamp --all` moves a pending node. Conservative on every
    axis: a task-basis answer that is current before the lock, no change to the
    node's files outside the range, and every anchor in a changed file either
    still citing the text it cited at `generated_at` or already updated in this
    task with a valid target (a shifted un-remapped anchor still holds). A
    node with a stale `stamp: pending` marker (e.g. from an earlier remap
    before a post-QA tweak) qualifies too once its fresh `unaffected` answer
    matches `at`; a current pending marker is left for `stamp --all`.
    Returns (advance, held-with-reason). Must run before the lock rewrites
    the report's answers.
    """
    candidates = [
        item[len("behavior:"):]
        for item, entry in sorted(report_dispositions(report).items())
        if item.startswith("behavior:") and entry.get("status") == "unaffected"
        and entry.get("basis") != "view"
    ]
    by_id = model.by_id()
    reachable = head_reachable(repo)
    after_head = changed_paths_since(repo, at)
    pending_cache: dict[str, bool] = {}
    advance: list[str] = []
    held: list[tuple[str, str]] = []
    for node_id in candidates:
        node = by_id.get(node_id)
        if node is None or is_retired(node):
            continue
        if node.get("stamp") == "pending" and pending_stamp_current(repo, node, pending_cache):
            continue
        generated = resolve_reachable_commit(repo, reachable, str(node.get("generated_at") or ""))
        if generated is None:
            continue
        paths = node_paths(node)
        touched = paths & changed_paths_since(repo, generated)
        if not touched:
            continue
        if paths & after_head:
            held.append((node_id, "its files changed after the locked head"))
            continue
        if not is_ancestor(repo, base_sha, generated) and (git_ok(
            repo, "diff", *DIFF_SAFETY, "--name-only", generated, base_sha, "--", *sorted(paths)
        ) or "").strip():
            held.append((node_id, "its files changed before the task's base"))
            continue
        shifted = False
        generated_anchors: set[str] | None = None
        anchors_loaded = False
        for item in node_evidence(node):
            anchor = item["anchor"]
            path, start, end = parse_anchor(anchor)
            if path not in touched or start is None:
                continue
            # The files equal `at` (checked above), so both sides come from Git.
            old = (git_ok(repo, "show", f"{generated}:{path}") or "").splitlines()
            new = (git_ok(repo, "show", f"{at}:{path}") or "").splitlines()
            stop = end if end is not None else start
            if old[start - 1:stop] != new[start - 1:stop]:
                # C-220: if this anchor was already updated in the node YAML
                # since `generated` (e.g. via pass-1 `anchor --remap`) and
                # resolves cleanly now, it is not un-remapped drift.
                if not anchors_loaded:
                    generated_anchors = _anchors_at_commit(repo, model, node, generated)
                    if generated_anchors is None:
                        generated_anchors = _anchors_at_commit(repo, model, node, base_sha)
                    anchors_loaded = True
                updated_in_task = generated_anchors is not None and anchor not in generated_anchors
                if updated_in_task and check_anchor(repo, anchor) is None:
                    sym = symbol_anchor_state(repo, item)
                    if sym["status"] not in {"failed", "drifted"}:
                        continue
                shifted = True
                break
        if shifted:
            held.append((node_id, f"an anchor's cited lines moved; `anchor --remap`, then `stamp {node_id}`"))
            continue
        advance.append(node_id)
    if advance:
        # The answer must have been current before the lock blesses it.
        spec = report_spec(report)
        change = collect_changes(repo, spec) if spec else None
        items = compute_impact(repo, model, change, report, review_change=change)["review"]["items"] if change else []
        current = {
            entry["key"] for entry in items
            if entry.get("disposition") and not entry.get("disposition_stale")
        }
        for node_id in list(advance):
            if f"behavior:{node_id}" not in current:
                advance.remove(node_id)
                held.append((node_id, f"its `unaffected` answer was stale before the lock; re-review, then `stamp {node_id}`"))
    return advance, held


def stamp_report(
    repo: Path,
    model: Model,
    report: dict,
    at_rev: str | None,
    args: argparse.Namespace,
    collect: list[dict] | None = None,
) -> int:
    """Lock a report's `head` and move its review basis with the range.

    A disposition recorded at `base..workdir` is about the content that just
    became the commit, so the head stamp rewrites its range and fingerprint
    instead of leaving every answer stale. The worktree must have no changes
    outside the model directory: a code change that is not in the commit would
    make the stamped range a lie.
    """
    base = report.get("base")
    if not isinstance(base, str) or not base.strip():
        fail(f"report {report.get('id')!r} has no base commit to lock")
    at = resolve_commit(repo, at_rev) if at_rev else head_commit(repo)
    reachable = {
        line.strip()
        for line in (git_ok(repo, "rev-list", "HEAD") or "").splitlines()
        if line.strip()
    }
    if at not in reachable:
        fail(f"{at} is not a commit on HEAD's history")
    base_sha = resolve_commit(repo, base.strip())
    if base_sha not in reachable:
        fail(f"report {report.get('id')!r}'s base is not on HEAD's history")
    if base_sha == at:
        fail(f"report {report.get('id')!r}'s task range would be empty; nothing to lock")
    old_specs = {report_spec(report)}
    old_head = report.get("head")
    if isinstance(old_head, str) and old_head.strip():
        old_sha = resolve_commit(repo, old_head.strip())
        if old_sha != at:
            fail(
                f"report {report.get('id')!r} is already locked at {old_head.strip()}; "
                "start a new report for later work"
            )
        old_specs.add(f"{base.strip()}..{old_sha}")

    outside = lock_outside_dirt(repo, model, args)

    path = report_source(model, report)
    try:
        raw = load_yaml(path)
    except AriError as exc:
        fail(f"{exc}{report_check_hint(report, path)}")
    if not isinstance(raw, dict):
        fail(f"{path} is not a report mapping{report_check_hint(report, path)}")
    raw.pop("_file", None)
    validate_report_before_write(repo, model, {**raw, "head": at}, path, reachable=reachable)
    advance, held = unaffected_advances(repo, model, report, base_sha, at)
    new_spec = f"{base.strip()}..{at}"
    task_change = collect_changes(repo, new_spec)
    fingerprint = review_fingerprint(repo, task_change, model)
    # Moved answers keep their per-item identity too: recompute each item's
    # fingerprint over the locked change (D-49).
    task_impact = compute_impact(repo, model, task_change, report, review_change=task_change)
    item_fingerprints = {
        entry["key"]: entry.get("item_fingerprint")
        for entry in task_impact["review"]["items"]
    }
    valid_task_keys = set(item_fingerprints)

    rewritten = 0
    pruned: list[str] = []
    review = raw.get("review")
    entries = review.get("dispositions") if isinstance(review, dict) else None
    if isinstance(entries, list):
        kept_entries: list = []
        for entry in entries:
            if not isinstance(entry, dict):
                kept_entries.append(entry)
                continue
            basis = entry.get("basis")
            if basis == "view":
                kept_entries.append(entry)
                continue
            if basis is None and entry.get("range") not in old_specs:
                kept_entries.append(entry)
                continue
            item_key = str(entry.get("item") or "")
            if item_key not in valid_task_keys:
                # C-218: prune orphaned task-basis answers for items that left
                # the diff (e.g. reverted files) so locked reports stay honest.
                pruned.append(item_key)
                continue
            entry["range"] = new_spec
            entry["fingerprint"] = fingerprint
            entry["basis"] = "task"
            item_fp = item_fingerprints.get(item_key)
            if isinstance(item_fp, str):
                entry["item_fingerprint"] = item_fp
            else:
                entry.pop("item_fingerprint", None)
            kept_entries.append(entry)
            rewritten += 1
        if pruned:
            if kept_entries:
                review["dispositions"] = kept_entries
            else:
                review.pop("dispositions", None)
                if not review:
                    raw.pop("review", None)
    raw["head"] = at
    write_report_yaml(path, raw)
    report["head"] = at
    if isinstance(raw.get("review"), dict):
        report["review"] = raw["review"]
    else:
        report.pop("review", None)
    by_id = model.by_id()
    for node_id in advance:
        node = by_id[node_id]
        write_node_stamp(model, node, generated_at=at, pending=False, digest=None)
        node["generated_at"] = at
        node.pop("stamp", None)
        node.pop("stamp_digest", None)

    # C-205: a locked report whose manual QA is settled is finished; the same
    # status-line writer as `report close` performs the transition.
    summary = raw.get("summary")
    manual = summary.get("manual_qa") if isinstance(summary, dict) else None
    qa_status = manual.get("status") if isinstance(manual, dict) else None
    closed = report.get("status") == "in-progress" and qa_status in {"done", "not-needed"}
    if closed:
        write_report_status(model, report, "done")

    payload = {
        "runtime": RUNTIME_VERSION,
        "report": report.get("id"),
        "at": at,
        "range": new_spec,
        "dispositions": rewritten,
        # C-196: machine readers get the same whole-file rewrite fact the
        # text path prints below.
        "rewrote": display_path(path, repo),
        "advanced": advance,
        "held": [{"id": node_id, "reason": reason} for node_id, reason in held],
        "status": report.get("status"),
        "closed": closed,
    }
    if pruned:
        payload["pruned"] = sorted(pruned)
    if outside:
        # --allow-dirty passed: the lock is on record about what it ignored.
        payload["dirty_outside"] = sorted(outside)
    if collect is not None:
        collect.append(payload)
    elif getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    if getattr(args, "json", False):
        return 0
    report_id = report.get("id")
    print(f"locked {report_id} at {at} ({new_spec}); {rewritten} review answer(s) moved with it")
    print(report_rewrite_notice(repo, path))  # C-196: the lock reserializes too
    if pruned:
        print(
            f"pruned {len(pruned)} orphaned disposition(s) not in {new_spec}: "
            + _listed(sorted(pruned), limit=12)
        )
    if outside:
        print(
            f"locked with {len(outside)} uncommitted outside-model file(s): "
            + _listed(sorted(outside), limit=20)
        )
    for node_id in advance:
        print(f"advanced {node_id} to {at}: answered unaffected in {report_id}")
    for node_id, reason in held:
        print(f"not advanced {node_id}: {reason}")
    if closed:
        print(f"closed {report_id}: status done (manual QA {qa_status})")
    elif report.get("status") in {"in-progress", "partial"}:
        print(f"locked {report_id}; run 'ariadne report close {report_id} --status done' once manual QA is done")
    return 0


def stamp_command(
    repo: Path,
    model: Model,
    args: argparse.Namespace,
    collect: list[dict] | None = None,
    *,
    skip_nodes: set[str] | None = None,
) -> int:
    """Record a review at HEAD (or --at), or mark worktree content pending.

    Several node ids stamp in one model load (C-108/C-195/C-201/C-203); every
    id is validated first, so an unknown one refuses the whole call.
    """
    node_ids = list(dict.fromkeys(getattr(args, "nodes", None) or []))
    stamp_all = bool(getattr(args, "all", False))
    as_pending = bool(getattr(args, "pending", False))
    clear_pending = bool(getattr(args, "clear_pending", False))
    if node_ids and stamp_all:
        fail("pass node ids or --all, not both")
    if not node_ids and not stamp_all:
        fail("pass a node id or --all")
    if clear_pending and (as_pending or getattr(args, "at", None)):
        fail("--clear-pending combines with node ids or --all only")

    by_id = model.by_id()
    if node_ids:
        unknown = [current for current in node_ids if current not in by_id]
        if unknown:
            fail(f"no node with id {', '.join(unknown)}; nothing was stamped")
        targets = [by_id[current] for current in node_ids]
    else:
        targets = [node for node in model.nodes if not is_retired(node)]
    if skip_nodes:
        targets = [node for node in targets if node["id"] not in skip_nodes]

    if clear_pending:
        # C-135: a pending review whose digest went stale after its own commit
        # deadlocks both directions — `stamp` refuses the mismatch, `--pending`
        # refuses the clean worktree. Clearing the marker is the named escape;
        # the node is stale again until a real review stamps it.
        cleared: list[str] = []
        not_pending: list[str] = []
        # --all narrows to nodes carrying a marker; naming one still gets the
        # explanatory skip.
        clear_targets = targets if not getattr(args, "all", False) else [
            node for node in targets if node.get("stamp") == "pending"
        ]
        for node in clear_targets:
            if node.get("stamp") == "pending":
                write_node_stamp(model, node, generated_at=None, pending=False, digest=None)
                node.pop("stamp", None)
                node.pop("stamp_digest", None)
                cleared.append(node["id"])
            else:
                not_pending.append(node["id"])
        payload = {"cleared": cleared, "not_pending": not_pending, "runtime": RUNTIME_VERSION}
        if getattr(args, "json", False):
            print(json.dumps(payload, indent=2))
        else:
            for current in cleared:
                print(f"cleared pending {current}; re-review, then `stamp {current}`")
            for current in not_pending:
                print(f"skipped {current}: no pending marker")
        # A node with no marker is a skip, not a failure — same contract as
        # `stamp`'s "already current; nothing to stamp".
        return 0

    report = verify_model(repo, model)
    stale = report["stale"]
    pending_nodes = set(report["pending"])
    off_history = report["off_history"]

    stamped: list[str] = []
    marked: list[str] = []
    skipped: list[tuple[str, str]] = []
    failed: list[tuple[str, str]] = []
    landed: dict[str, str] = {}
    at: str | None = None
    if as_pending:
        worktree_changed = changed_paths_since(repo, "HEAD") if not report.get("unborn") else set()
        if stamp_all:
            targets = [
                node for node in targets
                if node["id"] in pending_nodes
                or (node["id"] in stale and report["stale_detail"].get(node["id"], {}).get("worktree"))
            ]
        for node in targets:
            current = node["id"]
            uninitialized = not str(node.get("generated_at") or "").strip()
            seed_head: str | None = None
            if uninitialized:
                if not (node_paths(node) & worktree_changed):
                    failed.append((current, "no uncommitted changes; use `stamp <id>`"))
                    continue
                seed_head = head_commit(repo)
            elif current not in pending_nodes:
                detail = report["stale_detail"].get(current, {})
                if current not in stale:
                    failed.append((current, "not stale; nothing to mark pending"))
                    continue
                if not detail.get("worktree"):
                    if node.get("stamp") == "pending":
                        failed.append((
                            current,
                            "pending review no longer matches and nothing is uncommitted; "
                            f"`stamp {current} --clear-pending` clears the marker",
                        ))
                    else:
                        failed.append((current, "no uncommitted changes; use `stamp <id>`"))
                    continue
            digest = node_content_digest(repo, node)
            write_node_stamp(model, node, generated_at=seed_head, pending=True, digest=digest)
            if seed_head is not None:
                node["generated_at"] = seed_head
            node["stamp"] = "pending"
            node["stamp_digest"] = digest
            marked.append(current)
    else:
        at = resolve_commit(repo, args.at) if getattr(args, "at", None) else head_commit(repo)
        reachable = {
            line.strip()
            for line in (git_ok(repo, "rev-list", "HEAD") or "").splitlines()
            if line.strip()
        }
        if at not in reachable:
            fail(f"{at} is not a commit on HEAD's history")
        if stamp_all:
            # Off-history stamps whose files are unchanged since that commit
            # still describe this content (C-068, C-070); changed ones need a
            # re-read and an explicit `stamp <id>`.
            targets = [
                node for node in targets
                if node.get("stamp") == "pending" or off_history.get(node["id"], {}).get("unchanged")
            ]
        changed_at = changed_paths_since(repo, at)
        for node in targets:
            current = node["id"]
            if current not in stale and current not in pending_nodes and current not in off_history:
                skipped.append((current, "already current; nothing to stamp"))
                continue
            if node.get("stamp") == "pending":
                digest = node.get("stamp_digest")
                if not isinstance(digest, str) or node_content_digest(repo, node) != digest:
                    failed.append((
                        current,
                        "pending review no longer matches the worktree; re-review first, "
                        f"or `stamp {current} --clear-pending` to drop the marker",
                    ))
                    continue
            if node_paths(node) & changed_at:
                failed.append((current, "still has uncommitted changes; commit first or use --pending"))
                continue
            # C-173: a finished pending review lands where its content landed,
            # unless the caller named the commit.
            landing = at
            if node.get("stamp") == "pending" and not getattr(args, "at", None):
                landing = scope_landing_commit(repo, node, at)
            write_node_stamp(model, node, generated_at=landing, pending=False, digest=None)
            node["generated_at"] = landing
            node.pop("stamp", None)
            node.pop("stamp_digest", None)
            stamped.append(current)
            if landing != at:
                landed[current] = landing

    # A stamped node still owes its enumerable claims a re-read next time:
    # the reminder prints them now so a fresh stamp is never trusted blind.
    # Every hint here is advisory — stamping just discharged the node's review,
    # so nothing on this list is owed now. The prefix says so; eight field
    # reports (C-92 and followers) misread the bare phrasing as an imperative.
    enumerable: list[dict] = []
    for current in stamped + marked:
        node = by_id.get(current)
        if node is None:
            continue
        for index, claim in enumerate(node.get("l1") or [], 1):
            if enumerable_claim_marker(str(claim.get("claim") or "")) is not None:
                enumerable.append({
                    "id": current, "index": index,
                    "text": str(claim.get("claim") or ""),
                })

    payload = {
        "at": at,
        "stamped": stamped,
        "landed": landed,
        "pending": marked,
        "skipped": [{"id": item, "reason": reason} for item, reason in skipped],
        "failed": [{"id": item, "reason": reason} for item, reason in failed],
        "enumerable": enumerable,
        "runtime": RUNTIME_VERSION,
    }
    if collect is not None:
        collect.append(payload)
    elif getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    if getattr(args, "json", False):
        return 0 if not failed else 1
    # C-107: every outcome line prints before any advisory.
    for current in stamped:
        if current in landed:
            print(f"stamped {current} at {landed[current]} (its scope content matches the pending review there; HEAD is {at})")
        else:
            print(f"stamped {current} at {at}")
    for current in marked:
        print(f"pending {current}")
    for current, reason in skipped:
        print(f"skipped {current}: {reason}")
    for current, reason in failed:
        print(f"not stamped {current}: {reason}")
    print_stamp_advisories(enumerable, verbose=bool(getattr(args, "verbose", False)))
    if not stamped and not marked and not skipped and not failed:
        print("nothing to stamp")
    return 0 if not failed else 1


def print_stamp_advisories(enumerable: list[dict], *, verbose: bool) -> None:
    """The re-read hints after a stamp: one count line, per claim with -v (C-149/C-203).

    Nothing on the list is owed now (D-64), so the default is a single line
    naming the nodes; `--json` always carries every claim.
    """
    if not enumerable:
        return
    if verbose:
        for entry in enumerable:
            print(
                f"advisory: re-read on next stamp: {entry['id']} claim {entry['index']}: "
                f"{entry['text'][:100]}"
            )
        print(
            f"{len(enumerable)} advisory re-read hint(s); nothing is owed now — "
            "they resurface when the node's files change"
        )
        return
    ids = list(dict.fromkeys(entry["id"] for entry in enumerable))
    print(
        f"advisory: {len(enumerable)} claim(s) to re-read on next review in {', '.join(ids)}; "
        "nothing is owed now; --verbose lists them"
    )


def _listed(values: list[str], limit: int = 8) -> str:
    """A compact comma list that counts what it leaves out."""
    return ", ".join(values[:limit]) + (f", +{len(values) - limit} more" if len(values) > limit else "")


def lock_command(repo: Path, model: Model, report: dict, args: argparse.Namespace) -> int:
    """`stamp --all`, then `stamp --report <id>`, in one model load (C-146/C-201).

    The outside-model dirt check and report validation run first so a refused
    lock stamps nothing (C-216). Any `stamp --all` failure stops before the
    lock exactly as the sequential `stamp --all && stamp --report` ceremony
    would, except stale `stamp: pending` nodes that already carry a fresh
    `unaffected` disposition for this report — those advance during the lock
    step (C-220). `--allow-dirty` is a gate for the report lock, not a way to
    stamp content that is still uncommitted.
    """
    report_id = report.get("id")
    lock_outside_dirt(repo, model, args)
    at_rev = getattr(args, "at", None)
    at = resolve_commit(repo, at_rev) if at_rev else head_commit(repo)
    reachable = head_reachable(repo)
    path = report_source(model, report)
    try:
        raw = load_yaml(path)
    except AriError as exc:
        fail(f"{exc}{report_check_hint(report, path)}")
    if not isinstance(raw, dict):
        fail(f"{path} is not a report mapping{report_check_hint(report, path)}")
    raw.pop("_file", None)
    validate_report_before_write(repo, model, {**raw, "head": at}, path, reachable=reachable)

    skip_nodes: set[str] = set()
    base = report.get("base")
    if isinstance(base, str) and base.strip() and at in reachable:
        base_sha = resolve_commit(repo, base.strip())
        if base_sha in reachable and base_sha != at:
            will_advance, _held = unaffected_advances(repo, model, report, base_sha, at)
            by_id = model.by_id()
            skip_nodes = {
                node_id for node_id in will_advance
                if by_id.get(node_id, {}).get("stamp") == "pending"
            }

    as_json = bool(getattr(args, "json", False))
    collect: list[dict] = []
    stamp_args = argparse.Namespace(
        nodes=[], all=True, pending=False, clear_pending=False,
        at=at_rev,
        json=as_json, verbose=bool(getattr(args, "verbose", False)),
    )
    stamp_command(repo, model, stamp_args, collect, skip_nodes=skip_nodes)
    locked = not collect[0]["failed"]
    if locked:
        stamp_report(repo, model, report, at_rev, args, collect)
    elif not as_json:
        print(f"not locked {report_id}: fix the stamp failures above, then `ariadne lock {report_id}`")
    if as_json:
        print(json.dumps({
            "runtime": RUNTIME_VERSION,
            "report": report_id,
            "stamp": collect[0],
            "lock": collect[1] if locked else None,
            "locked": locked,
        }, indent=2))
    return 0 if locked else 1


def reconcile_command(repo: Path, model: Model, report: dict, args: argparse.Namespace) -> int:
    """C-146/C-201: a read-only preview of the ordered steps a task still owes.

    Built from the same impact and verify passes the writing verbs use:
    required answers, reviewed nodes to mark pending, stale committed nodes to
    stamp, the commit, then `lock`. Nothing is written.
    """
    report_id = report.get("id")
    spec = report_spec(report)
    if spec is None:
        fail(f"report {report_id!r} has no base; nothing to reconcile")
    head = report.get("head") if isinstance(report.get("head"), str) and report["head"].strip() else None
    change = collect_changes(repo, spec)
    impact = compute_impact(
        repo, model, change, report, review_change=task_review_change(repo, model, change, report)
    )
    review = impact["review"]
    task_ids = {behavior["id"] for behavior in impact["behaviors"]}
    health = verify_model(repo, model)
    answers = report_dispositions(report)
    unaffected = {
        item[len("behavior:"):] for item, entry in answers.items()
        if item.startswith("behavior:") and entry.get("status") == "unaffected"
    }
    # A locked task does not owe staleness that later commits introduced.
    after_head = changed_paths_since(repo, head) if head else set()
    by_id = model.by_id()
    to_pend: list[str] = []
    to_clear: list[str] = []
    to_stamp: list[str] = []
    advance: list[str] = []
    for node_id in sorted(health["stale"]):
        if node_id not in task_ids or node_paths(by_id[node_id]) & after_head:
            continue
        marked = by_id[node_id].get("stamp") == "pending"
        if node_id in unaffected and not head and not marked:
            advance.append(node_id)  # the lock advances it once committed
        elif health["stale_detail"].get(node_id, {}).get("worktree"):
            to_pend.append(node_id)
        else:
            # C-135: a committed node with a stale marker needs it cleared first.
            (to_clear if marked else to_stamp).append(node_id)
    dirty = sorted(changed_paths_since(repo, "HEAD"))
    outside = outside_model_changes(repo, model, set(dirty))

    steps: list[dict] = []
    orphaned = orphaned_dispositions(repo, model, report, impact=impact)
    if orphaned:
        steps.append({
            "step": "prune", "items": orphaned,
            "text": f"prune {len(orphaned)} orphaned disposition(s) no longer in diff: {_listed(orphaned)}",
            "command": f"ariadne disposition --report {report_id} --prune",
        })
    owed = list(review["unanswered"])
    if owed:
        steps.append({
            "step": "answer", "items": owed,
            "text": f"answer {len(owed)} required review item(s): {_listed(owed)}",
            "command": f"ariadne impact --scope task --report {report_id} --required-only",
        })
    if to_pend:
        steps.append({
            "step": "pending", "nodes": to_pend,
            "text": f"re-review, then mark {len(to_pend)} node(s) pending",
            "command": f"ariadne stamp {' '.join(to_pend)} --pending",
        })
    if to_clear:
        steps.append({
            "step": "clear", "nodes": to_clear,
            "text": f"clear {len(to_clear)} pending marker(s) that no longer match committed files",
            "command": f"ariadne stamp {' '.join(to_clear)} --clear-pending",
        })
    if to_stamp or to_clear:
        steps.append({
            "step": "stamp", "nodes": to_stamp + to_clear,
            "text": f"re-review {len(to_stamp) + len(to_clear)} node(s) stale on committed changes",
            "command": f"ariadne stamp {' '.join(to_stamp + to_clear)}",
        })
    if dirty:
        steps.append({
            "step": "commit", "files": len(dirty), "outside_model": len(outside),
            "text": f"commit {len(dirty)} uncommitted file(s) ({len(outside)} outside the model)",
            "command": "git commit",
        })
    if not head:
        # Project the state after this plan's own pending step; a dry run that
        # still says "stamps 0" would send the reader back to verify (C-146).
        pending_count = len(health["pending"]) + len(to_pend)
        steps.append({
            "step": "lock", "advances": advance,
            "text": (
                f"lock: stamps {pending_count} pending node(s)"
                + (f", advances {len(advance)} answered unaffected" if advance else "")
                + ", locks head, then commit its model edits"
            ),
            "command": f"ariadne lock {report_id}",
        })
    elif report.get("status") in {"in-progress", "partial"}:
        steps.append({
            "step": "close", "text": "close the report once manual QA is done",
            "command": f"ariadne report close {report_id} --status done",
        })
    payload = {
        "runtime": RUNTIME_VERSION,
        "report": report_id,
        "range": spec,
        "locked": head,
        "review": {
            "required_total": review["required_total"],
            "required_answered": review["required_answered"],
            "owed": owed,
            "orphaned": orphaned,
        },
        "pending": to_pend,
        "clear_pending": to_clear,
        "stamp": to_stamp + to_clear,
        "advance_at_lock": advance,
        "dirty": dirty,
        "steps": steps,
    }
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
        return 0
    print(f"reconcile {report_id} ({spec}); dry run, nothing written:")
    for index, step in enumerate(steps, 1):
        print(f"  {index}. {step['text']}: {step['command']}")
    if not steps:
        print(f"  nothing owed: {report_id} is locked, reconciled, and closed")
    return 0


def disposition_problem(status: str | None, note: str) -> str | None:
    """Why one (status, note) answer cannot be written, or None."""
    if status not in REVIEW_STATUSES:
        return f"review status {status!r} is not one of {', '.join(REVIEW_STATUSES)}"
    if status == "unaffected" and not note:
        return "an `unaffected` disposition needs a reason in --note"
    if status == "out-of-scope" and not note:
        return "an `out-of-scope` disposition needs a --note naming which report or task owns the item"
    if len(note) > 1000:
        return "review note is longer than 1000 characters"
    return None


def read_answer_lines(source: str, flag: str) -> list[str]:
    """Lines of a `--items-from`/`--items-file` source; '-' reads stdin."""
    if source == "-":
        return sys.stdin.read().splitlines()
    try:
        return Path(source).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        fail(f"cannot read {flag} {source}: {exc}")
    return []


def parse_answer_rows(lines: list[str]) -> dict[str, tuple[str, str]]:
    """`--items-file` rows: `key<TAB>status[<TAB>note]`; blank and `#` lines skip.

    The whole file is parsed before anything is written; a key repeated with a
    different answer is ambiguous and refused (C-153).
    """
    answers: dict[str, tuple[str, str]] = {}
    problems: list[str] = []
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t", 2)
        key = fields[0].strip()
        status = fields[1].strip() if len(fields) > 1 else ""
        note = fields[2].strip() if len(fields) > 2 else ""
        if not key or not status:
            problems.append(f"line {number}: expected key<TAB>status<TAB>note, got {line[:60]!r}")
            continue
        if key in answers and answers[key] != (status, note):
            problems.append(f"line {number}: {key} is answered twice with different values")
            continue
        answers[key] = (status, note)
    if problems:
        fail("--items-file: " + "; ".join(problems[:10]))
    if not answers:
        fail("--items-file has no answer rows")
    return answers


def disposition_answers(args: argparse.Namespace) -> dict[str, tuple[str, str]] | None:
    """Per-item answers for a paired or `--items-file` call; None for a group call.

    Paired mode (C-153/C-176) needs equal counts of --item, --status, and
    --note (or no --note): item i gets status i and note i. A group call keeps
    one shared status and note (D-63); any other shape is ambiguous.
    """
    statuses = [str(value) for value in (args.status or [])]
    notes = [str(value) for value in (args.note or [])]
    if args.items_file is not None:
        if args.item or args.items_from or statuses or notes or args.clear:
            fail("--items-file carries its own statuses and notes; it takes no --item, "
                 "--items-from, --status, --note, or --clear")
        return parse_answer_rows(read_answer_lines(args.items_file, "--items-file"))
    items = list(args.item or [])
    uniform = len(set(statuses)) <= 1 and len(set(notes)) <= 1
    if uniform:
        return None
    paired = len(items) > 1 and len(statuses) == len(items) and len(notes) in {0, len(items)}
    if not paired:
        fail(
            "one disposition call applies a single --status and --note to every --item, or pairs "
            "them by position when the --item, --status, and --note counts are equal (or no --note); "
            f"got {len(items)} --item, {len(statuses)} --status ({', '.join(sorted(set(statuses))) or 'none'}), "
            f"{len(notes)} --note — use --items-file for key<TAB>status<TAB>note rows"
        )
    if args.items_from or args.clear:
        fail("paired --item/--status/--note answers take no --items-from or --clear; "
             "use --items-file for key<TAB>status<TAB>note rows")
    answers: dict[str, tuple[str, str]] = {}
    for index, key in enumerate(items):
        key = str(key).strip()
        if not key:
            fail("paired --item values must be non-empty")
        answer = (statuses[index], notes[index] if notes else "")
        if key in answers and answers[key] != answer:
            fail(f"{key} is paired with two different answers")
        answers[key] = answer
    return answers


def record_disposition(
    repo: Path,
    model: Model,
    report: dict | None,
    change: Change,
    items: list[str],
    status: str | None,
    note: str | None,
    clear: bool,
    answers: dict[str, tuple[str, str]] | None = None,
) -> dict:
    """Write review answers into the task report and return fresh impact.

    Every item shares the one status and note — or, with `answers`, carries
    its own (status, note) pair (C-153) — is validated against a single
    recomputed impact before anything is written, and lands in one atomic
    report rewrite (D-48, D-49).
    """
    if answers is not None:
        items = list(answers)
    if not isinstance(report, dict):
        fail("a review disposition needs a selected task report; pass --report <id>")
    seen: set[str] = set()
    selected: list[str] = []
    for raw_item in items:
        key = str(raw_item).strip()
        if not key or key in seen:
            continue
        seen.add(key)
        selected.append(key)
    if not selected:
        fail("choose review items with --item, --items-from, or --items-file")
    if len(selected) > DISPOSITION_ITEM_LIMIT:
        fail(
            f"one disposition call writes at most {DISPOSITION_ITEM_LIMIT} items; "
            f"got {len(selected)}"
        )
    path = report_source(model, report)
    basis = task_review_change(repo, model, change, report)
    current = compute_impact(repo, model, change, report, review_change=basis)
    available = {entry["key"] for entry in current["review"]["items"]}
    item_fps = {entry["key"]: entry.get("item_fingerprint") for entry in current["review"]["items"]}
    unknown = [item for item in selected if item not in available]
    if unknown:
        listed = ", ".join(sorted(available)[:12]) or "none"
        if len(selected) == 1:
            fail(f"{unknown[0]!r} is not a review item for {change.spec}; available: {listed}")
        fail(f"not review items for {change.spec}: {', '.join(sorted(unknown))}; available: {listed}")
    resolved: dict[str, tuple[str | None, str | None]] = {}
    if clear:
        resolved = {item: (None, None) for item in selected}
    else:
        problems: list[str] = []
        for item in selected:
            item_status, item_note = answers[item] if answers is not None else (status, note)
            item_note = (item_note or "").strip()
            problem = disposition_problem(item_status, item_note)
            if problem:
                problems.append(problem if answers is None else f"{item}: {problem}")
            resolved[item] = (item_status, item_note)
        if problems:
            # The whole set is validated before anything is written (C-153).
            fail(problems[0] if len(problems) == 1 else "; ".join(problems))

    # An answer for an item the task also returns is stored against the task
    # range, so the worktree view can read it later. An item that only exists in
    # the viewed change is stored against that change, because the task cannot
    # describe it.
    task_spec = report_spec(report)
    has_task = task_spec is not None
    if basis is change:
        task_keys = available
        task_item_fps = item_fps
    else:
        task_impact = compute_impact(repo, model, basis, report, review_change=basis)
        task_keys = {entry["key"] for entry in task_impact["review"]["items"]}
        task_item_fps = {entry["key"]: entry.get("item_fingerprint") for entry in task_impact["review"]["items"]}
    basis_is_task = has_task and basis.spec == task_spec

    try:
        raw = load_yaml(path)
    except AriError as exc:
        fail(f"{exc}{report_check_hint(report, path)}")
    if not isinstance(raw, dict):
        fail(f"{path} is not a report mapping{report_check_hint(report, path)}")
    raw.pop("_file", None)
    review = raw.get("review")
    if not isinstance(review, dict):
        review = {}
    entries = review.get("dispositions")
    if not isinstance(entries, list):
        entries = []
    selected_set = set(selected)
    kept = [
        entry for entry in entries
        if not (isinstance(entry, dict) and entry.get("item") in selected_set)
    ]
    if not clear:
        at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        for item in selected:
            status, note = resolved[item]
            use_task = has_task and item in task_keys
            entry_basis = basis if use_task else change
            entry_fingerprint = (
                current["review"]["fingerprint"]
                if use_task
                else current["review"]["view_fingerprint"]
            )
            entry_item_fingerprint = task_item_fps.get(item) if use_task else item_fps.get(item)
            entry = {
                "item": item,
                "status": status,
                "at": at,
                "range": entry_basis.spec,
                "fingerprint": entry_fingerprint,
                "basis": "task" if use_task and basis_is_task else "view",
            }
            if isinstance(entry_item_fingerprint, str):
                entry["item_fingerprint"] = entry_item_fingerprint
            if note:
                entry["note"] = note
            kept.append(entry)
    kept = [entry for entry in kept if isinstance(entry, dict)]
    kept.sort(key=lambda entry: str(entry.get("item", "")))
    if kept:
        review["dispositions"] = kept
        raw["review"] = review
    else:
        review.pop("dispositions", None)
        if review:
            raw["review"] = review
        else:
            raw.pop("review", None)

    write_report_yaml(path, raw)
    if isinstance(raw.get("review"), dict):
        report["review"] = raw["review"]
    else:
        report.pop("review", None)

    updated = compute_impact(repo, model, change, report, review_change=basis)
    return updated


def reaffirm_dispositions(repo: Path, model: Model, report: dict | None, change: Change) -> tuple[dict, list[str]]:
    """Re-record the report's stale answers unchanged at the current range.

    C-136: a diff revision stales every answer whose item fingerprint moved,
    even when the item's own evidence did not, and the re-answers are almost
    always identical. Reaffirming replays each stored status and note with a
    fresh range and fingerprints — an assertion that the answer still holds,
    not a skip of the question.
    """
    if not isinstance(report, dict):
        fail("a review disposition needs a selected task report; pass --report <id>")
    path = report_source(model, report)
    basis = task_review_change(repo, model, change, report)
    current = compute_impact(repo, model, change, report, review_change=basis)
    stale_items = [
        entry for entry in current["review"]["items"]
        if entry.get("disposition") and entry.get("disposition_stale")
    ]
    if not stale_items:
        return current, []

    task_spec = report_spec(report)
    has_task = task_spec is not None
    if basis is change:
        task_keys = {entry["key"] for entry in current["review"]["items"]}
        task_item_fps = {entry["key"]: entry.get("item_fingerprint") for entry in current["review"]["items"]}
    else:
        task_impact = compute_impact(repo, model, basis, report, review_change=basis)
        task_keys = {entry["key"] for entry in task_impact["review"]["items"]}
        task_item_fps = {entry["key"]: entry.get("item_fingerprint") for entry in task_impact["review"]["items"]}
    item_fps = {entry["key"]: entry.get("item_fingerprint") for entry in current["review"]["items"]}
    basis_is_task = has_task and basis.spec == task_spec

    try:
        raw = load_yaml(path)
    except AriError as exc:
        fail(f"{exc}{report_check_hint(report, path)}")
    if not isinstance(raw, dict):
        fail(f"{path} is not a report mapping{report_check_hint(report, path)}")
    raw.pop("_file", None)
    review = raw.get("review")
    if not isinstance(review, dict):
        review = {}
    entries = review.get("dispositions")
    if not isinstance(entries, list):
        entries = []
    stale_keys = {entry["key"] for entry in stale_items}
    kept = [
        entry for entry in entries
        if not (isinstance(entry, dict) and entry.get("item") in stale_keys)
    ]
    at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    reaffirmed: list[str] = []
    for item in stale_items:
        key = item["key"]
        disposition = item["disposition"]
        use_task = has_task and key in task_keys
        entry_basis = basis if use_task else change
        entry_fingerprint = (
            current["review"]["fingerprint"]
            if use_task
            else current["review"]["view_fingerprint"]
        )
        entry_item_fingerprint = task_item_fps.get(key) if use_task else item_fps.get(key)
        entry = {
            "item": key,
            "status": disposition.get("status"),
            "at": at,
            "range": entry_basis.spec,
            "fingerprint": entry_fingerprint,
            "basis": "task" if use_task and basis_is_task else "view",
        }
        if isinstance(entry_item_fingerprint, str):
            entry["item_fingerprint"] = entry_item_fingerprint
        if disposition.get("note"):
            entry["note"] = disposition["note"]
        kept.append(entry)
        reaffirmed.append(key)
    kept = [entry for entry in kept if isinstance(entry, dict)]
    kept.sort(key=lambda entry: str(entry.get("item", "")))
    if kept:
        review["dispositions"] = kept
        raw["review"] = review
    else:
        review.pop("dispositions", None)
        if review:
            raw["review"] = review
        else:
            raw.pop("review", None)

    write_report_yaml(path, raw)
    if isinstance(raw.get("review"), dict):
        report["review"] = raw["review"]
    else:
        report.pop("review", None)

    updated = compute_impact(repo, model, change, report, review_change=basis)
    return updated, reaffirmed


def prune_dispositions(repo: Path, model: Model, report: dict | None, change: Change) -> tuple[dict, list[str]]:
    """Remove task-basis dispositions whose items left the report's diff (C-218)."""
    if not isinstance(report, dict):
        fail("a review disposition needs a selected task report; pass --report <id>")
    path = report_source(model, report)
    basis = task_review_change(repo, model, change, report)
    if basis is change:
        task_impact = compute_impact(repo, model, change, report, review_change=basis)
        current = task_impact
    else:
        task_impact = compute_impact(repo, model, basis, report, review_change=basis)
        current = compute_impact(repo, model, change, report, review_change=basis)
    orphaned = orphaned_dispositions(repo, model, report, impact=task_impact)
    if not orphaned:
        return current, []
    orphan_set = set(orphaned)
    try:
        raw = load_yaml(path)
    except AriError as exc:
        fail(f"{exc}{report_check_hint(report, path)}")
    if not isinstance(raw, dict):
        fail(f"{path} is not a report mapping{report_check_hint(report, path)}")
    raw.pop("_file", None)
    review = raw.get("review")
    if not isinstance(review, dict):
        return current, []
    entries = review.get("dispositions")
    if not isinstance(entries, list):
        return current, []
    kept = [
        entry for entry in entries
        if not (
            isinstance(entry, dict)
            and entry.get("basis") != "view"
            and str(entry.get("item") or "") in orphan_set
        )
    ]
    if kept:
        review["dispositions"] = kept
        raw["review"] = review
    else:
        review.pop("dispositions", None)
        if review:
            raw["review"] = review
        else:
            raw.pop("review", None)
    write_report_yaml(path, raw)
    if isinstance(raw.get("review"), dict):
        report["review"] = raw["review"]
    else:
        report.pop("review", None)
    updated = compute_impact(repo, model, change, report, review_change=basis)
    return updated, orphaned



def package_of(path: str, package_root: str) -> str:
    prefix = package_root.rstrip("/")
    if not prefix:
        return "(outside)"
    marker = prefix + "/"
    if marker not in path:
        return "(outside)"
    rest = path.split(marker, 1)[1]
    return rest.split("/", 1)[0] if "/" in rest else "(root)"


def status_rows(repo: Path, model: Model) -> list[tuple[str, int, int, int]]:
    """(package, modeled files, files, claims anchored in the package)."""
    active_nodes = [node for node in model.nodes if not is_retired(node)]
    modeled = {path for node in active_nodes for path in node_paths(node)}
    claims_by_package: Counter = Counter()
    for node in active_nodes:
        for anchor in node_anchors(node):
            claims_by_package[package_of(parse_anchor(anchor)[0], model.package_root)] += 1

    files_by_package: dict[str, list[str]] = defaultdict(list)
    for path in iter_code_files(repo, model):
        files_by_package[package_of(path, model.package_root)].append(path)

    rows: list[tuple[str, int, int, int]] = []
    for package, files in files_by_package.items():
        if not files:
            continue
        rows.append((package, sum(1 for path in files if path in modeled), len(files), claims_by_package[package]))
    rows.sort(key=lambda row: (-row[1], -row[2], row[0]))
    return rows


# ------------------------------------------------------------------------- json


def model_counts(model: Model) -> dict:
    """The numbers a report would otherwise type by hand.

    They describe the model as it is on disk right now, so a report can quote
    `report --json` instead of copying yesterday's verify line.
    """
    nodes = [node for node in model.nodes if not is_retired(node)]
    claims = sum(len(node.get("l1") or []) for node in nodes)
    anchors = sum(len(node_anchors(node)) for node in nodes)
    open_findings = [finding for finding in model.findings if finding.get("status") in {"open", "confirmed"}]
    open_decisions = [decision for decision in model.decisions if decision.get("status") == "open"]
    return {
        "nodes": len(nodes),
        "claims": claims,
        "anchors": anchors,
        "surfaces": sum(not is_retired(surface) for surface in model.surfaces.values()),
        "reports": len(model.reports),
        "findings": len(model.findings),
        "findings_open": len(open_findings),
        "decisions": len(model.decisions),
        "decisions_open": len(open_decisions),
    }


def model_payload(model: Model, selection: dict) -> dict:
    nodes = [{key: value for key, value in node.items() if not key.startswith("_")} for node in model.nodes]
    reports = [{key: value for key, value in report.items() if not key.startswith("_")} for report in model.reports]
    selected = selection.get("report")
    return {
        "runtime": RUNTIME_VERSION,
        "schema": model.schema,
        "title": model.config.get("title") or "model",
        "path_prefix": model.path_prefix,
        "package_root": model.package_root,
        "coverage_roots": model.config.get("coverage_roots") or [],
        "code_extensions": list(model.code_extensions),
        "nodes": nodes,
        "surfaces": model.surfaces,
        "domains": model.config.get("domains") or [],
        "relationships": model.config.get("relationships") or [],
        "findings": model.findings,
        "decisions": model.decisions,
        "reports": reports,
        "report": selected,
        "report_selection": {
            "reason": selection.get("reason"),
            "ambiguous": selection.get("ambiguous", False),
            "alternatives": selection.get("alternatives", []),
            "unresolved": selection.get("unresolved", []),
            "task_range": report_spec(selected),
        },
    }


def show_node(node: dict, model: Model) -> str:
    lines = [f"# {node['id']}", str(node.get("title", "")), "", str(node.get("l0", "")).strip(), ""]
    lines.append("## Mechanism")
    for index, item in enumerate(node.get("l1") or [], 1):
        lines.append(f"{index}. {str(item.get('claim', '')).strip()}")
        if item.get("kind"):
            lines.append(f"   kind: {item['kind']}")
        if item.get("anchor"):
            lines.append(f"   anchor: {item['anchor']}")
    lines.append("")
    if node.get("invariants"):
        lines.append("## Invariants")
        for invariant in node["invariants"]:
            lines.append(f"- {str(invariant.get('text', '')).strip()}  [{invariant.get('source', 'code')}]")
            for anchor in ([invariant["anchor"]] if invariant.get("anchor") else []) + list(invariant.get("anchors") or []):
                lines.append(f"  anchor: {anchor}")
        lines.append("")
    if node.get("failure_modes"):
        lines.append("## Failure modes")
        for failure in node["failure_modes"]:
            lines.append(f"- {str(failure.get('text', '')).strip()}")
            for anchor in ([failure["anchor"]] if failure.get("anchor") else []) + list(failure.get("anchors") or []):
                lines.append(f"  anchor: {anchor}")
        lines.append("")
    if node.get("surfaces"):
        lines.append("## User-facing surfaces that describe this behavior")
        for surface_id in node["surfaces"]:
            surface = model.surfaces.get(surface_id)
            if not surface:
                lines.append(f"- {surface_id} (missing from registry)")
                continue
            lines.append(f"- {surface_id}: {surface.get('title', '')}")
            if surface.get("file"):
                lines.append(f"  file: {surface['file']}")
            if surface.get("keys"):
                lines.append(f"  keys: {', '.join(surface['keys'])}")
        lines.append("")
    if node.get("depends_on"):
        lines.append("## Depends on")
        for dependency in node["depends_on"]:
            lines.append(f"- {dependency}")
        lines.append("")
    if node.get("files"):
        lines.append("## Scope")
        for path, note in node_scope_entries(node):
            lines.append(f"- {path}" + (f"  ({note})" if note else ""))
        lines.append("")
    lines.append(f"generated at {node.get('generated_at', '?')}")
    return "\n".join(lines)


# ----------------------------------------------------------------------- render


CSS = """
:root { --bg:#ffffff; --panel:#f6f7f9; --line:#e6e8ec; --fg:#0f172a; --dim:#54606f;
        --accent:#2563eb; --warn:#b45309; --bad:#be123c; --ok:#15803d; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--fg);
       font:14px/1.55 ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif; }
header { padding:22px 28px; border-bottom:1px solid var(--line); }
h1 { margin:0 0 6px; font-size:19px; letter-spacing:.2px; }
.sub { color:var(--dim); font-size:12.5px; }
.layout { display:flex; align-items:flex-start; }
nav { width:290px; padding:18px; border-right:1px solid var(--line); position:sticky; top:0; max-height:100vh; overflow:auto; }
nav a { display:block; padding:7px 9px; color:var(--fg); text-decoration:none; border-radius:6px; font-size:13px; }
nav a:hover { background:#eef1f5; }
nav .nid { color:var(--dim); font-size:11px; display:block; }
main { flex:1; padding:24px 30px 80px; max-width:1100px; }
.node { border:1px solid var(--line); border-radius:10px; background:var(--panel); padding:20px 22px; margin-bottom:22px; }
.node h2 { margin:0 0 4px; font-size:17px; }
.node .id { color:var(--dim); font-size:12px; margin-bottom:12px; }
.l0 { font-size:14.5px; color:#27303f; margin:10px 0 16px; border-left:3px solid var(--accent); padding-left:12px; }
details { border-top:1px solid var(--line); padding:8px 0; }
summary { cursor:pointer; list-style:none; }
summary::-webkit-details-marker { display:none; }
summary:before { content:"+"; color:var(--dim); display:inline-block; width:16px; }
details[open] summary:before { content:"-"; }
pre { background:#fbfcfd; border:1px solid var(--line); border-radius:6px; padding:10px 12px; overflow:auto; font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace; color:#3a4453; }
.badge { display:inline-block; padding:2px 7px; border-radius:999px; font-size:11px; margin-left:6px; vertical-align:1px; }
.stale { background:#fdf3e3; color:var(--warn); }
.clean { background:#eaf7ee; color:var(--ok); }
.surface { border-left:2px solid var(--warn); padding:4px 0 4px 10px; margin:8px 0; }
.surface .k { color:var(--dim); font-size:12px; }
.inv { border-left:2px solid var(--bad); padding:4px 0 4px 10px; margin:8px 0; }
.inv .src { color:var(--dim); font-size:11.5px; }
code { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12.5px; }
.files { color:var(--dim); font-size:12px; }
"""


def read_excerpt(repo: Path, anchor: str, pad: int = 3, cap: int = 40) -> str:
    path, start, end = parse_anchor(anchor)
    target = anchor_target(repo, path)
    if start is None or target is None or not target.is_file():
        return ""
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    low = max(1, start - pad)
    high_wanted = min(len(lines), (end or start) + pad)
    high = min(high_wanted, low + cap - 1)
    body = "\n".join(f"{number:>4}  {lines[number - 1]}" for number in range(low, high + 1))
    if high < high_wanted:
        body += "\n   ... (truncated, open the file for the rest)"
    return body


def anchor_payload(repo: Path, anchor: str, pad: int = 5, cap: int = 30) -> dict:
    """One anchor's location and a bounded excerpt, as data for the pane.

    A missing file or a range past EOF is an answer about the model, not a
    route failure: `exists`/`error` let the pane show the broken anchor in
    place instead of a generic request error.
    """
    text = str(anchor or "").strip()
    payload: dict = {
        "anchor": text, "path": None, "exists": False,
        "start": None, "end": None, "total_lines": 0,
        "low": 0, "high": 0, "lines": [], "error": None,
    }
    try:
        path, start, end = parse_anchor(text)
    except AriError as exc:
        payload["error"] = str(exc)
        return payload
    payload["path"] = path
    target = anchor_target(repo, path)
    if target is None:
        payload["error"] = f"anchor escapes the repository: {path}"
        return payload
    if not target.is_file():
        payload["error"] = f"missing file {path}"
        return payload
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    payload["exists"] = True
    payload["total_lines"] = len(lines)
    payload["start"] = start
    payload["end"] = end
    problem = check_anchor(repo, text)
    if problem:
        payload["error"] = problem
        return payload
    if start is None:
        low, high = 1, min(len(lines), cap)
    else:
        low = max(1, start - pad)
        high_wanted = min(len(lines), (end or start) + pad)
        high = min(high_wanted, low + cap - 1)
    payload["low"] = low
    payload["high"] = high
    payload["lines"] = [
        {"number": number, "text": lines[number - 1], "hit": start is not None and (end or start) >= number >= start}
        for number in range(low, high + 1)
    ]
    return payload


def anchor_payload_at_revision(
    repo: Path,
    anchor: str,
    revision: str | None,
    pad: int = 5,
    cap: int = 30,
) -> dict:
    """Read an anchor excerpt from the worktree (`revision=None`) or from a specific Git commit.

    For a past report (`revision` set), never silently substitute today's worktree
    code when the recorded commit or file is unavailable.
    """
    if revision is None:
        return anchor_payload(repo, anchor, pad=pad, cap=cap)
    text = str(anchor or "").strip()
    payload: dict = {
        "anchor": text, "path": None, "exists": False,
        "start": None, "end": None, "total_lines": 0,
        "low": 0, "high": 0, "lines": [], "error": None,
    }
    try:
        path, start, end = parse_anchor(text)
    except AriError as exc:
        payload["error"] = str(exc)
        return payload
    payload["path"] = path
    if anchor_target(repo, path) is None:
        payload["error"] = f"anchor escapes the repository: {path}"
        return payload
    resolved = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
    if not resolved or not resolved.strip():
        payload["error"] = f"recorded revision {revision} is unavailable in this repository"
        return payload
    proc = subprocess.run(
        ["git", "show", f"{resolved.strip()}:{path}"],
        cwd=repo, capture_output=True, text=True, errors="replace", check=False,
    )
    if proc.returncode != 0:
        payload["error"] = f"{path} is unavailable at recorded revision {revision}"
        return payload
    lines = proc.stdout.splitlines()
    payload["exists"] = True
    payload["total_lines"] = len(lines)
    payload["start"] = start
    payload["end"] = end
    if start is not None and (start < 1 or start > len(lines)):
        payload["error"] = f"{path}:{start} is past EOF ({len(lines)} lines) at {revision}"
        return payload
    if start is None:
        low, high = 1, min(len(lines), cap)
    else:
        low = max(1, start - pad)
        high_wanted = min(len(lines), (end or start) + pad)
        high = min(high_wanted, low + cap - 1)
    payload["low"] = low
    payload["high"] = high
    payload["lines"] = [
        {"number": number, "text": lines[number - 1], "hit": start is not None and (end or start) >= number >= start}
        for number in range(low, high + 1)
    ]
    return payload


def collect_snapshot_anchors(model_data: dict, impacts: list[dict]) -> list[str]:
    """Collect only the anchors needed for the selected review snapshot."""
    anchors: list[str] = []
    seen: set[str] = set()

    def add(value: object) -> None:
        if isinstance(value, str):
            text = value.strip()
            if text and text not in seen:
                seen.add(text)
                anchors.append(text)

    touched_nodes: set[str] = set()
    for impact in impacts:
        evidence = impact.get("evidence") or {}
        for preview in (evidence.get("previews") or {}).values():
            add(preview.get("anchor"))
            add(preview.get("edit"))
        for rows in (evidence.get("wording") or {}).values():
            for row in rows:
                add(row.get("anchor"))
                for use in row.get("uses") or []:
                    add(use)
        for path, entry in (evidence.get("files") or {}).items():
            ranges = entry.get("ranges") or []
            for start, end in ranges:
                from_line = start
                while from_line <= end:
                    to_line = min(from_line + 19, end)
                    add(f"{path}:{from_line}-{to_line}")
                    from_line += 20
            status = (impact.get("files") or {}).get(path, {}).get("status")
            if not ranges and status != "deleted":
                add(path)
            for ctx in entry.get("context") or []:
                add(ctx.get("anchor"))
        for behavior in impact.get("behaviors") or []:
            if behavior.get("id"):
                touched_nodes.add(str(behavior["id"]))
            for reason in behavior.get("reasons") or []:
                add(reason.get("anchor"))
            for item in behavior.get("reread") or []:
                add(item.get("anchor"))
        for surface in impact.get("surfaces") or []:
            add(surface.get("file"))
        for finding in impact.get("findings_near") or []:
            add(finding.get("anchor"))

    for finding in model_data.get("findings") or []:
        if finding.get("status") in ("open", "confirmed"):
            add(finding.get("anchor"))

    for node in model_data.get("nodes") or []:
        if node.get("id") not in touched_nodes:
            continue
        for claim in node.get("l1") or []:
            add(claim.get("anchor"))
        for inv in node.get("invariants") or []:
            add(inv.get("anchor"))
            for a in inv.get("anchors") or []:
                add(a)
        for fm in node.get("failure_modes") or []:
            add(fm.get("anchor"))
            for a in fm.get("anchors") or []:
                add(a)

    return anchors


def safe_json_for_html(obj: object) -> str:
    """Serialize JSON so hostile repository text can never break out of <script>."""
    raw = json.dumps(obj, ensure_ascii=False, default=str)
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def snapshot_command(repo: Path, model: Model, args: argparse.Namespace) -> int:
    """Generate a self-contained, read-only offline HTML review page."""
    import html as html_mod
    from datetime import datetime, timezone

    viewer_path = Path(__file__).resolve().parent / "viewer.js"
    if not viewer_path.is_file():
        fail(f"standalone viewer bundle not found at {viewer_path}; run `node scripts/build-standalone.mjs`")
    viewer_js = viewer_path.read_text(encoding="utf-8").replace("</script", "<\\/script")

    report_id = getattr(args, "report", None)
    demo_mode = bool(getattr(args, "demo", False))
    captured_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    health = verify_model(repo, model)
    selection = select_report(repo, model.reports, report_id)
    model_data = model_payload(model, selection)
    # Strip machine-specific absolute repo path from standalone output.
    model_data["repo"] = repo.name

    task_changes: dict | None = None
    excerpt_revision: str | None = None
    selected_report_id: str | None = None

    if report_id:
        selected = selection.get("report")
        if not isinstance(selected, dict):
            fail(f"no report with id {report_id}")
        selected_report_id = str(selected["id"])
        recorded_rev = str(selected.get("head") or selected.get("base") or "").strip() or None
        excerpt_revision = recorded_rev or "__unrecorded__"
        revision_label = f"{selected_report_id} · {recorded_rev or 'unrecorded'}"
        refresh_command = f"ariadne --repo . snapshot --report {selected_report_id}"
        mode = "report"
        try:
            change, context = resolve_scope(repo, model, "task", selected_report_id, None)
            review_change = task_review_change(repo, model, change, selected)
            impact = compute_impact(repo, model, change, selected, review_change=review_change)
            impact["scope"] = context["scope"]
            impact["report"] = selected_report_id
            impact["task_range"] = report_spec(selected)
        except AriError as exc:
            impact = {
                "runtime": RUNTIME_VERSION,
                "schema": model.schema,
                "complete": False,
                "spec": report_spec(selected) or "",
                "kind": "range",
                "base": str(selected.get("base") or ""),
                "changed": 0,
                "files": {},
                "behaviors": [],
                "surfaces": [],
                "missing_surfaces": [],
                "gaps": [],
                "unmodeled": [],
                "findings_near": [],
                "scope": "task",
                "report": selected_report_id,
                "error": str(exc),
            }
        task_changes = impact
        impacts_for_excerpts = [impact]
    else:
        mode = "worktree"
        change, context = resolve_scope(repo, model, "worktree", None, None)
        selected = (context.get("report") or {}).get("report")
        selected_report_id = str(selected["id"]) if isinstance(selected, dict) and selected.get("id") else None
        review_change = task_review_change(repo, model, change, selected)
        impact = compute_impact(repo, model, change, selected, review_change=review_change)
        impact["scope"] = "worktree"
        impact["report"] = selected_report_id
        impact["task_range"] = report_spec(selected) if isinstance(selected, dict) else None
        impact["evidence"] = worktree_evidence(repo, model, change, impact)
        head = git_ok(repo, "rev-parse", "--short", "HEAD")
        revision_label = f"HEAD {head.strip()}" if head and head.strip() else "unborn"
        refresh_command = "ariadne --repo . snapshot"
        impacts_for_excerpts = [impact]
        if demo_mode and isinstance(selected, dict) and report_spec(selected):
            try:
                t_change, t_ctx = resolve_scope(repo, model, "task", selected_report_id, None)
                t_rev = task_review_change(repo, model, t_change, selected)
                task_changes = compute_impact(repo, model, t_change, selected, review_change=t_rev)
                task_changes["scope"] = t_ctx["scope"]
                task_changes["report"] = selected_report_id
                task_changes["task_range"] = report_spec(selected)
                impacts_for_excerpts.append(task_changes)
            except AriError:
                task_changes = None

    anchors = collect_snapshot_anchors(model_data, impacts_for_excerpts)
    excerpts: dict[str, dict] = {}
    for anchor in anchors:
        if excerpt_revision == "__unrecorded__":
            excerpts[anchor] = {
                "anchor": anchor, "path": parse_anchor(anchor)[0], "exists": False,
                "start": None, "end": None, "total_lines": 0, "low": 0, "high": 0, "lines": [],
                "error": "report has no recorded revision; refusing to substitute current worktree code",
            }
        else:
            excerpts[anchor] = anchor_payload_at_revision(repo, anchor, excerpt_revision)

    snapshot_payload = {
        "runtime": RUNTIME_VERSION,
        "schema": model.schema,
        "mode": mode,
        "demo": demo_mode,
        "revision": revision_label,
        "captured_at": captured_at,
        "refresh_command": refresh_command,
        "selected_report": selected_report_id,
        "model": model_data,
        "health": health,
        "changes": impact,
        "task_changes": task_changes,
        "excerpts": excerpts,
    }

    title = html_mod.escape(f"Ariadne · {model.config.get('title') or repo.name}")
    html_doc = (
        "<!doctype html>\n"
        "<html lang=\"en\">\n"
        "<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<meta http-equiv=\"Content-Security-Policy\" "
        "content=\"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none';\">\n"
        f"<title>{title}</title>\n"
        "</head>\n"
        "<body style=\"margin:0;background:#ffffff;\">\n"
        "<div id=\"ariadne-root\"></div>\n"
        f"<script id=\"ariadne-snapshot\" type=\"application/json\">{safe_json_for_html(snapshot_payload)}</script>\n"
        f"<script>{viewer_js}</script>\n"
        "</body>\n"
        "</html>\n"
    )

    if getattr(args, "out", None):
        out_path = Path(args.out).resolve()
    else:
        default_name = f"ariadne-report-{selected_report_id}.html" if selected_report_id and mode == "report" else "ariadne-review.html"
        git_out = git_ok(repo, "rev-parse", "--git-path", default_name)
        if git_out and git_out.strip():
            candidate = Path(git_out.strip())
            out_path = candidate if candidate.is_absolute() else (repo / candidate).resolve()
        else:
            out_path = Path(tempfile.gettempdir()) / default_name
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(out_path, html_doc)

    result = {
        "runtime": RUNTIME_VERSION,
        "path": str(out_path),
        "mode": mode,
        "revision": revision_label,
        "captured_at": captured_at,
        "refresh_command": refresh_command,
        "excerpts": len(excerpts),
    }
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
    else:
        print(f"snapshot written: {out_path}")
        print(f"revision: {revision_label}")
        print(f"captured: {captured_at}")
        print(f"excerpts: {len(excerpts)}")
        print(f"refresh:  {refresh_command}")
    return 0


# -------------------------------------------------------------- anchor writes


def _yaml_scalar_content(lines: list[str]) -> set[int]:
    """Line indices that are content of a `key: >` or `key: |` block scalar.

    A surgical `anchor:`/`symbol:` edit must never touch prose that merely
    looks like a key line inside a block scalar. The boundary is the column
    of the KEY, after an optional `- ` prefix: for the dominant
    `  - claim: >-` shape the sibling `    anchor:` sits at the key column
    and is not content (C-147/C-151/C-192/C-202 — the dash column masked
    every anchor after a folded claim, so `--apply` wrote nothing). A bare
    `- >` list item has no key; its content sits deeper than the dash.
    """
    masked: set[int] = set()
    scalar_indent: int | None = None
    opener = re.compile(
        r"^(?P<lead>\s*(?:-\s+)?)(?P<key>[A-Za-z0-9_.-]+\s*:\s*)?[>|][-+0-9]*\s*(?:#.*)?$"
    )
    for index, line in enumerate(lines):
        stripped = line.strip()
        if scalar_indent is not None:
            if not stripped or line_indent(line) > scalar_indent:
                masked.add(index)
                continue
            scalar_indent = None
        match = opener.match(line)
        if match is None:
            continue
        if match.group("key"):
            scalar_indent = len(match.group("lead"))  # the key's own column
        elif "-" in match.group("lead"):
            scalar_indent = line_indent(line)  # `- >`: content deeper than the dash
    return masked


def _anchor_scalar_re(anchor: str) -> re.Pattern:
    r"""A line `[`- `]anchor: <a>` (optionally quoted) whose whole scalar is `anchor`.

    `anchors:` lists never match: the `s` breaks the `anchor\s*:` prefix, and
    the tail requires the scalar to end at whitespace or a comment. The
    optional `- ` covers the inline list-item form `- anchor: x`.
    """
    return re.compile(
        r"^(?P<head>\s*(?:-\s+)?anchor\s*:\s*)(?P<q>['\"]?)"
        + re.escape(anchor)
        + r"(?P=q)(?P<tail>\s*(?:#.*)?)$"
    )


def rewrite_anchor_values(
    lines: list[str], old: str, new: str, masked: set[int] | None = None
) -> int:
    """Rewrite every exact `anchor: <old>` scalar to `<new>`, keeping its style."""
    if masked is None:
        masked = _yaml_scalar_content(lines)
    pattern = _anchor_scalar_re(old)
    count = 0
    for index, line in enumerate(lines):
        if index in masked:
            continue
        match = pattern.match(line)
        if match is None:
            continue
        quote = match.group("q")
        lines[index] = f"{match.group('head')}{quote}{new}{quote}{match.group('tail')}"
        count += 1
    return count


def rewrite_anchor_list_values(
    lines: list[str], old: str, new: str, masked: set[int] | None = None
) -> int:
    """Rewrite a bare `- <old>` scalar that sits inside an `anchors:` block.

    `rewrite_anchor_values` handles `anchor:` scalars; the plural form stores
    each range as a list item. The rewrite is scoped to the block, so a
    `files:` entry that happens to spell the same text cannot move.
    """
    if masked is None:
        masked = _yaml_scalar_content(lines)
    key_re = re.compile(r"^(?P<indent>\s*)anchors\s*:\s*(?:#.*)?$")
    item_re = re.compile(
        r"^(?P<head>\s*-\s*)(?P<q>['\"]?)"
        + re.escape(old)
        + r"(?P=q)(?P<tail>\s*(?:#.*)?)$"
    )
    count = 0
    anchors_indent: int | None = None
    for index, line in enumerate(lines):
        if index in masked:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = key_re.match(line)
        if key is not None:
            anchors_indent = len(key.group("indent"))
            continue
        indent = len(line) - len(line.lstrip())
        # The block ends at a sibling key, or at a list item shallower than
        # the key (the next `- claim:` of the enclosing l1 list).
        if anchors_indent is not None and (
            indent < anchors_indent
            or (not stripped.startswith("-") and indent <= anchors_indent)
        ):
            anchors_indent = None
        if anchors_indent is None:
            continue
        match = item_re.match(line)
        if match is None:
            continue
        quote = match.group("q")
        lines[index] = f"{match.group('head')}{quote}{new}{quote}{match.group('tail')}"
        count += 1
    return count


def insert_symbol_lines(
    lines: list[str], anchor: str, name: str, masked: set[int] | None = None
) -> int:
    """Insert `symbol: <name>` under each `anchor: <a>` line that lacks one.

    An `anchor:` line already followed by a `symbol:` line is left alone, so a
    second run is a no-op. For the `- anchor:` inline list form the symbol is
    indented to the anchor's column so it joins the same mapping.
    """
    if masked is None:
        masked = _yaml_scalar_content(lines)
    pattern = _anchor_scalar_re(anchor)
    positions: list[tuple[int, int]] = []
    for index, line in enumerate(lines):
        if index in masked or pattern.match(line) is None:
            continue
        following = next(
            (lines[probe] for probe in range(index + 1, len(lines)) if lines[probe].strip()),
            None,
        )
        if following is not None and re.match(r"\s*symbol\s*:", following):
            continue
        positions.append((index, line.index("anchor")))
    for index, indent in reversed(positions):
        lines.insert(index + 1, f"{' ' * indent}symbol: {name}")
    return len(positions)


def _node_file_dirty(repo: Path, model: Model, node: dict) -> bool:
    """Uncommitted changes in the node file: something the runtime did not write."""
    try:
        rel = node_source(model, node).resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return True
    return bool((git_ok(repo, "status", "--porcelain", "-z", "--", rel) or "").strip())


DIRTY_NODE_REASON = "node file has uncommitted changes; commit them or pass --force"


def _dirty_anchor_guard(repo: Path, model: Model, node: dict):
    """anchor -> refusal reason or None: the per-anchor dirty check (C-200/C-207).

    A dirty node file no longer refuses every repair: an agent mid-task edits
    other parts of the node it is reconciling. An anchor whose string is
    unchanged in the node as committed at HEAD names committed content, so
    remeasuring it from the base is as safe as on a clean file; one absent at
    HEAD was hand-edited or added, and the base measurement would misread it.
    An untracked or unreadable node file keeps the whole-file refusal.
    """
    if not _node_file_dirty(repo, model, node):
        return lambda _anchor: None
    try:
        rel = node_source(model, node).resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return lambda _anchor: DIRTY_NODE_REASON
    if git_ok(repo, "ls-files", "--error-unmatch", "--", rel) is None:
        return lambda _anchor: DIRTY_NODE_REASON  # untracked: no HEAD shape to compare
    committed = git_ok(repo, "show", f"HEAD:{rel}")
    try:
        import yaml

        parsed = yaml.safe_load(committed) if committed is not None else None
        at_head = Counter(item["anchor"] for item in node_evidence(parsed)) if isinstance(parsed, dict) else None
        current = Counter(item["anchor"] for item in node_evidence(node))
    except Exception:
        at_head = None
    if at_head is None:
        return lambda _anchor: DIRTY_NODE_REASON

    def guard(anchor: str) -> str | None:
        # A multiset, not membership: editing a second claim onto the same
        # range makes one of the duplicates new even though the string was
        # already present at HEAD. When copies are indistinguishable, refuse
        # conservatively; --force is the named escape.
        if current[anchor] <= at_head[anchor]:
            return None
        return (
            "the anchor is not in the node file at HEAD (hand-edited or new); "
            "commit the node or pass --force"
        )

    return guard


def _edit_node_file(path: Path, transform) -> str | None:
    """Apply a line edit to a node file: re-parse, then atomically replace.

    Returns a refusal reason, or None when the file was written. The EOL style
    is detected from the original bytes so CRLF files stay CRLF (C-065/C-072).
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return f"cannot read {path}: {exc}"
    # read_bytes, not read_text: text mode folds CRLF into LF and the EOL
    # detection below would always land on LF (C-065/C-072).
    eol = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8", "replace").splitlines()
    changed = transform(lines)
    if not changed:
        return "no `anchor:` scalar line matched the value to change; edit it by hand"
    text = eol.join(lines) + eol
    try:
        import yaml

        loader = strict_loader(yaml)(text)
        loader.source = str(path)
        try:
            loader.get_single_data()
        finally:
            loader.dispose()
    except Exception:
        return "the edit would produce invalid YAML; fix the file by hand"
    write_text_atomic(path, text)
    return None


def pending_stamp_current(repo: Path, node: dict, cache: dict[str, bool]) -> bool:
    """Whether the node carries a pending stamp whose digest still matches.

    A current pending stamp is an attestation that this node's covered content
    — anchors included — was verified against this exact worktree, by a human
    `stamp --pending` or by `anchor --fix`. Generated_at-based drift
    measurement would only repeat (or contradict) that attestation.
    """
    node_id = node["id"]
    if node_id not in cache:
        cache[node_id] = (
            node.get("stamp") == "pending"
            and isinstance(node.get("stamp_digest"), str)
            and node_content_digest(repo, node) == node["stamp_digest"]
        )
    return cache[node_id]


def anchor_repairs_for_node(repo: Path, node: dict) -> tuple[list[dict], list[dict]]:
    """(repairs, refusals): a node's drifted symbol anchors, unique-only.

    `failed` items (a missing or ambiguous symbol) are attempted too: the
    repair's content search can still land uniquely inside one of several
    same-named spans, and a refusal there costs nothing but a line of output.
    """
    repairs: list[dict] = []
    refusals: list[dict] = []
    shown: dict[tuple[str, str], list[str] | None] = {}
    pending_ok: dict[str, bool] = {}

    def show_lines(sha: str, path: str) -> list[str] | None:
        key = (sha, path)
        if key not in shown:
            text = git_ok(repo, "show", f"{sha}:{path}")
            shown[key] = text.splitlines() if text is not None else None
        return shown[key]

    for item in node_evidence(node):
        state = symbol_anchor_state(repo, item)
        status = state["status"]
        if status in {"absent", "ignored"}:
            continue
        if status == "ok" and pending_stamp_current(repo, node, pending_ok):
            continue  # verified against this worktree; drifted/failed still show
        repair = anchor_repair(repo, node, item, show_lines=show_lines)
        if status == "ok" and (repair.get("in_place") or repair.get("unmeasurable")):
            continue  # verified in place, or history cannot be measured
        entry = {
            "kind": item["kind"], "anchor": item["anchor"],
            "symbol": state["symbol"], "text": item["text"][:80],
        }
        if item.get("owner"):
            refusals.append({**entry, "reason": "source: owner entries are never rewritten", "cause": "owner"})
            continue
        if repair.get("error"):
            # C-193: the repair itself classifies the refusal; the same-anchor
            # edge has no content to move, so it is edited-range human work.
            refusals.append({
                **entry, "reason": repair["error"],
                "cause": repair.get("cause", "edited-in-range"),
            })
            continue
        repairs.append({**entry, "to": repair["to"], "start": repair["start"], "end": repair["end"]})
    return repairs, refusals


APPLY_FAILURE_CAUSES = {"write-failed", "dirty-node"}


def _rewrite_anchors_in_lines(lines: list[str], mapping: dict[str, str], *, lists: bool) -> dict[str, int]:
    """Rewrite every `old -> new` of `mapping` at once; lines changed per old.

    Two passes through unique placeholders, so a chain (`:5-5 -> :8-8` next to
    `:8-8 -> :11-11`, the usual shape after an insertion) cannot rewrite the
    first anchor twice. The mask is computed once: placeholders change no
    block-scalar structure.
    """
    masked = _yaml_scalar_content(lines)
    hits: dict[str, int] = {}
    for index, old in enumerate(mapping):
        token = f"\x00ariadne-{index}\x00"
        hits[old] = rewrite_anchor_values(lines, old, token, masked) + (
            rewrite_anchor_list_values(lines, old, token, masked) if lists else 0
        )
    for index, new in enumerate(mapping.values()):
        token = f"\x00ariadne-{index}\x00"
        rewrite_anchor_values(lines, token, new, masked)
        if lists:
            rewrite_anchor_list_values(lines, token, new, masked)
    return hits


def _apply_anchor_repairs(
    repo: Path, model: Model, per_node: list[tuple[dict, list[dict]]], *,
    apply: bool, force: bool, lists: bool, conflict: str,
) -> dict:
    """The `--fix`/`--remap` write path: guard, de-conflict, write, stamp.

    Honest by construction (C-202): a repair is reported done only when its
    own anchor line landed in a file that was written. A file whose write was
    refused, or an anchor no line matched, turns each affected repair into a
    `write-failed` refusal naming the file. The dirty check is per anchor
    (C-200/C-207, see `_dirty_anchor_guard`).
    """
    refusals: list[dict] = []
    wanted: dict[Path, dict[str, set[str]]] = {}
    entries: list[tuple[dict, Path, dict]] = []
    for node, repairs in per_node:
        if not repairs:
            continue
        path = node_source(model, node)
        guard = (lambda _anchor: None) if force else _dirty_anchor_guard(repo, model, node)
        for repair in repairs:
            reason = guard(repair["anchor"])
            if reason:
                refusals.append({**repair, "node": node["id"], "reason": reason, "cause": "dirty-node"})
                continue
            wanted.setdefault(path, {}).setdefault(repair["anchor"], set()).add(repair["to"])
            entries.append((node, path, repair))
    planned: dict[Path, list[tuple[dict, dict]]] = {}
    for node, path, repair in entries:
        if len(wanted[path][repair["anchor"]]) > 1:
            refusals.append({**repair, "node": node["id"], "reason": conflict, "cause": "ambiguous"})
            continue
        planned.setdefault(path, []).append((node, {**repair, "node": node["id"]}))
    done: list[dict] = []
    written: list[str] = []
    stamped: list[str] = []
    for path, items in planned.items():
        if not apply:
            done.extend(repair for _node, repair in items)
            continue
        mapping = {repair["anchor"]: repair["to"] for _node, repair in items}
        hits: dict[str, int] = {}

        def transform(lines: list[str], mapping: dict = mapping, hits: dict = hits) -> int:
            hits.update(_rewrite_anchors_in_lines(lines, mapping, lists=lists))
            return sum(hits.values())

        problem = _edit_node_file(path, transform)
        landed_nodes: list[dict] = []
        for node, repair in items:
            if problem is None and hits.get(repair["anchor"]):
                done.append(repair)
                if node not in landed_nodes:
                    landed_nodes.append(node)
                continue
            reason = problem or "no `anchor:` line matched this value; edit it by hand"
            refusals.append({
                **repair, "reason": f"{display_path(path, repo)}: {reason}", "cause": "write-failed",
            })
        if problem is not None:
            continue
        written.append(str(path))
        # The rewrite re-anchored the node against this worktree: attest it
        # with a pending stamp so generated_at-based drift checks do not
        # re-measure an anchor that no longer names generated_at lines.
        # The stamp covers only items that repaired: verify and --fix keep
        # measuring drifted/failed anchors on a pending node, so a refusal
        # can never be hidden by the stamp. Nodes with nothing rewritten
        # get no stamp — their anchors still name generated_at lines.
        for node in landed_nodes:
            digest = node_content_digest(repo, node)
            try:
                write_node_stamp(model, node, generated_at=None, pending=True, digest=digest)
            except AriError as exc:
                refusals.append({
                    "node": node["id"], "file": str(path), "anchor": "",
                    "reason": f"pending stamp failed: {exc}", "cause": "write-failed",
                })
                continue
            node["stamp"] = "pending"
            node["stamp_digest"] = digest
            stamped.append(node["id"])
    return {"repairs": done, "refusals": refusals, "written": written, "stamped": stamped}


def _print_refusal(refusal: dict) -> None:
    where = refusal.get("node") or refusal.get("file") or "?"
    tag = f" [{refusal['cause']}]" if refusal.get("cause") else ""
    print(f"  refused {where}: {refusal.get('anchor', '')} ({refusal['reason']}){tag}")


def _apply_exit(apply: bool, refusals: list[dict]) -> int:
    """1 when --apply left a found repair unwritten (C-202), like `stamp`'s
    partial failure; content refusals (edited, owner, stale) are diagnostics
    the preview prints too, so they keep exit 0."""
    return 1 if apply and any(r.get("cause") in APPLY_FAILURE_CAUSES for r in refusals) else 0


def _moved_claims(repairs: list[dict]) -> list[dict]:
    """The statements whose anchor a write just relocated (C-145).

    Content-verified relocation proves the cited lines moved, not that the
    words over them still hold: the move is exactly when a claim's text goes
    stale invisibly, so each one is named for a re-read before the stamp.
    """
    return [
        {"node": repair["node"], "kind": repair.get("kind", ""), "anchor": repair["to"],
         "text": repair.get("text", "")}
        for repair in repairs
    ]


def _print_moved_claims(moved: list[dict]) -> None:
    for entry in moved:
        print(f"  advisory: re-read before stamping: {entry['node']} {entry['kind']} "
              f"({entry['anchor']}): {entry['text']}")
    if moved:
        print(f"{len(moved)} moved anchor(s): the lines moved verbatim, but the claim "
              "text over them was not re-verified")


def anchor_fix(repo: Path, model: Model, nodes: list[dict], *, apply: bool, force: bool, as_json: bool) -> int:
    """Rewrite drifted `symbol:` anchors that resolve to one unique span.

    Preview by default; --apply writes. Only the `anchor:` scalar lines change,
    so comments and block styles survive, and every write is re-parsed before
    it lands. `source: owner` items and ambiguous symbols are refused, and an
    anchor hand-edited in an uncommitted node file is left alone unless
    --force. Exit 1 when --apply leaves a found repair unwritten.
    """
    refusals: list[dict] = []
    per_node: list[tuple[dict, list[dict]]] = []
    for node in nodes:
        repairs, node_refusals = anchor_repairs_for_node(repo, node)
        for refusal in node_refusals:
            refusals.append({**refusal, "node": node["id"]})
        per_node.append((node, repairs))
    result = _apply_anchor_repairs(
        repo, model, per_node, apply=apply, force=force, lists=False,
        conflict="the same anchor resolves to different repairs; re-anchor by hand",
    )
    repairs_out = result["repairs"]
    refusals += result["refusals"]
    written, stamped = result["written"], result["stamped"]
    reread = _moved_claims(repairs_out) if apply else []

    payload = {
        "applied": apply, "repairs": repairs_out, "refusals": refusals,
        "written": written, "stamped_pending": stamped, "reread": reread,
    }
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        verb = "rewrote" if apply else "would rewrite"
        for repair in repairs_out:
            print(f"  {verb} {repair['node']}: {repair['anchor']} -> {repair['to']} (symbol {repair['symbol']})")
        for refusal in refusals:
            _print_refusal(refusal)
        for path in written:
            print(f"  wrote {display_path(Path(path), repo)}")
        for node_id in stamped:
            print(f"  stamped {node_id} pending; run `ariadne stamp {node_id}` after the commit")
        _print_moved_claims(reread)
        if not repairs_out and not refusals:
            # C-131: a bare "nothing to repair" is silent about the fallback
            # path when the model's anchors are all bare line ranges, which no
            # repair pass can re-match. Count the coverage so the agent can
            # see why the tool found nothing and what to do next.
            total = sum(len(node_anchors(node)) for node in nodes)
            with_symbol = sum(
                1
                for node in nodes
                for item in node_evidence(node)
                if item.get("symbol")
            )
            if total and not with_symbol:
                print(
                    "no drifted symbol anchors; all "
                    f"{total} anchor(s) are bare line ranges — run `anchor --remap` "
                    "to shift them to their moved content, or `anchor --suggest-symbols` "
                    "to make them repairable by name"
                )
            elif with_symbol < total:
                print(
                    f"no drifted symbol anchors; {total - with_symbol}/{total} anchor(s) "
                    "carry no `symbol:` key — run `anchor --remap` for the moved ones "
                    "or `anchor --suggest-symbols` to make them name-repairable"
                )
            else:
                print("no drifted symbol anchors")
        elif not apply and repairs_out:
            print(f"pass --apply to write {len(repairs_out)} rewrite(s)")
    return _apply_exit(apply, refusals)


def remap_anchor_in_lines(
    old_lines: list[str], new_lines: list[str], start: int, end: int
) -> dict:
    """Where did the block `old_lines[start-1:end]` land in `new_lines`?

    Content-verified remapping (C-141): the cited block is located verbatim in
    the worktree file — never hunk math, so a range already corrected by hand
    is found in place and an edited block refuses instead of guessing. A
    repair is returned only on exactly one landing spot.
    """
    if start is None or end is None or start < 1 or end > len(old_lines) or end < start:
        return {
            "error": "the anchor's range is out of bounds at the base revision",
            "cause": "stale-at-base",
        }
    tracked = old_lines[start - 1:end]
    length = len(tracked)
    # In place first: when the worktree already holds the cited block at the
    # anchor's position, other occurrences elsewhere in the file do not make
    # the anchor ambiguous — it never needed a move.
    if new_lines[start - 1:start - 1 + length] == tracked:
        return {"start": start, "end": start - 1 + length, "how": "in-place"}
    hits = [
        index
        for index in range(0, len(new_lines) - length + 1)
        if new_lines[index:index + length] == tracked
    ]
    if not hits:
        refusal = {
            "error": "the cited lines are gone or edited; re-anchor by hand",
            "cause": "edited-in-range",
        }
        closest = closest_block_in_lines(tracked, new_lines)
        if closest is not None:
            refusal["closest"] = closest
        return refusal
    if len(hits) > 1:
        return {"error": f"the cited block occurs {len(hits)} times; ambiguous", "cause": "ambiguous"}
    return {"start": hits[0] + 1, "end": hits[0] + length, "how": "content"}


def closest_block_in_lines(tracked: list[str], new_lines: list[str]) -> dict | None:
    """The best partial landing spot for an edited block, as a hint (C-152).

    The longest verbatim run of `tracked` in `new_lines` pins the candidate;
    the window around it (one block length either side, so an insertion inside
    the range still fits) is aligned line-by-line and the span of matched lines
    is the hint. Under half the block verbatim is noise, not a hint. Never
    applied: an edited block is still human work.
    """
    import difflib

    length = len(tracked)
    if not length or not new_lines:
        return None
    matcher = difflib.SequenceMatcher(None, tracked, new_lines, autojunk=False)
    pin = matcher.find_longest_match(0, length, 0, len(new_lines))
    if pin.size == 0:
        return None
    low = max(0, pin.b - pin.a - length)
    high = min(len(new_lines), pin.b - pin.a + 2 * length)
    blocks = [
        block
        for block in difflib.SequenceMatcher(
            None, tracked, new_lines[low:high], autojunk=False
        ).get_matching_blocks()
        if block.size
    ]
    verbatim = sum(block.size for block in blocks)
    if not blocks or verbatim * 2 < length:
        return None
    return {
        "start": low + blocks[0].b + 1,
        "end": low + blocks[-1].b + blocks[-1].size,
        "verbatim": verbatim,
        "of": length,
    }


def _head_anchor_map(repo: Path, model: Model, node: dict) -> dict[tuple[str, str, str], str]:
    """Map unique `(kind, text, path)` items to their anchor as committed at HEAD (C-217)."""
    try:
        rel = node_source(model, node).resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return {}
    committed = git_ok(repo, "show", f"HEAD:{rel}")
    if committed is None:
        return {}
    try:
        import yaml

        parsed = yaml.safe_load(committed)
    except Exception:
        return {}
    if not isinstance(parsed, dict):
        return {}
    counts: Counter = Counter()
    anchors: dict[tuple[str, str, str], str] = {}
    for item in node_evidence(parsed):
        try:
            path, start, _end = parse_anchor(item["anchor"])
        except AriError:
            continue
        if start is None:
            continue
        key = (str(item["kind"]), str(item["text"]), path)
        counts[key] += 1
        anchors[key] = item["anchor"]
    return {key: anchor for key, anchor in anchors.items() if counts[key] == 1}


def anchor_remaps_for_node(
    repo: Path,
    node: dict,
    *,
    rev: str | None = None,
    model: Model | None = None,
    from_head: bool = False,
) -> tuple[list[dict], list[dict], int]:
    """(repairs, refusals, symbol_count): a node's bare line anchors, remapped
    by locating their cited content in the worktree file.

    Anchors carrying `symbol:` are counted but left for `--fix`, whose
    symbol-constrained search lands them inside the right declaration; a
    file-wide search could put them in a same-named twin.

    With `from_head=True` (C-217), each item whose `(kind, text, path)` matches
    a unique item in the node's committed `HEAD` file measures its original
    block from `HEAD`'s anchor range at `generated_at` and rewrites the
    worktree's current anchor to where that block sits now — handling mid-task
    pivots where pass 1 already remapped the working-copy node.
    """
    repairs: list[dict] = []
    refusals: list[dict] = []
    symbol_count = sum(1 for item in node_evidence(node) if item.get("symbol"))
    shown: dict[tuple[str, str], list[str] | None] = {}
    pending_ok: dict[str, bool] = {}

    # A pending stamp already attests this worktree's content: the anchors
    # were verified against it (an --apply run stamps pending), so there is
    # nothing to measure — and re-measuring would refuse every rewritten
    # range that now sits beyond the base file's end. An explicit --since or
    # --from-head overrides the stamp: the caller asked for a fresh pass.
    if rev is None and not from_head and pending_stamp_current(repo, node, pending_ok):
        return [], [], symbol_count

    head_anchors: dict[tuple[str, str, str], str] = {}
    worktree_key_counts: Counter = Counter()
    if from_head and model is not None:
        head_anchors = _head_anchor_map(repo, model, node)
        for item in node_evidence(node):
            try:
                path, start, _end = parse_anchor(item["anchor"])
            except AriError:
                continue
            if start is not None:
                worktree_key_counts[(str(item["kind"]), str(item["text"]), path)] += 1

    def show_lines(sha: str, path: str) -> list[str] | None:
        key = (sha, path)
        if key not in shown:
            text = git_ok(repo, "show", f"{sha}:{path}")
            shown[key] = text.splitlines() if text is not None else None
        return shown[key]

    base = (rev if rev is not None else str(node.get("generated_at") or "")).strip()
    if not base:
        return [], [{
            "kind": "node", "anchor": "", "text": "",
            "reason": "no generated_at or --since to measure the move from",
            "cause": "stale-at-base",
        }], symbol_count
    sha = git_ok(repo, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    if sha is None or not sha.strip():
        return [], [{
            "kind": "node", "anchor": "", "text": "",
            "reason": f"base {base} is not a commit in this repository",
            "cause": "stale-at-base",
        }], symbol_count
    sha = sha.strip()

    for item in node_evidence(node):
        if item.get("symbol"):
            continue  # symbol anchors are `--fix`'s job, not file-wide remap
        entry = {
            "kind": item["kind"], "anchor": item["anchor"], "text": item["text"][:80],
        }

        def refuse(
            reason: str, cause: str, entry: dict = entry, owner: bool = bool(item.get("owner")),
        ) -> dict:
            # C-193: every refusal carries its cause; an owner entry is the
            # owner's problem whatever else is wrong with it.
            refusal = {**entry, "reason": reason, "cause": cause}
            if owner:
                refusal.update(cause="owner", reason=f"source: owner entry, never rewritten; {reason}")
            refusals.append(refusal)
            return refusal

        try:
            path, start, end = parse_anchor(item["anchor"])
        except AriError:
            # No base range can even be read, so this sits in the base-side
            # bucket of the fixed C-193 vocabulary rather than inventing a
            # one-off machine cause.
            refuse("unparseable anchor", "stale-at-base")
            continue
        if start is None:
            continue  # a path-only reference does not drift on line moves
        measure_start, measure_end = start, end
        if from_head:
            item_key = (str(item["kind"]), str(item["text"]), path)
            head_anchor = head_anchors.get(item_key) if worktree_key_counts[item_key] == 1 else None
            if head_anchor is not None:
                _hp, h_start, h_end = parse_anchor(head_anchor)
                if h_start is not None:
                    measure_start, measure_end = h_start, h_end
        old_lines = show_lines(sha, path)
        if old_lines is None:
            refuse(f"{path} did not exist at {sha[:8]}", "stale-at-base")
            continue
        target = anchor_target(repo, path)
        if target is None or not target.is_file():
            refuse(f"{path} is gone from the worktree", "gone")
            continue
        new_lines = read_lines(target)
        result = remap_anchor_in_lines(
            old_lines, new_lines, measure_start, measure_end if measure_end is not None else measure_start
        )
        if "error" in result:
            closest = result.get("closest")
            if not closest:
                refuse(result["error"], result["cause"])
                continue
            # C-152: name the runner-up so the re-anchor is a confirm, not a hunt.
            to = f"{path}:{closest['start']}-{closest['end']}"
            refusal = refuse(
                f"edited; closest match at {to}, "
                f"{closest['verbatim']}/{closest['of']} lines verbatim; re-anchor by hand",
                result["cause"],
            )
            refusal["closest"] = {**closest, "to": to}
            continue
        if result["start"] == start and result["end"] == end:
            continue  # the cited block still sits where the anchor says
        if item.get("owner"):
            # Only an owner entry actually out of place is worth a line (C-193).
            refuse(f"would remap to {path}:{result['start']}-{result['end']}", "owner")
            continue
        repairs.append({
            **entry,
            "to": f"{path}:{result['start']}-{result['end']}",
            "start": result["start"], "end": result["end"],
        })
    return repairs, refusals, symbol_count


def anchor_remap(
    repo: Path, model: Model, nodes: list[dict], *,
    apply: bool, force: bool, as_json: bool, rev: str | None = None, from_head: bool = False,
) -> int:
    """Shift bare line anchors to where their cited content moved (C-141).

    The cited block is looked up verbatim in the worktree file, so a range
    already corrected by hand stays in place and an edited block refuses —
    the failure mode the hand-rolled hunk-delta migrators hit twice. Items
    with `symbol:` are `--fix`'s job. Preview by default; --apply writes and
    stamps the node pending, reports only the rewrites that landed, and exits
    1 when a found remap went unwritten (C-202). Every refusal carries a
    cause (C-193); moved claims are named for a re-read (C-145).
    """
    refusals: list[dict] = []
    symbol_total = 0
    per_node: list[tuple[dict, list[dict]]] = []
    for node in nodes:
        repairs, node_refusals, symbol_count = anchor_remaps_for_node(
            repo, node, rev=rev, model=model, from_head=from_head,
        )
        symbol_total += symbol_count
        for refusal in node_refusals:
            refusals.append({**refusal, "node": node["id"]})
        per_node.append((node, repairs))
    result = _apply_anchor_repairs(
        repo, model, per_node, apply=apply, force=force or from_head, lists=True,
        conflict="the same anchor remaps to different targets; re-anchor by hand",
    )
    repairs_out = result["repairs"]
    for repair in repairs_out:
        try:
            if anchor_has_code(repo, repair["to"], model.code_extensions) is False:
                repair["comment_only"] = True
        except AriError:
            pass
    refusals += result["refusals"]
    written, stamped = result["written"], result["stamped"]
    reread = _moved_claims(repairs_out) if apply else []

    payload = {
        "applied": apply, "repairs": repairs_out, "refusals": refusals,
        "written": written, "stamped_pending": stamped, "symbol_anchors": symbol_total,
        "reread": reread,
    }
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        verb = "remapped" if apply else "would remap"
        for repair in repairs_out:
            warn = " (warning: target covers only comments/blank lines)" if repair.get("comment_only") else ""
            print(f"  {verb} {repair['node']}: {repair['anchor']} -> {repair['to']}{warn}")
        for refusal in refusals:
            _print_refusal(refusal)
        for path in written:
            print(f"  wrote {display_path(Path(path), repo)}")
        for node_id in stamped:
            print(f"  stamped {node_id} pending; run `ariadne stamp {node_id}` after the commit")
        _print_moved_claims(reread)
        if not repairs_out and not refusals:
            print("no line anchors out of place" + (
                f" ({symbol_total} `symbol:` anchor(s) are `--fix`'s job)" if symbol_total else ""
            ))
        elif not apply and repairs_out:
            print(f"pass --apply to write {len(repairs_out)} rewrite(s)")
    return _apply_exit(apply, refusals)


def anchor_suggest_symbols(
    repo: Path, model: Model, nodes: list[dict], *, apply: bool, force: bool, as_json: bool
) -> int:
    """Propose `symbol:` for every anchor enclosed by one uniquely-named declaration.

    Preview by default; --apply inserts `symbol: <name>` under each eligible
    `anchor:` line. Run it on a clean model: the suggestion names whatever
    declaration the range sits inside today. The dirty check is per anchor
    (C-200/C-207); only inserts that landed are reported added (C-202).
    """
    suggestions: list[dict] = []
    skipped: list[dict] = []
    # path -> {anchor: {names}}
    wanted: dict[Path, dict[str, set[str]]] = {}
    lines_cache: dict[str, list[str]] = {}
    for node in nodes:
        guard = (lambda _anchor: None) if force else _dirty_anchor_guard(repo, model, node)
        node_path = node_source(model, node)
        for item in node_evidence(node):
            if item.get("plural"):
                continue
            if "symbol" in item:
                # C-213: if an existing `symbol:` fails lookup (e.g. qualified
                # `Class.Companion.fn`), name the bare enclosing declaration.
                sym_state = symbol_anchor_state(repo, item)
                if sym_state["status"] == "failed":
                    try:
                        s_path, s_start, s_end = parse_anchor(item["anchor"])
                    except AriError:
                        continue
                    decl_re = SYMBOL_DECLARATION_RES.get(Path(s_path).suffix)
                    if s_start is not None and decl_re is not None:
                        s_lines = read_path_lines(repo, lines_cache, s_path)
                        s_found = enclosing_symbol(s_lines, decl_re, s_start, s_end if s_end is not None else s_start) if s_lines else None
                        if s_found is not None and len(symbol_spans(s_lines, decl_re, s_found[0])) == 1:
                            skipped.append({
                                "node": node["id"], "anchor": item["anchor"],
                                "reason": f"existing symbol {item['symbol']!r} failed lookup; use bare name {s_found[0]!r}",
                            })
                continue
            try:
                path, start, end = parse_anchor(item["anchor"])
            except AriError:
                continue
            skip = {"node": node["id"], "anchor": item["anchor"]}
            if item.get("owner"):
                skipped.append({**skip, "reason": "source: owner"})
                continue
            if start is None:
                continue  # a file-only anchor has no enclosing declaration
            decl_re = SYMBOL_DECLARATION_RES.get(Path(path).suffix)
            if decl_re is None:
                continue  # not a code file
            lines = read_path_lines(repo, lines_cache, path)
            if not lines:
                continue  # missing files are verify's error, not a suggestion
            end_line = end if end is not None else start
            found = enclosing_symbol(lines, decl_re, start, end_line)
            if found is None:
                skipped.append({**skip, "reason": "the range is not inside one declaration"})
                continue
            name, _span = found
            spans = symbol_spans(lines, decl_re, name)
            if len(spans) != 1:
                skipped.append({**skip, "reason": f"{name} is ambiguous ({len(spans)} declarations)"})
                continue
            dirty_reason = guard(item["anchor"])
            if dirty_reason:
                skipped.append({**skip, "reason": dirty_reason, "cause": "dirty-node"})
                continue
            suggestions.append({**skip, "symbol": name, "_path": node_path})
            wanted.setdefault(node_path, {}).setdefault(item["anchor"], set()).add(name)

    inserts: dict[Path, dict[str, str]] = {}
    for path, anchors in wanted.items():
        for anchor, names in anchors.items():
            if len(names) == 1:
                inserts.setdefault(path, {})[anchor] = next(iter(names))
            else:
                skipped.append({
                    "node": "-", "anchor": anchor,
                    "reason": f"the same anchor suggests different symbols {sorted(names)}; add it by hand",
                })
                suggestions[:] = [
                    item for item in suggestions if (item["_path"], item["anchor"]) != (path, anchor)
                ]

    written: list[str] = []
    if apply:
        for path, mapping in inserts.items():
            if not mapping:
                continue
            hits: dict[str, int] = {}

            def transform(lines: list[str], mapping: dict = mapping, hits: dict = hits) -> int:
                for anchor, name in mapping.items():
                    hits[anchor] = insert_symbol_lines(lines, anchor, name)
                return sum(hits.values())

            problem = _edit_node_file(path, transform)
            if problem is None:
                written.append(str(path))
            for suggestion in [item for item in suggestions if item["_path"] == path]:
                if problem is None and hits.get(suggestion["anchor"]):
                    continue
                suggestions.remove(suggestion)
                reason = problem or "no `anchor:` line matched this value; add it by hand"
                skipped.append({
                    "node": suggestion["node"], "anchor": suggestion["anchor"],
                    "reason": f"{display_path(path, repo)}: {reason}", "cause": "write-failed",
                })

    for suggestion in suggestions:
        suggestion.pop("_path", None)
    payload = {
        "applied": apply, "suggestions": suggestions, "skipped": skipped, "written": written,
    }
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        verb = "added" if apply else "suggest"
        for suggestion in suggestions:
            print(f"  {verb} {suggestion['node']}: {suggestion['anchor']} -> symbol: {suggestion['symbol']}")
        for skip in skipped:
            tag = f" [{skip['cause']}]" if skip.get("cause") else ""
            print(f"  skipped {skip['node']}: {skip['anchor']} ({skip['reason']}){tag}")
        for path in written:
            print(f"  wrote {display_path(Path(path), repo)}")
        if not suggestions and not skipped:
            print("no anchors to name")
        elif not apply and suggestions:
            print(f"pass --apply to write {len(suggestions)} symbol line(s)")
    return _apply_exit(apply, skipped)


def anchor_command(repo: Path, model: Model, args: argparse.Namespace) -> int:
    """`anchor --fix` repairs drifted symbol anchors; `--remap` shifts bare line
    anchors to their moved content; `--suggest-symbols` adds symbol keys."""
    modes = [
        getattr(args, "fix", False),
        getattr(args, "suggest_symbols", False),
        getattr(args, "remap", False),
    ]
    if sum(1 for mode in modes if mode) > 1:
        fail("pass only one of --fix, --remap, --suggest-symbols")
    target = str(getattr(args, "at", "") or "").strip()
    if getattr(args, "all", False) and target:
        fail("pass a node id or --all, not both")
    if not getattr(args, "all", False) and not target:
        fail("pass a node id or --all")
    if getattr(args, "all", False):
        nodes = [node for node in model.nodes if not is_retired(node)]
    else:
        node = next((item for item in model.nodes if item["id"] == target), None)
        if node is None:
            fail(f"no node with id {target!r}")
        nodes = [node]
    options = {
        "apply": bool(getattr(args, "apply", False)),
        "force": bool(getattr(args, "force", False)),
        "as_json": bool(getattr(args, "json", False)),
    }
    if getattr(args, "from_head", False) and not getattr(args, "remap", False):
        fail("--from-head only applies to --remap")
    if getattr(args, "suggest_symbols", False):
        return anchor_suggest_symbols(repo, model, nodes, **options)
    if getattr(args, "remap", False):
        return anchor_remap(
            repo, model, nodes,
            rev=getattr(args, "since", None),
            from_head=bool(getattr(args, "from_head", False)),
            **options,
        )
    if getattr(args, "since", None):
        fail("--since only applies to --remap")
    return anchor_fix(repo, model, nodes, **options)


def render_html(repo: Path, model: Model, report: dict, out: Path) -> None:
    stale = report["stale"]
    prefix = model.path_prefix

    def short(path: str) -> str:
        return path[len(prefix):] if prefix and path.startswith(prefix) else path

    parts = [
        f"<!doctype html><meta charset='utf-8'><title>{html.escape(model.config.get('title') or 'model')}</title>",
        f"<style>{CSS}</style>",
        f"<header><h1>{html.escape(model.config.get('title') or 'model')}</h1>",
        f"<div class='sub'>{len(model.nodes)} nodes, {report['claims']} claims, "
        f"{report['anchors']} anchors, {len(model.surfaces)} surfaces, {len(stale)} needing review</div></header>",
        "<div class='layout'><nav>",
    ]
    for node in model.nodes:
        badge = "<span class='badge stale'>needs review</span>" if node["id"] in stale else ""
        parts.append(
            f"<a href='#{html.escape(node['id'])}'>{html.escape(str(node.get('title', '')))}{badge}"
            f"<span class='nid'>{html.escape(node['id'])}</span></a>"
        )
    parts.append("</nav><main>")
    for node in model.nodes:
        node_id = node["id"]
        is_stale = node_id in stale
        parts.append(f"<section class='node' id='{html.escape(node_id)}'>")
        parts.append(
            f"<h2>{html.escape(str(node.get('title', '')))} "
            f"<span class='badge {'stale' if is_stale else 'clean'}'>"
            f"{'needs review' if is_stale else 'structural ok'}</span></h2>"
        )
        parts.append(f"<div class='id'>{html.escape(node_id)} &middot; generated at {html.escape(str(node.get('generated_at', '')))}</div>")
        parts.append(f"<div class='l0'>{html.escape(str(node.get('l0', '')).strip())}</div>")
        for item in node.get("l1") or []:
            anchor = item.get("anchor")
            parts.append("<details><summary>")
            parts.append(html.escape(str(item.get("claim", "")).strip()))
            if anchor:
                path, start, end = parse_anchor(anchor)
                location = f"{short(path)}:{start}" + (f"-{end}" if end != start else "")
                parts.append(f"<div class='files'><code>{html.escape(location)}</code></div>")
            parts.append("</summary>")
            if anchor:
                parts.append(f"<pre>{html.escape(read_excerpt(repo, str(anchor)))}</pre>")
            parts.append("</details>")
        for invariant in node.get("invariants") or []:
            parts.append(
                f"<div class='inv'>{html.escape(str(invariant.get('text', '')).strip())}"
                f"<div class='src'>invariant &middot; source: {html.escape(str(invariant.get('source', 'code')))}</div></div>"
            )
        for failure in node.get("failure_modes") or []:
            parts.append(
                f"<div class='surface'>{html.escape(str(failure.get('text', '')).strip())}"
                f"<div class='k'>failure mode</div></div>"
            )
        if node.get("surfaces"):
            parts.append("<div class='files' style='margin-top:14px'>describes:</div>")
            for surface_id in node["surfaces"]:
                surface = model.surfaces.get(surface_id)
                if not surface:
                    continue
                parts.append(
                    f"<div class='surface'>{html.escape(str(surface.get('title', '')))}"
                    f"<div class='k'>{html.escape(surface_id)} &middot; {html.escape(str(surface.get('file', '')))}<br>"
                    f"{html.escape(', '.join(surface.get('keys') or []))}</div></div>"
                )
        if is_stale:
            parts.append(
                "<div class='files' style='margin-top:14px'>changed since generation:<br>"
                f"{html.escape(', '.join(stale[node_id][:6]))}</div>"
            )
        files = node_scope_entries(node)
        parts.append(
            f"<details><summary class='files'>scope: {len(files)} files</summary><pre>"
            + html.escape("\n".join(
                short(path) + (f"  ({note})" if note else "") for path, note in files
            ))
            + "</pre></details>"
        )
        parts.append("</section>")
    parts.append("</main></div>")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts), encoding="utf-8")


# ---------------------------------------------------------------------- prompt


def prompt_for(repo: Path, model: Model, subsystem: str) -> str:
    files = iter_code_files(repo, model)
    return f"""Generate Ariadne nodes for subsystem: {subsystem}

Contract:
1. One YAML file per behavior, not per file. 4 to 8 nodes is the target.
2. Every claim needs an anchor: "repo/relative/path.kt:start-end".
   The range must contain the code that proves the claim.
3. l0 is one sentence, mechanism only, no marketing.
4. l1 is 3 to 6 claims, each one falsifiable by reading its anchor.
5. Each l1 claim may declare kind: trigger (what admits the work), order
   (sequencing, queueing, idempotency), guard (precondition before an effect),
   state (read or written state), effect (outbound effect), rule (computed rule
   or policy), failure (how failure arrives), surface (user-visible text).
   kind is optional: omit it rather than guess.
6. invariants[].source is one of code, owner, inferred. Use owner only for
   statements a human made; use inferred when you reasoned from structure.
7. surfaces are ids from system/surfaces.yaml. Pick the ones whose text
   becomes wrong if this behavior changes.
8. generated_at is the current HEAD commit.
9. depends_on lists behavior ids this behavior cannot work without.

Files under the coverage roots ({len(files)}):
""" + "\n".join(f"  {path}" for path in files)


# ------------------------------------------------------------------------- main


def optional_breakdown(review: dict) -> str:
    """`behavior 2, surface 1, gap 3` for the optional side of a review line."""
    kinds = review.get("optional_by_kind") or {}
    return ", ".join(f"{kind} {count}" for kind, count in sorted(kinds.items()))


def _print_blind_spot(payload: dict, model: Model) -> None:
    groups = Counter(package_of(path, model.package_root) for path in payload["unmodeled"])
    where = ", ".join(f"{name} ({count})" for name, count in groups.most_common(4))
    print("No modeled node covers this change. The model has blind spots here, not silence.\n")
    if where:
        print(f"  belongs to: {where}")
    print("  model one of them: ariadne prompt <package>\n")
    for path in payload["unmodeled"][:20]:
        print(f"  - {path}")
    _print_unmodeled_share(payload)


def _print_unmodeled_share(payload: dict) -> None:
    """The unmodeled share of the production diff, and a modeling nudge past
    the threshold so invariants do not park in report residuals (C-150, C-177,
    C-197)."""
    share = payload.get("unmodeled_share") or {}
    if not share.get("lines"):
        return
    print(
        f"   unmodeled share: {share['lines']:,} of {share['total']:,} changed production lines "
        f"({share['share']:.0%}, tests excluded)"
    )
    if share.get("suggest") and share.get("directories"):
        named = ", ".join(f"{entry['path']} ({entry['lines']:,} lines)" for entry in share["directories"][:3])
        print(f"   consider modeling: {named}")


REREAD_CAP = 5


def _print_reread(behavior: dict, indent: str) -> None:
    """The claims and evidence items a reviewer must re-read for this behavior
    (D-57): anchor hits first, then `symbol:` items whose declaration changed.
    Text output shows at most REREAD_CAP per behavior."""
    items = behavior.get("reread") or []
    for item in items[:REREAD_CAP]:
        kind = str(item["kind"]).replace("_", " ")
        label = f"{kind} {item['index']}" if item.get("index") else kind
        via = f" (symbol {item['symbol']})" if item.get("via") == "symbol" else ""
        print(f"{indent}re-read {label}{via}: {item['text'][:110]} ({item['anchor']})")
    if len(items) > REREAD_CAP:
        print(f"{indent}+{len(items) - REREAD_CAP} more to re-read")


def _print_behavior_block(behavior: dict) -> None:
    print(f"   {behavior['id']}  {behavior['title']}")
    print(f"      {behavior['l0']}")
    print(f"      confidence: {behavior['confidence']}\n")
    if behavior.get("optional_reason"):
        print(f"      optional: {behavior['optional_reason']}")
    _print_reread(behavior, "      ")
    for path in behavior["touched"]:
        print(f"      touched: {path}")
    print()


def print_affected(change: Change, payload: dict, model: Model) -> None:
    print(f"# change in {change.spec} ({payload['changed']} files)\n")
    behaviors = payload["behaviors"]
    if not behaviors:
        _print_blind_spot(payload, model)
        return
    for behavior in behaviors:
        print(f"## {behavior['id']}  {behavior['title']}")
        print(f"   {behavior['l0']}")
        print(f"   confidence: {behavior['confidence']}\n")
        _print_reread(behavior, "   ")
        for path in behavior["touched"]:
            print(f"   touched: {path}")
        print()
    _print_impact_tail(payload)


def _print_impact_tail(payload: dict) -> None:
    """Surfaces, review state, and blind spots — shared by both text layouts."""
    if payload["surfaces"]:
        print(f"## surfaces that describe this behavior ({len(payload['surfaces'])})\n")
        for surface in payload["surfaces"]:
            print(f"   [ ] {surface['id']}  {surface['title']}")
            if surface.get("file"):
                print(f"       {surface['file']}")
            if surface.get("keys"):
                print(f"       keys: {', '.join(surface['keys'])}")
            print()
    review = payload.get("review") or {}
    if review:
        print(
            f"Review: {review.get('required_answered', 0)}/{review.get('required_total', 0)} "
            "required items answered."
        )
        if review.get("optional_total"):
            detail = optional_breakdown(review)
            print(
                f"{review.get('optional_answered', 0)}/{review['optional_total']} "
                f"optional items answered" + (f" ({detail})" if detail else "") + "."
            )
        if not review.get("reconciled", True):
            print("Not reconciled; still owed: " + ", ".join(review.get("unanswered") or []))
        if review.get("stale"):
            print("Stale answers: " + ", ".join(review.get("stale") or []))
        if review.get("basis") == "task" and review.get("range") != payload.get("spec"):
            print(f"These answers belong to the task range {review['range']}.")
        selection = payload.get("report_selection") or {}
        if selection.get("reason") == "after-locked-report":
            # C-209: when every changed code file is outside the model and no
            # required item survives, a report would be ceremony.
            nothing_modeled = not review.get("required_total") and bool(payload.get("all_code_unmodeled"))
            print(
                f"{selection.get('previous')} is locked at {str(selection.get('previous_head'))[:12]}; "
                "this change comes after it, so no answers are carried over. "
                + ("No modeled behavior affected; a task report is optional."
                   if nothing_modeled else "Write a new report for this task.")
            )
    survey_areas = ((payload.get("survey") or {}).get("areas") or [])
    if survey_areas:
        print(f"\n## survey areas to review ({len(survey_areas)})")
        for area in survey_areas:
            print(f"   [ ] {area['id']}  {area.get('title') or area['id']}  (agent: {area.get('status')})")
    if payload["missing_surfaces"]:
        print(f"\n## changed copy with no modeled surface ({len(payload['missing_surfaces'])})")
        for surface in payload["missing_surfaces"][:20]:
            notes = []
            if surface.get("mirrors"):
                notes.append(f"+{len(surface['mirrors'])} locale mirrors")
            if surface.get("optional_reason"):
                notes.append(f"optional: {surface['optional_reason']}")
            suffix = f"  ({'; '.join(notes)})" if notes else ""
            print(f"   {surface['file']}: {', '.join(surface['keys'])}{suffix}")
    if payload["unmodeled"]:
        print(f"\n## changed code outside the model ({len(payload['unmodeled'])})")
        for path in payload["unmodeled"][:20]:
            print(f"   {path}")
        _print_unmodeled_share(payload)
    if payload["unmodeled_other"]:
        print(f"\n{len(payload['unmodeled_other'])} non-code files changed outside the model")
    if payload.get("model_files"):
        print(f"{len(payload['model_files'])} model files changed (the map itself, not a coverage gap)")


def _merge_ranges(ranges: list[list[int]]) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _shared_count(path: str, old_path: str | None, model: Model) -> int:
    """Model nodes that declare this file (or its pre-rename path) in `files`."""
    def scope(node: dict) -> set[str]:
        return {entry_path for entry_path, _note in node_scope_entries(node)}

    return sum(
        1 for node in model.nodes
        if path in scope(node)
        or (old_path is not None and old_path in scope(node))
    )


def _scope_symbols(behavior: dict, path: str) -> list[str]:
    """Changed symbols the behavior's scope reason for `path` names (step 8)."""
    for reason in behavior.get("reasons") or []:
        if reason.get("kind") == "scope" and reason.get("path") == path:
            return [str(name) for name in reason.get("symbols") or []]
    return []


def impact_file_groups(payload: dict, model: Model) -> tuple[list[dict], list[dict]]:
    """One group per changed file the returned behaviors name (D-50).

    Same derivation as the pane: an anchor path is a direct hit, a `path` on a
    scope reason is an in-scope hit, and a dependent files under the group its
    `origin` already sits in. Groups are ordered by anchored hits. Behaviors no
    changed file can claim (copy-linked ones) come back in `unfiled`.
    """
    anchored: dict[str, list[dict]] = {}
    scoped: dict[str, list[dict]] = {}
    ranges: dict[str, list[list[int]]] = {}
    dependents: list[tuple[dict, str]] = []
    unfiled: list[dict] = []

    def note(mapping: dict[str, list[dict]], path: str, behavior: dict) -> None:
        bucket = mapping.setdefault(path, [])
        if behavior not in bucket:
            bucket.append(behavior)

    for behavior in payload.get("behaviors") or []:
        placed = False
        for reason in behavior.get("reasons") or []:
            kind = reason.get("kind")
            if kind in {"claim", "invariant", "failure_mode"} and reason.get("anchor"):
                path = parse_anchor(reason["anchor"])[0]
                note(anchored, path, behavior)
                ranges.setdefault(path, []).extend(reason.get("changed") or [])
                placed = True
            elif kind == "scope" and reason.get("path"):
                note(scoped, reason["path"], behavior)
                ranges.setdefault(reason["path"], []).extend(reason.get("changed") or [])
                placed = True
        if not placed:
            dependent = next(
                (reason for reason in behavior.get("reasons") or []
                 if reason.get("kind") == "dependent" and reason.get("origin")),
                None,
            )
            if dependent is not None:
                dependents.append((behavior, dependent["origin"]))
            else:
                unfiled.append(behavior)

    # "In scope" is the residual set: a behavior already anchored at this file
    # shows as a full block, so it does not count (or print) as compact scope.
    for path, items in list(scoped.items()):
        anchored_here = anchored.get(path) or []
        residual = [behavior for behavior in items if behavior not in anchored_here]
        if len(residual) != len(items):
            scoped[path] = residual
    # Symbol-matched scope hits lead, like the pane's by-file view (D-51).
    for scope_path, items in scoped.items():
        items.sort(key=lambda item: 0 if _scope_symbols(item, scope_path) else 1)

    files = payload.get("files") or {}
    paths = sorted(
        set(anchored) | set(scoped),
        key=lambda path: (-len(anchored.get(path) or []), -len(scoped.get(path) or []), path),
    )
    groups = [
        {
            "path": path,
            "ranges": _merge_ranges(ranges.get(path) or []),
            "anchored": anchored.get(path) or [],
            "scope": scoped.get(path) or [],
            "downstream": [],
            "shared": _shared_count(path, (files.get(path) or {}).get("old_path"), model),
        }
        for path in paths
    ]
    for behavior, origin in dependents:
        target = next(
            (group for group in groups
             if any(item["id"] == origin for item in group["anchored"] + group["scope"])),
            None,
        )
        if target is None:
            unfiled.append(behavior)
        else:
            target["downstream"].append(behavior)
    return groups, unfiled


def _compact_ranges(ranges: list[list[int]]) -> str:
    shown = ", ".join(str(start) if start == end else f"{start}-{end}" for start, end in ranges[:3])
    return f"{shown} · +{len(ranges) - 3} more" if len(ranges) > 3 else shown


def print_impact(change: Change, payload: dict, model: Model) -> None:
    """The by-file text layout: the same grouping the pane shows by default."""
    print(f"# change in {change.spec} ({payload['changed']} files)\n")
    review = payload.get("review") or {}
    if review and review.get("required_total") and not review.get("reconciled", True):
        # C-111: the owed list is the actionable line; it used to sit under
        # hundreds of lines of file groups and surface keys.
        print(
            f"# review: {review.get('required_answered', 0)}/{review['required_total']} "
            "required answered — still owed: "
            + ", ".join(review.get("unanswered") or [])
            + "\n"
        )
    if not payload["behaviors"]:
        # --required-only can empty the list while optional items still exist;
        # the blind-spot message is only honest when nothing was returned at all.
        if not payload.get("required_only"):
            _print_blind_spot(payload, model)
        else:
            _print_impact_tail(payload)
            omitted = payload["required_only"]["omitted_optional_items"]
            if omitted:
                print(
                    f"{omitted} optional item{'s' if omitted != 1 else ''} omitted; "
                    "run the same command without --required-only to see them"
                )
        return
    groups, unfiled = impact_file_groups(payload, model)
    for group in groups:
        label = [group["path"]]
        if group["ranges"]:
            label.append(_compact_ranges(group["ranges"]))
        label.append(f"{len(group['anchored'])} anchored")
        label.append(f"{len(group['scope'])} in scope")
        if group["shared"] > 1:
            label.append(f"shared by {group['shared']} behaviors")
        print("## " + " · ".join(label) + "\n")
        for behavior in group["anchored"]:
            _print_behavior_block(behavior)
        for behavior in group["scope"][:3]:
            symbols = ", ".join(_scope_symbols(behavior, group["path"]))
            suffix = f"  (anchored code uses changed {symbols})" if symbols else ""
            if behavior.get("optional_reason"):
                suffix += f"  (optional: {behavior['optional_reason']})"
            print(f"   in scope: {behavior['id']}  {behavior['title']}{suffix}")
        if len(group["scope"]) > 3:
            print(f"   +{len(group['scope']) - 3} more in scope")
        if group["downstream"]:
            ids = [item["id"] for item in group["downstream"]]
            shown = ", ".join(ids[:4])
            if len(ids) > 4:
                shown += f", +{len(ids) - 4} more"
            print(f"   downstream ({len(ids)}): {shown}")
        print()
    if unfiled:
        print(f"## copy-linked behaviors ({len(unfiled)})\n")
        for behavior in unfiled:
            _print_behavior_block(behavior)
    _print_impact_tail(payload)
    required_only = payload.get("required_only")
    if required_only and required_only["omitted_optional_items"]:
        omitted = required_only["omitted_optional_items"]
        print(f"{omitted} optional item{'s' if omitted != 1 else ''} omitted; run the same command without --required-only to see them")


def apply_required_only(payload: dict) -> None:
    """Keep the payload shape but list only required review items.

    Behaviors, surfaces, and `review.items` drop to `required` items; every
    other field (counts, dependents, gaps, review totals) still describes the
    full change. `required_only` records what was left out and how to see it.
    """
    review = payload.get("review") or {}
    omitted = sum(1 for item in review.get("items") or [] if not item.get("required", True))
    payload["behaviors"] = [item for item in payload["behaviors"] if item.get("required", True)]
    payload["hits"] = payload["behaviors"]
    payload["surfaces"] = [item for item in payload["surfaces"] if item.get("required", True)]
    if review.get("items") is not None:
        review["items"] = [item for item in review["items"] if item.get("required", True)]
    payload["required_only"] = {
        "omitted_optional_items": omitted,
        "see_all": "run the same command without --required-only",
    }


def report_rewrite_notice(repo: Path, path: Path) -> str:
    """The line every report-reserializing write prints (C-98/C-121/C-128/C-175/C-196).

    The rewrite is by design (one atomic dump), but it reflows content the
    command did not change, so an agent's remembered text is stale.
    """
    return (
        f"reserialized {display_path(path, repo)}: the whole file was rewritten, so layout "
        "and folded scalars may have reflowed; re-read it before any hand edit"
    )


def print_review_tail(review: dict, *, full: bool) -> None:
    """The review totals a disposition write ends with."""
    print(
        f"review: {review['required_answered']}/{review['required_total']} required items answered"
        + (
            f", {review['optional_answered']}/{review['optional_total']} optional items answered"
            f" ({optional_breakdown(review)})"
            if review["optional_total"]
            else ""
        )
    )
    if not review["reconciled"]:
        print("not reconciled; still owed: " + ", ".join(review["unanswered"]))
    if not full:
        return
    if review["stale"]:
        print("stale answers (the reviewed code or range changed): " + ", ".join(review["stale"]))
    if review.get("basis") == "task" and review.get("range") != review.get("view_range"):
        print(f"answers belong to the task range {review['range']}")


def task_review_summary(repo: Path, model: Model, report: dict) -> dict | None:
    """The selected task's review counts for `verify` output (C-055).

    Informational on an unscoped run: it never changes that exit code (a
    `--report`-scoped run reads it through `report_scope`, C-182). A task range
    that cannot be diffed (an unresolved base, an unborn HEAD) means no answer.
    """
    spec = report_spec(report)
    try:
        change = collect_changes(repo, spec or "HEAD")
        review_change = task_review_change(repo, model, change, report)
        payload = compute_impact(repo, model, change, report, review_change=review_change)
    except Exception:
        return None
    review = payload["review"]
    return {
        "report": report.get("id"),
        "required_total": review["required_total"],
        "required_answered": review["required_answered"],
        "reconciled": review["reconciled"],
    }


# C-182: the exit-code contract, in each command's --help. A `--report`-scoped
# run answers "does this report owe anything", so routine reminders and
# advisories never fail it; unscoped runs answer "does the corpus have issues".
VERIFY_EXIT_CODES = """\
exit codes:
  0  ok: no structural errors and no stale node
  1  structural errors
  2  fatal: bad revision, unreadable model, invalid usage
  3  needs review: no structural errors, but a node is stale

  `verify --report <id> --since [REF]` is report-scoped: exit 0 when the
  report owes nothing (required review answered and every `new since`
  warning a pending-stamp reminder), else 3; structural errors stay 1.
  Corpus staleness still prints, but the unscoped run remains its gate."""
LINT_EXIT_CODES = """\
exit codes:
  0  no lint issues and no structural errors
  1  any lint issue or structural error
  2  fatal: bad revision, unreadable model, invalid usage

  `lint --report <id>` is report-scoped: exit 0 when the report owes nothing
  (required review answered, every `new since` issue a pending-stamp reminder
  or an enumerable-claim advisory), else 1; structural errors stay 1.
  Pending-stamp reminders are listed apart under `reminders (resolve at
  stamp)` and in JSON `new_reminders`."""
DISPOSITION_HELP = """\
answer shapes:
  group    --item A --item B --status S [--note N]
           one status and note for every item (a repeated --status or
           --note must repeat the same value)
  paired   --item A --status S1 --note N1 --item B --status S2 --note N2
           equal counts of --item, --status, and --note (or no --note):
           item i gets status i and note i
  file     --items-file PATH ('-' for stdin), one answer per line:
           key<TAB>status<TAB>note   (note optional; blank and # lines skip)

  Every answer is validated before anything is written, then the report
  is rewritten once. The rewrite reserializes the whole file (layout and
  folded scalars may reflow): re-read it before any hand edit."""


def init_command(repo: Path, model_dir: Path, args: argparse.Namespace) -> int:
    """Create missing map files in a Git repo without touching existing files."""
    if (git_ok(repo, "rev-parse", "--is-inside-work-tree") or "").strip() != "true":
        fail("init requires a Git repository")
    if not (git_ok(repo, "rev-parse", "--verify", "--quiet", "HEAD") or "").strip():
        fail("init requires a Git repository with at least one commit")

    listed = git_ok(repo, "ls-files", "--cached", "--others", "--exclude-standard") or ""
    discovered: list[tuple[str, str]] = []
    for rel in sorted({line.strip() for line in listed.splitlines() if line.strip()}):
        match = ANDROID_BASE.match(rel)
        if match and (repo / rel).is_file():
            discovered.append((match["module"], rel))

    model_path = model_dir / "model.yaml"
    existing_config: dict | None = None
    if model_path.exists():
        loaded = load_yaml(model_path)
        if isinstance(loaded, dict):
            existing_config = loaded

    module: str | None = None
    strings_file: str | None = None
    if getattr(args, "strings_file", None):
        strings_file = str(args.strings_file).strip().lstrip("./")
        if anchor_target(repo, strings_file) is None:
            fail(f"strings file escapes repository root: {strings_file}")
        if getattr(args, "module", None) is not None:
            raw_mod = str(args.module).strip().strip("/")
            module = "" if raw_mod in ("", ".") else raw_mod
        else:
            match = ANDROID_BASE.match(strings_file)
            module = match["module"] if match else None
    elif getattr(args, "module", None) is not None:
        raw_mod = str(args.module).strip().strip("/")
        module = "" if raw_mod in ("", ".") else raw_mod
        candidate = f"{module}/src/main/res/values/strings.xml" if module else "src/main/res/values/strings.xml"
        strings_file = candidate if (repo / candidate).is_file() else None
    elif existing_config is not None:
        raw_strings = existing_config.get("strings_file")
        strings_file = str(raw_strings) if raw_strings else None
        match = ANDROID_BASE.match(strings_file) if strings_file else None
        module = match["module"] if match else None
    elif len(discovered) == 1:
        module, strings_file = discovered[0]
    elif len(discovered) > 1:
        names = ", ".join(mod or "." for mod, _ in discovered)
        fail(
            f"multiple Android modules found ({names}); "
            "pass --module <name> or --strings-file <path> to confirm one module"
        )

    other_modules = [mod or "." for mod, path in discovered if path != strings_file]

    strings_glob: str | None = None
    if getattr(args, "strings_glob", None):
        strings_glob = str(args.strings_glob).strip().lstrip("./")
    elif strings_file and strings_file.endswith("values/strings.xml"):
        strings_glob = strings_file[:-len("values/strings.xml")] + "values-*/strings.xml"

    coverage_roots: list[str]
    if getattr(args, "coverage_roots", None):
        coverage_roots = [str(root).strip().strip("/") for root in args.coverage_roots if str(root).strip().strip("/")]
    elif module is not None:
        prefix = f"{module}/" if module else ""
        candidates = [f"{prefix}src/main/java", f"{prefix}src/main/kotlin"]
        coverage_roots = [path for path in candidates if (repo / path).is_dir()]
        if not coverage_roots and (repo / f"{prefix}src/main").is_dir():
            coverage_roots = [f"{prefix}src/main"]
    elif (repo / "src").is_dir():
        coverage_roots = ["src"]
    else:
        coverage_roots = []

    model_dir.mkdir(parents=True, exist_ok=True)
    reports_dir = model_dir / "reports"
    created: list[str] = []
    existing: list[str] = []

    def rel_label(path: Path) -> str:
        try:
            return str(path.relative_to(repo))
        except ValueError:
            return str(path)

    model_path = model_dir / "model.yaml"
    if model_path.exists():
        existing.append(rel_label(model_path))
        loaded = load_yaml(model_path)
        if isinstance(loaded, dict):
            if loaded.get("strings_file"):
                strings_file = str(loaded["strings_file"])
                match = ANDROID_BASE.match(strings_file)
                module = match["module"] if match else module
            if loaded.get("strings_glob"):
                strings_glob = str(loaded["strings_glob"])
            if isinstance(loaded.get("coverage_roots"), list):
                coverage_roots = [str(r) for r in loaded["coverage_roots"]]
    else:
        config: dict[str, object] = {
            "schema": SCHEMA_VERSION,
            "title": str(args.title).strip() if getattr(args, "title", None) else repo.name,
        }
        if coverage_roots:
            config["coverage_roots"] = coverage_roots
        if strings_file:
            config["strings_file"] = strings_file
        if strings_glob:
            config["strings_glob"] = strings_glob
        config["domains"] = {}
        config["relationships"] = []
        import yaml
        write_text_atomic(model_path, yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
        created.append(rel_label(model_path))

    for filename, skeleton in (
        ("surfaces.yaml", "surfaces: []\n"),
        ("findings.yaml", "findings: []\n"),
        ("decisions.yaml", "decisions: []\n"),
    ):
        target = model_dir / filename
        if target.exists():
            existing.append(rel_label(target))
        else:
            write_text_atomic(target, skeleton)
            created.append(rel_label(target))

    if reports_dir.exists():
        existing.append(rel_label(reports_dir) + "/")
    else:
        reports_dir.mkdir(parents=True, exist_ok=True)
        created.append(rel_label(reports_dir) + "/")

    locale_files = sorted(
        str(path.relative_to(repo))
        for path in (repo.glob(strings_glob) if strings_glob else [])
        if path.is_file() and str(path.relative_to(repo)) != strings_file
    )

    payload = {
        "runtime": RUNTIME_VERSION,
        "schema": SCHEMA_VERSION,
        "model_dir": rel_label(model_dir),
        "module": module,
        "other_modules": other_modules,
        "strings_file": strings_file,
        "strings_glob": strings_glob,
        "locale_files": locale_files,
        "coverage_roots": coverage_roots,
        "created": created,
        "existing": existing,
    }
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    else:
        print(f"model directory: {payload['model_dir']}")
        if module is not None:
            print(f"module: {module or '.'}")
        if other_modules:
            print(f"outside coverage: {', '.join(other_modules)} (trial tracks one module)")
        print(f"strings_file: {strings_file or '(none)'}")
        if strings_glob:
            print(f"strings_glob: {strings_glob} ({len(locale_files)} locale file(s))")
        print(f"coverage_roots: {', '.join(coverage_roots) if coverage_roots else '(none)'}")
        if created:
            print(f"created: {', '.join(created)}")
        if existing:
            print(f"kept existing: {', '.join(existing)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ariadne", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=".", help="repository root (default: current directory)")
    parser.add_argument("--model", default=None, help="model directory (default: <repo>/system)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--version", action="version", version=f"ariadne {RUNTIME_VERSION} (schema {SCHEMA_VERSION})")
    sub = parser.add_subparsers(dest="command", required=True)
    p_init = sub.add_parser("init", help="initialize missing map files in a Git repository")
    p_init.add_argument("--module", default=None,
                        help="Android module directory (e.g. app, or '.' for the repository root)")
    p_init.add_argument("--strings-file", dest="strings_file", default=None,
                        help="base strings.xml path relative to the repository root")
    p_init.add_argument("--strings-glob", dest="strings_glob", default=None,
                        help="translation strings.xml glob relative to the repository root")
    p_init.add_argument("--coverage-root", dest="coverage_roots", action="append", default=None,
                        help="source root to track for coverage; repeatable")
    p_init.add_argument("--title", default=None, help="model title (default: repository directory name)")
    sub.add_parser("list", help="list nodes")
    raw = argparse.RawDescriptionHelpFormatter
    p_verify = sub.add_parser(
        "verify", help="structural validation + needs-review state", formatter_class=raw,
        epilog=VERIFY_EXIT_CODES,
    )
    p_verify.add_argument("--report", default=None, help="select a report by id")
    p_verify.add_argument("--since", nargs="?", const="", default=None, metavar="REF",
                          help="partition warnings into new/pre-existing against the model at REF "
                               "(default: the selected report's base)")
    p_verify.add_argument("-v", "--verbose", action="store_true",
                          help="list every advisory warning instead of counting the repetitive kinds")
    p_health = sub.add_parser("health", help="alias of verify, for the pane")
    p_health.add_argument("--report", default=None, help="select a report by id")
    p_lint = sub.add_parser(
        "lint", help="authoring hygiene: budgets, drift, weak citations", formatter_class=raw,
        epilog=LINT_EXIT_CODES,
    )
    p_lint.add_argument("--report", default=None, help="partition against this report's base")
    p_lint.add_argument("--since", nargs="?", const="", default=None, metavar="REF",
                        help="partition issues into new/pre-existing against the model at REF "
                             "(default: the selected report's base)")
    p_lint.add_argument("-v", "--verbose", action="store_true",
                        help="list pre-existing issues as well as the new ones")
    p_stamp = sub.add_parser("stamp", help="record a node review at a commit, or mark it pending")
    p_stamp.add_argument("nodes", nargs="*", metavar="node",
                         help="one or more node ids, stamped in one model load; omit with --all")
    p_stamp.add_argument("--pending", action="store_true",
                         help="mark reviewed worktree content pending a commit")
    p_stamp.add_argument("--clear-pending", dest="clear_pending", action="store_true",
                         help="drop the pending marker on a node (or every pending node with --all); "
                              "the escape when a stale pending review has nothing uncommitted to re-record")
    p_stamp.add_argument("--all", action="store_true",
                         help="every pending node and every off-history stamp whose files are unchanged; "
                              "every stale node with --pending")
    p_stamp.add_argument("--report", default=None,
                         help="lock this report's head instead of stamping a node")
    p_stamp.add_argument("--allow-dirty", dest="allow_dirty", action="append", nargs="?", const=True,
                         default=None, metavar="PATH",
                         help="with --report: lock despite uncommitted outside-model files; "
                              "repeat with an exact PATH to tolerate only named files "
                              "(bare tolerates all); dirty paths are echoed into the lock output")
    p_stamp.add_argument("--at", default=None, help="commit to stamp against (default: HEAD)")
    p_stamp.add_argument("-v", "--verbose", action="store_true",
                         help="list every advisory re-read claim instead of one count line")
    p_lock = sub.add_parser("lock", help="finish a task after its commit: `stamp --all`, then `stamp --report`")
    p_lock.add_argument("report", help="the task report to lock")
    p_lock.add_argument("--allow-dirty", dest="allow_dirty", action="append", nargs="?", const=True,
                        default=None, metavar="PATH",
                        help="as `stamp --report --allow-dirty`; repeat with an exact PATH "
                             "to tolerate only named files (bare tolerates all)")
    p_lock.add_argument("--at", default=None, help="commit to stamp and lock against (default: HEAD)")
    p_lock.add_argument("-v", "--verbose", action="store_true",
                        help="list every advisory re-read claim instead of one count line")
    p_reconcile = sub.add_parser("reconcile", help="dry run: the ordered steps a task still owes")
    p_reconcile.add_argument("report", help="the task report to reconcile")
    p_impact = sub.add_parser("impact", help="one canonical change-impact answer")
    p_impact.add_argument("spec", nargs="?", help="change spec (default: the selected report's range)")
    p_impact.add_argument("--scope", choices=["worktree", "task"], default=None,
                          help="default: the selected report's task range, else the worktree")
    p_impact.add_argument("--report", default=None, help="select a report by id")
    p_impact.add_argument("--evidence", action="store_true",
                          help="include worktree file ranges and linked Android wording in JSON")
    p_impact.add_argument("--required-only", action="store_true",
                          help="list only required review items; optional items are counted, not shown")
    p_snapshot = sub.add_parser("snapshot", help="generate a local, read-only offline HTML review page")
    p_snapshot.add_argument("--report", default=None,
                            help="capture one explicitly selected report instead of the worktree")
    p_snapshot.add_argument("--out", default=None,
                            help="output HTML path (default: inside .git/ so it stays out of Git)")
    p_snapshot.add_argument("--demo", action="store_true", help=argparse.SUPPRESS)
    p_disposition = sub.add_parser(
        "disposition", help="record review dispositions in a task report", formatter_class=raw,
        epilog=DISPOSITION_HELP,
    )
    p_disposition.add_argument("--report", required=True, help="the task report that owns the answer")
    p_disposition.add_argument("--scope", choices=["worktree", "task"], default="task")
    p_disposition.add_argument("--item", action="append", default=[],
                               help="behavior:<id>, surface:<id>, missing-surface:<path>, gap:<path>, or area:<id>; repeatable")
    p_disposition.add_argument("--items-from", default=None, metavar="PATH",
                               help="read additional review items from a file, one key per line ('-' for stdin); "
                                    "they share the one --status/--note")
    p_disposition.add_argument("--items-file", default=None, metavar="PATH",
                               help="read per-item answers, one `key<TAB>status<TAB>note` row per line "
                                    "('-' for stdin); takes no --item/--items-from/--status/--note")
    # --status/--note collect repeats so a mixed `--status updated --status
    # unaffected` call is caught instead of silently broadcasting the last
    # value to every --item (C-138), unless the counts pair by position (C-153).
    p_disposition.add_argument(
        "--status", choices=REVIEW_STATUSES, action="append", default=None,
        help="updated | unaffected | needs-owner-decision | needs-model-coverage | "
             "out-of-scope (other uncommitted work owns the item); "
             "repeat once per --item to pair answers by position",
    )
    p_disposition.add_argument("--note", action="append", default=None,
                               help="the reason, required for `unaffected` and `out-of-scope`; "
                                    "repeat once per --item to pair by position")
    p_disposition.add_argument("--reaffirm-stale", dest="reaffirm_stale", action="store_true",
                               help="re-record the report's stale answers unchanged, at the "
                                    "current range and fingerprints; for when a diff revision "
                                    "staled answers that are still true")
    p_disposition.add_argument("--prune", action="store_true",
                               help="remove task-basis dispositions for items no longer in the "
                                    "report's diff (e.g. after reverting a file)")
    p_disposition.add_argument("--clear", action="store_true", help="remove the answer for this item")
    p_affected = sub.add_parser("affected", help="deprecated: file-level alias of impact")
    p_affected.add_argument("spec", nargs="?", help="change spec")
    p_render = sub.add_parser("render", help="write the HTML explorer")
    p_render.add_argument("--out", default=None)
    p_findings = sub.add_parser("findings", help="the findings ledger")
    p_findings.add_argument("--open", action="store_true", help="only open and confirmed findings")
    p_findings.add_argument("--status", default=None, help="filter by status")
    p_findings.add_argument("--scope", default=None, help="filter by scope: code, model, or copy")
    p_decisions = sub.add_parser("decisions", help="the decision log")
    p_decisions.add_argument("--open", action="store_true", help="only open questions")
    p_decisions.add_argument("--status", default=None, help="filter by status")
    sub.add_parser("status", help="blind-spot map: modeled vs unmodeled per package")
    sub.add_parser("json", help="the model as JSON, for the pane")
    p_show = sub.add_parser("show", help="one node as markdown")
    p_show.add_argument("id")
    p_prompt = sub.add_parser("prompt", help="generation contract for an agent")
    p_prompt.add_argument("subsystem")
    p_report = sub.add_parser("report", help="which report is selected, and its range")
    p_report.add_argument("--report", default=None, help="select a report by id")
    report_sub = p_report.add_subparsers(dest="report_command")
    p_report_check = report_sub.add_parser(
        "check", help="validate one report: an id, a file path, or the selected report")
    p_report_check.add_argument(
        "target", nargs="?",
        help="report id or a path under system/reports (default: the selected report)")
    p_report_new = report_sub.add_parser(
        "new", help="write a schema-valid report skeleton with the next R-NNN id")
    p_report_new.add_argument("slug", help="kebab-case slug for <date>-<slug>.yaml")
    p_report_new.add_argument(
        "--kind", required=True, choices=[kind for kind in REPORT_KINDS if kind != "survey"])
    p_report_new.add_argument("--title", default=None, help="report title (default: the slug)")
    p_report_new.add_argument(
        "--survey", choices=list(SURVEY_COVERAGE), default=None,
        help="add a survey block declaring this coverage")
    p_report_close = report_sub.add_parser(
        "close", help="mark a report done or abandoned; edits only the status: line")
    p_report_close.add_argument("target", help="report id")
    p_report_close.add_argument("--status", required=True, choices=["done", "abandoned"])
    p_report_close.add_argument("--note", default=None, help="appended under notes: when given")
    p_report_set = report_sub.add_parser(
        "set", help="write a report field through the validated path instead of hand-editing")
    p_report_set.add_argument("target", help="report id")
    p_report_set.add_argument(
        "key",
        help="title, status, summary.manual_qa.status, or summary.manual_qa.notes (assigned); "
             "summary.verification, summary.residuals, or summary.manual_qa.steps (appended); "
             "summary.what_changed (appended to --group)",
    )
    p_report_set.add_argument("value", help="the text to assign or append")
    p_report_set.add_argument("--group", default=None,
                              help="the what_changed group title the item joins; created when absent")
    p_finding = sub.add_parser("finding", help="append to the findings ledger")
    finding_sub = p_finding.add_subparsers(dest="finding_command")
    p_finding_new = finding_sub.add_parser(
        "new", help="append a finding to findings.yaml with the next F-NNN id")
    p_finding_new.add_argument("--kind", required=True, choices=list(FINDING_KINDS))
    p_finding_new.add_argument("--severity", required=True, choices=list(FINDING_SEVERITIES))
    p_finding_new.add_argument("text", help="one sentence: what is wrong and why it matters")
    p_finding_new.add_argument("--scope", choices=list(FINDING_SCOPES), default=None,
                               help="what the finding is about: code, model, or copy")
    p_finding_new.add_argument("--anchor", default=None, help="path:start-end where the problem is visible")
    p_finding_new.add_argument("--action", default=None, help="one imperative sentence an agent could execute")
    p_anchor = sub.add_parser("anchor", help="one anchor's excerpt, or repair drifted anchors")
    p_anchor.add_argument(
        "at", nargs="?",
        help="anchor as `path:start-end`; with --fix/--suggest-symbols, a node id",
    )
    p_anchor.add_argument(
        "--fix", action="store_true",
        help="rewrite drifted anchors whose symbol resolves once (preview; --apply writes)",
    )
    p_anchor.add_argument(
        "--suggest-symbols", dest="suggest_symbols", action="store_true",
        help="propose `symbol:` for each anchor inside one declaration (preview; --apply writes)",
    )
    p_anchor.add_argument(
        "--remap", action="store_true",
        help="shift bare line anchors to where their cited content moved "
             "(preview; --apply writes)",
    )
    p_anchor.add_argument(
        "--since", default=None, metavar="REF",
        help="with --remap: measure the move from REF instead of each node's generated_at",
    )
    p_anchor.add_argument(
        "--from-head", dest="from_head", action="store_true",
        help="with --remap: measure unchanged claims from their HEAD anchor ranges "
             "(useful after a mid-task pivot or a second remap pass over a dirty node)",
    )
    p_anchor.add_argument("--all", action="store_true", help="with --fix/--suggest-symbols/--remap: every node")
    p_anchor.add_argument(
        "--apply", "--write", dest="apply", action="store_true",
        help="write the edits (default: print what would change)",
    )
    p_anchor.add_argument(
        "--force", action="store_true",
        help="edit even when the node file has uncommitted changes",
    )
    sub.add_parser("version", help="runtime and schema versions")

    # C-134: `--json` lives on the top-level parser, so `report --json` read
    # as "no JSON support". Accept it after every (sub-)subcommand too;
    # SUPPRESS keeps a bare `--json` before the subcommand authoritative.
    def add_json_flag(target: argparse.ArgumentParser) -> None:
        target.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                            help="machine-readable output")

    seen_parsers: set[int] = set()

    def walk(action: argparse.Action) -> None:
        choices = getattr(action, "choices", None)
        if not isinstance(choices, dict):
            return
        for child in choices.values():
            if id(child) in seen_parsers:
                continue
            seen_parsers.add(id(child))
            add_json_flag(child)
            for child_action in child._actions:
                walk(child_action)

    for action in parser._actions:
        walk(action)
    return parser


def deployed_runtime_version(path: Path) -> str | None:
    """The RUNTIME_VERSION a copied ariadne.py declares, read but never executed."""
    try:
        match = DEPLOYED_RUNTIME_RE.search(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return match.group(1) if match else None


def skill_runtime_version(path: Path) -> str | None:
    """The `runtime:` key of a skill copy's frontmatter, when it declares one."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            return None
        match = re.match(r"runtime\s*:\s*(\S+)\s*$", line)
        if match:
            return match.group(1)
    return None


def version_tuple(text: str | None) -> tuple[int, ...] | None:
    try:
        return tuple(int(part) for part in str(text or "").split("."))
    except ValueError:
        return None


def _at_least(version: tuple[int, ...], minimum: tuple[int, ...]) -> bool:
    """Version comparison that pads the shorter side (0.15 counts as 0.15.0)."""
    width = max(len(version), len(minimum))
    return version + (0,) * (width - len(version)) >= minimum + (0,) * (width - len(minimum))


def deployed_copies(repo: Path) -> list[dict]:
    """Versioned copies of the runtime and skill a consumer may actually run.

    The pane always runs this file; a repo's agents run the mirror at
    scripts/ariadne.py and read a skill copy under .agents/skills. Only files
    that exist are returned: a copy that was never installed is not drift.
    """
    copies: list[dict] = []
    seen: set[Path] = set()

    def add(kind: str, path: Path, global_: bool, version: str | None) -> None:
        resolved = path.resolve()
        if resolved in seen:
            return
        seen.add(resolved)
        copies.append({"kind": kind, "path": path, "global": global_, "version": version})

    mirror = repo / "scripts" / "ariadne.py"
    if mirror.is_file():
        add("mirror", mirror, False, deployed_runtime_version(mirror))
    for path, global_ in (
        (repo / ".agents" / "skills" / "ariadne" / "SKILL.md", False),
        (repo / ".claude" / "skills" / "ariadne" / "SKILL.md", False),
        (Path.home() / ".agents" / "skills" / "ariadne" / "SKILL.md", True),
        (Path.home() / ".claude" / "skills" / "ariadne" / "SKILL.md", True),
    ):
        if path.is_file():
            add("skill", path, global_, skill_runtime_version(path))
    return copies


def discover_ariadne_source(repo: Path) -> Path | None:
    """The ariadne source checkout when it is discoverable, else None.

    Three honest paths: this file may be the source's plugin runtime (the pane
    runs that copy); the repo may be the source checkout; or the source may sit
    beside the repo as a sibling. `scripts/sync.mjs` + `plugin/runtime/ariadne.py`
    mark a source checkout. C-140: the stale-copy warning needs the path to be
    actionable from a consumer repo.
    """
    def is_source(path: Path) -> bool:
        return (
            (path / "scripts" / "sync.mjs").is_file()
            and (path / "plugin" / "runtime" / "ariadne.py").is_file()
        )

    try:
        for ancestor in Path(__file__).resolve().parents:
            if is_source(ancestor):
                return ancestor
        repo_resolved = repo.resolve()
    except (OSError, RuntimeError):
        repo_resolved = repo
    if is_source(repo_resolved):
        return repo_resolved
    try:
        for sibling in sorted(repo_resolved.parent.iterdir()):
            if sibling.is_dir() and is_source(sibling):
                return sibling
    except (OSError, RuntimeError):
        pass
    return None


def display_path(path: Path, repo: Path) -> str:
    """A copy's path for warnings: repo-relative, then ~/, then absolute."""
    resolved = path.resolve()
    for base, prefix in ((repo, ""), (Path.home(), "~/")):
        try:
            return prefix + resolved.relative_to(base.resolve()).as_posix()
        except ValueError:
            continue
    return str(resolved)


def version_payload(repo: Path, model_dir: Path) -> dict:
    """Runtime versions, deployed copies, and the model's schema when present.

    `version` is how an agent checks which runtime it is about to trust, so it
    must answer outside a mapped repo and without loading a model.
    """
    model_schema = None
    model_path = model_dir / "model.yaml"
    if model_path.is_file():
        config = load_yaml(model_path)
        if isinstance(config, dict):
            declared = config.get("schema", config.get("version", SCHEMA_VERSION))
            try:
                model_schema = int(declared)
            except (TypeError, ValueError):
                fail(f"{model_path}: schema/version must be an integer, got {declared!r}")
    payload = {"runtime": RUNTIME_VERSION, "schema": SCHEMA_VERSION, "model_schema": model_schema,
               "mirror": None, "skill": []}
    for copy_ in deployed_copies(repo):
        entry = {"path": str(copy_["path"]), "version": copy_["version"]}
        if copy_["kind"] == "mirror":
            payload["mirror"] = entry
        else:
            payload["skill"].append(entry)
    return payload


def print_version(payload: dict, repo: Path) -> None:
    print(f"ariadne {RUNTIME_VERSION} (schema {SCHEMA_VERSION})")
    if payload["mirror"] is not None:
        path = display_path(Path(payload["mirror"]["path"]), repo)
        print(f"  mirror {path}: {payload['mirror']['version'] or 'unknown version'}")
    for skill in payload["skill"]:
        print(f"  skill {display_path(Path(skill['path']), repo)}: {skill['version'] or 'unknown version'}")


def _report_writer_failure_path(args: argparse.Namespace, message: str) -> str | None:
    """The report file a write command died on, for a `report check` hint.

    Only the report-writing commands get the pointer, and only when the error
    already names a file inside `reports/`: a node or findings failure is a
    different problem.
    """
    writes_reports = getattr(args, "command", None) in {"disposition", "lock"} or (
        getattr(args, "command", None) == "stamp" and getattr(args, "report", None)
    )
    if not writes_reports or "report check" in message:
        return None
    match = re.search(r"(\S*reports/\S+\.ya?ml)", message)
    return match.group(1) if match else None


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    try:
        if not repo.is_dir():
            fail(f"repository root does not exist: {repo}")
        model_dir = Path(args.model).resolve() if args.model else repo / "system"
        if args.command == "version":
            payload = version_payload(repo, model_dir)
            if args.json:
                print(json.dumps(payload, indent=2))
            else:
                print_version(payload, repo)
            return 0
        if args.command == "init":
            return init_command(repo, model_dir, args)
        checking = (
            args.command == "report"
            and getattr(args, "report_command", None) == "check"
        )
        if checking and getattr(args, "target", None):
            # A report file that does not parse would abort the model load, so
            # `report check` diagnoses it before the model is read; when it
            # parses, the structural pass runs in dispatch with the model. An
            # id target resolves to its file by the `id:` line.
            target = str(args.target)
            path = (
                resolve_report_path(repo, model_dir, target)
                if _pathish(target)
                else find_report_file(model_dir, target)
            )
            if path is not None and diagnose_report_yaml(path):
                return 1
        try:
            model = load_model(repo, model_dir)
        except AriError as exc:
            if checking:
                # A different report than the target may be the broken one;
                # the loader's error names the file, so diagnose it properly.
                match = re.search(r"(\S*reports/\S+\.ya?ml)", str(exc))
                if match and diagnose_report_yaml(Path(match.group(1))):
                    return 1
            raise
        return dispatch(args, repo, model)
    except AriError as exc:
        message = str(exc)
        report_path = _report_writer_failure_path(args, message)
        if report_path is not None:
            message += f"; run `ariadne report check {report_path}`"
        print(f"ariadne: {message}", file=sys.stderr)
        return 2


WARNING_KINDS = (
    (re.compile(r"-claim budget"), "claim-budget warnings"),
    (re.compile(r": anchor drifted: "), "anchor drift warnings"),
    (re.compile(r"in-progress but \d+ commit\(s\) landed since base"), "in-progress reports past their base"),
    (re.compile(r": key \S+ is in \d+/\d+ locale files"), "keys missing from some locale files"),
)
WARNING_COLLAPSE_AT = 4


def collapse_warnings(warnings: list[str], *, verbose: bool) -> tuple[list[str], list[tuple[str, int]]]:
    """C-078: count repetitive advisory warnings so errors and the summary stay visible.

    Only the known high-volume kinds collapse, and only from WARNING_COLLAPSE_AT
    entries; every other warning is printed in full. `--json` is unaffected.
    """
    if verbose:
        return list(warnings), []
    buckets: dict[str, list[str]] = {}
    for warning in warnings:
        label = next((label for pattern, label in WARNING_KINDS if pattern.search(warning)), None)
        if label is not None:
            buckets.setdefault(label, []).append(warning)
    collapsed = {label for label, items in buckets.items() if len(items) >= WARNING_COLLAPSE_AT}
    listed = [
        warning for warning in warnings
        if next((label for pattern, label in WARNING_KINDS if pattern.search(warning)), None) not in collapsed
    ]
    return listed, [(label, len(buckets[label])) for _pattern, label in WARNING_KINDS if label in collapsed]


def dispatch(args: argparse.Namespace, repo: Path, model: Model) -> int:
    command = args.command
    selection = select_report(repo, model.reports, getattr(args, "report", None))

    def finalize_impact(payload: dict, change: Change, context: dict) -> dict:
        payload["scope"] = context["scope"]
        selected_selection = context.get("report") or {}
        selected_report = selected_selection.get("report") or {}
        payload["report"] = selected_report.get("id")
        payload["report_selection"] = {
            key: selected_selection.get(key)
            for key in ("reason", "ambiguous", "alternatives", "unresolved", "previous", "previous_head")
            if key in selected_selection
        } if context.get("report") else None
        payload["task_range"] = report_spec(selected_report)
        return payload

    if command == "version":  # handled before the model loads; kept for direct callers
        payload = version_payload(repo, model.dir)
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print_version(payload, repo)
        return 0

    if command == "list":
        for node in model.nodes:
            if is_retired(node):
                continue
            print(f"{node['id']:<32} {str(node.get('l0', '')).strip()[:90]}")
        return 0

    if command == "json":
        print(json.dumps(model_payload(model, selection), indent=2, default=str))
        return 0

    if command == "anchor":
        if (
            getattr(args, "fix", False)
            or getattr(args, "suggest_symbols", False)
            or getattr(args, "remap", False)
        ):
            return anchor_command(repo, model, args)
        if not str(getattr(args, "at", "") or "").strip():
            fail(
                "pass an anchor `path:start-end`, or "
                "`--fix` / `--suggest-symbols` / `--remap` with a node id or --all"
            )
        print(json.dumps(anchor_payload(repo, args.at), indent=2, default=str))
        return 0

    if command == "show":
        node = next((item for item in model.nodes if item["id"] == args.id), None)
        if node is None:
            fail(f"no node with id {args.id}")
        print(show_node(node, model))
        return 0

    if command == "status":
        rows = status_rows(repo, model)
        total_modeled = sum(row[1] for row in rows)
        total_files = sum(row[2] for row in rows)
        print(f"  {'package':<18}{'modeled':>10}{'claims':>8}   coverage")
        for name, modeled, files, claims in rows:
            bar = "#" * round(12 * modeled / files) if modeled else "-"
            print(f"  {name:<18}{f'{modeled}/{files}':>10}{claims:>8}   {bar}")
        percent = total_modeled / total_files * 100 if total_files else 0
        print(f"\n  {total_modeled}/{total_files} files modeled ({percent:.0f}%). "
              "Everything else is a blind spot the model is honest about.")
        return 0

    if command in {"verify", "health"}:
        report = verify_model(repo, model)
        # C-055: when the selected report is still open, verify also says how
        # its task review stands. It is informational and never moves the exit
        # code; a done/abandoned report owes no review line at all. The pane's
        # health poll does not read it, so the extra impact pass stays on the
        # explicit verify path.
        task_review = None
        selected = selection.get("report")
        if command == "verify" and isinstance(selected, dict) and selected.get("status") not in {"done", "abandoned"}:
            task_review = task_review_summary(repo, model, selected)
        if task_review is not None:
            report["task_review"] = task_review
        # C-113: the same partition for warnings — a new overage should not
        # hide inside "23 claim-budget warnings".
        since_note = None
        if getattr(args, "since", None) is not None and command == "verify":
            since_ref, base_model, since_note = since_base_model(repo, model, args, selection)
            if since_ref is None:
                fail("--since needs a ref, or --report <id> to use its base")
            if base_model is not None:
                base_verify = verify_model(repo, base_model)
                base_warnings = base_verify["warnings"]
                base_error_set = set(base_verify["errors"])
                new, preexisting, resolved = partition_by_key(
                    report["warnings"], base_warnings, warning_subject
                )
                report["since"] = since_ref
                # C-172: self-resolving stamp reminders are listed apart.
                report["new_warnings"] = [w for w in new if not is_stamp_reminder(w)]
                report["new_reminders"] = [w for w in new if is_stamp_reminder(w)]
                report["preexisting_warnings"] = preexisting
                report["resolved_warnings_count"] = resolved
                # C-216: partition structural errors against base so a pre-existing
                # foreign report error does not poison every subsequent `--report` exit.
                new_errors = [err for err in report["errors"] if err not in base_error_set]
                preexisting_errors = [err for err in report["errors"] if err in base_error_set]
                report["new_errors"] = new_errors
                report["preexisting_errors"] = preexisting_errors
                # C-182/C-216: a report-scoped run exits on what the report owes.
                if getattr(args, "report", None):
                    target_report = selection.get("report")
                    target_id = target_report.get("id") if isinstance(target_report, dict) else None
                    owed_errors = [
                        err for err in report["errors"]
                        if err not in base_error_set or _is_report_error(err, target_id)
                    ]
                    foreign_preexisting = [
                        err for err in preexisting_errors if not _is_report_error(err, target_id)
                    ]
                    scope = report_scope(
                        repo, model, target_report, report["new_warnings"],
                        owed_errors=owed_errors, preexisting_errors=foreign_preexisting,
                    )
                    if scope is not None:
                        report["report_scope"] = scope
                        if owed_errors:
                            report["exit_code"] = 1
                        else:
                            report["exit_code"] = 3 if scope["owed"] else 0
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            for line in report["info"]:
                print(f"  {line}")
            if task_review is not None:
                print(
                    f"  {task_review['report']} review: "
                    f"{task_review['required_answered']}/{task_review['required_total']} required answered"
                )
            for node_id, files in sorted(report["stale"].items()):
                detail = report.get("stale_detail", {}).get(node_id, {})
                parts = [
                    f"{len(detail.get('committed') or [])} committed",
                    f"{len(detail.get('worktree') or [])} uncommitted",
                ]
                suffix = ", ".join(part for part in parts if not part.startswith("0 "))
                print(
                    f"  NEEDS REVIEW {node_id}: {len(files)} file(s) changed since generation"
                    + (f" ({suffix})" if suffix else "")
                )
            if report.get("since") is not None:
                new_warnings = report["new_warnings"]
                if new_warnings:
                    print(f"  new since {report['since']}:")
                    for warning in new_warnings[:25]:
                        print(f"  warn: {warning}")
                    if len(new_warnings) > 25:
                        print(f"  warn: … +{len(new_warnings) - 25} more")
                else:
                    print(f"  0 new warnings since {report['since']}")
                print_reminders(
                    report["new_reminders"], "  ", "warn: ", verbose=bool(getattr(args, "verbose", False))
                )
                preexisting = report["preexisting_warnings"]
                listed, counted = collapse_warnings(preexisting, verbose=bool(getattr(args, "verbose", False)))
                for warning in listed:
                    print(f"  warn: {warning}")
                for label, count in counted:
                    print(f"  warn: {count} {label} pre-existing; `verify -v` lists them")
                if report["resolved_warnings_count"]:
                    print(f"  {report['resolved_warnings_count']} warning(s) resolved since {report['since']}")
            elif since_note:
                print(f"  note: {since_note}")
            else:
                listed, counted = collapse_warnings(report["warnings"], verbose=bool(getattr(args, "verbose", False)))
                for warning in listed:
                    print(f"  warn: {warning}")
                for label, count in counted:
                    print(f"  warn: {count} {label}; `verify -v` lists them")
            for error in report["errors"]:
                print(f"  error: {error}")
            if report["status"] == "ok":
                print("\nok: every anchor resolves, every surface exists, nothing needs review")
            elif report["status"] == "needs-review":
                print("\nneeds review: structure is valid, but nodes above changed since their generated_at")
            if report.get("report_scope") is not None:
                print_report_scope(report["report_scope"], int(report["exit_code"]))
        return int(report["exit_code"])

    if command == "stamp":
        report_id = getattr(args, "report", None)
        if report_id:
            if (
                getattr(args, "nodes", None) or getattr(args, "all", False)
                or getattr(args, "pending", False) or getattr(args, "clear_pending", False)
            ):
                fail("pass --report alone, or a node/--all")
            selected = selection.get("report")
            if not isinstance(selected, dict):
                fail(f"no report with id {report_id!r}")
            return stamp_report(repo, model, selected, getattr(args, "at", None), args)
        if getattr(args, "allow_dirty", False):
            fail("--allow-dirty only applies to `stamp --report`")
        return stamp_command(repo, model, args)

    if command == "lock":
        return lock_command(repo, model, selection["report"], args)

    if command == "reconcile":
        return reconcile_command(repo, model, selection["report"], args)

    if command == "lint":
        report = verify_model(repo, model)
        payload = lint_model(repo, model, report)
        # C-218: when linting a specific open report, flag dispositions for
        # items that left its diff (e.g. reverted files).
        if getattr(args, "report", None):
            target_report = selection.get("report")
            if isinstance(target_report, dict) and target_report.get("status") in {"in-progress", "partial"}:
                orphaned = orphaned_dispositions(repo, model, target_report)
                if orphaned:
                    report_id = str(target_report.get("id") or "report")
                    payload["issues"].append({
                        "check": "orphaned-disposition",
                        "target": report_id,
                        "message": (
                            f"{len(orphaned)} disposition(s) no longer in diff ({_listed(orphaned)}); "
                            f"run `ariadne disposition --report {report_id} --prune`"
                        ),
                        "severity": "warning",
                    })
                    payload["counts"]["orphaned-disposition"] = payload["counts"].get("orphaned-disposition", 0) + 1
                    payload["ok"] = False
        # C-102/C-118/C-122/C-126/C-132: "did my change add one" must be
        # answerable from the output itself, so partition against the
        # committed baseline whenever a ref is named.
        since_note = None
        if getattr(args, "since", None) is not None or getattr(args, "report", None):
            since_ref, base_model, since_note = since_base_model(repo, model, args, selection)
            if since_ref is None:
                fail("--since needs a ref, or --report <id> to use its base")
            if base_model is not None:
                base_verify = verify_model(repo, base_model)
                base_payload = lint_model(repo, base_model, base_verify)
                base_error_set = set(base_verify["errors"])
                new, preexisting, resolved = partition_by_key(
                    payload["issues"], base_payload["issues"], lint_issue_key
                )
                payload["since"] = since_ref
                # C-172: self-resolving stamp reminders get their own list so
                # the issues a change added are not buried under them.
                payload["new_issues"] = [issue for issue in new if not lint_reminder(issue)]
                payload["new_reminders"] = [issue for issue in new if lint_reminder(issue)]
                payload["preexisting_issues"] = preexisting
                payload["resolved_count"] = resolved
                new_errors = [err for err in payload["errors"] if err not in base_error_set]
                preexisting_errors = [err for err in payload["errors"] if err in base_error_set]
                payload["new_errors"] = new_errors
                payload["preexisting_errors"] = preexisting_errors
                # C-182/C-216: a report-scoped run exits on what the report owes.
                if getattr(args, "report", None):
                    target_report = selection.get("report")
                    target_id = target_report.get("id") if isinstance(target_report, dict) else None
                    owed_errors = [
                        err for err in payload["errors"]
                        if err not in base_error_set or _is_report_error(err, target_id)
                    ]
                    foreign_preexisting = [
                        err for err in preexisting_errors if not _is_report_error(err, target_id)
                    ]
                    owed_new = [
                        issue for issue in payload["new_issues"]
                        if issue.get("check") not in ADVISORY_LINT_CHECKS
                    ]
                    scope = report_scope(
                        repo, model, target_report, owed_new,
                        owed_errors=owed_errors, preexisting_errors=foreign_preexisting,
                    )
                    if scope is not None:
                        payload["report_scope"] = scope
        exit_code = 0 if payload["ok"] else 1
        if payload.get("report_scope") is not None:
            exit_code = 1 if payload["report_scope"]["owed"] else 0
        payload["exit_code"] = exit_code
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            for error in payload["errors"]:
                print(f"  error: {error}")
            if payload.get("since") is not None:
                new = payload["new_issues"]
                reminders = payload["new_reminders"]
                if new:
                    print(f"new since {payload['since']}:")
                    for issue in new[:30]:
                        target = f"{issue['target']}: " if issue["target"] else ""
                        print(f"  {issue['check']}: {target}{issue['message']}")
                    if len(new) > 30:
                        print(f"  … +{len(new) - 30} more")
                else:
                    print(f"0 new since {payload['since']}")
                print_reminders(
                    [str(issue["message"]) for issue in reminders], "  ", "verify: ",
                    verbose=bool(getattr(args, "verbose", False)),
                )
                preexisting = payload["preexisting_issues"]
                if preexisting and getattr(args, "verbose", False):
                    print("pre-existing:")
                    for issue in preexisting:
                        target = f"{issue['target']}: " if issue["target"] else ""
                        print(f"  {issue['check']}: {target}{issue['message']}")
                elif preexisting:
                    print(f"  {len(preexisting)} pre-existing issue(s); `lint -v` lists them")
                if payload["resolved_count"]:
                    print(f"  {payload['resolved_count']} issue(s) resolved since {payload['since']}")
            else:
                if since_note:
                    print(f"  note: {since_note}")
                for issue in payload["issues"]:
                    target = f"{issue['target']}: " if issue["target"] else ""
                    print(f"  {issue['check']}: {target}{issue['message']}")
            if payload["ok"]:
                print("\nok: no lint issues")
            else:
                parts = []
                if payload["errors"]:
                    parts.append(f"{len(payload['errors'])} structural error(s)")
                if payload["issues"]:
                    summary = ", ".join(f"{count} {check}" for check, count in payload["counts"].items())
                    tail = f"{len(payload['issues'])} lint issue(s) ({summary})"
                    if payload.get("new_issues") is not None:
                        tail += f"; {len(payload['new_issues'])} new since {payload['since']}"
                        if payload["new_reminders"]:
                            tail += f" (+{len(payload['new_reminders'])} stamp reminder(s))"
                    parts.append(tail)
                print("\n" + "; ".join(parts))
            if payload.get("report_scope") is not None:
                print_report_scope(payload["report_scope"], exit_code)
        return exit_code

    if command == "findings":
        status = args.status
        if status is not None and status not in FINDING_STATUSES:
            fail(f"unknown finding status {status!r}; expected one of {', '.join(FINDING_STATUSES)}")
        scope = args.scope
        if scope is not None and scope not in FINDING_SCOPES:
            fail(f"unknown finding scope {scope!r}; expected one of {', '.join(FINDING_SCOPES)}")
        rows = list(model.findings)
        if args.open:
            rows = [finding for finding in rows if finding.get("status") in {"open", "confirmed"}]
        if status is not None:
            rows = [finding for finding in rows if finding.get("status") == status]
        if scope is not None:
            rows = [finding for finding in rows if finding.get("scope") == scope]
        if args.json:
            print(json.dumps(rows, indent=2, default=str))
        else:
            for finding in rows:
                marker = ""
                if finding.get("action_status") == "disputed":
                    marker = " [action disputed]"
                    note = str(finding.get("action_note") or "").strip()
                    if note:
                        marker = f" [action disputed: {note[:70]}]"
                print(
                    f"  {str(finding.get('id')):<7}{str(finding.get('severity')):<7}"
                    f"{str(finding.get('status')):<10}{str(finding.get('scope') or '-'):<6}"
                    f"{str(finding.get('kind')):<14}{str(finding.get('text') or '')[:90]}"
                    f"{marker}"
                )
            if not rows:
                print("no findings match")
        return 0

    if command == "finding":
        if getattr(args, "finding_command", None) == "new":
            return finding_new(repo, model, args)
        fail("pass `finding new --kind <k> --severity <s> \"<text>\"`")

    if command == "decisions":
        status = args.status
        if status is not None and status not in {"decided", "open", "superseded"}:
            fail(f"unknown decision status {status!r}; expected decided, open, or superseded")
        rows = list(model.decisions)
        if args.open:
            rows = [decision for decision in rows if decision.get("status") == "open"]
        if status is not None:
            rows = [decision for decision in rows if decision.get("status") == status]
        if args.json:
            print(json.dumps(rows, indent=2, default=str))
        else:
            for decision in rows:
                print(
                    f"  {str(decision.get('id')):<7}{str(decision.get('status')):<11}"
                    f"{str(decision.get('source')):<7}{str(decision.get('domain') or '-'):<8}"
                    f"{str(decision.get('text') or '')[:90]}"
                )
            if not rows:
                print("no decisions match")
        return 0

    if command == "disposition":
        if args.prune:
            if (
                args.reaffirm_stale or args.clear or args.status or args.note
                or args.item or args.items_from or args.items_file
            ):
                fail("--prune takes no --item, --items-from, --items-file, --status, --note, --clear, or --reaffirm-stale")
            selected_report = selection.get("report")
            if not isinstance(selected_report, dict):
                fail(f"no report with id {args.report!r}")
            change, context = resolve_scope(repo, model, args.scope, args.report, None)
            payload, pruned = prune_dispositions(repo, model, selected_report, change)
            finalize_impact(payload, change, context)
            rewrote = report_source(model, selected_report) if pruned else None
            if args.json:
                payload = {**payload, "pruned": pruned}
                if rewrote is not None:
                    payload["rewrote"] = display_path(rewrote, repo)
                print(json.dumps(payload, indent=2, default=str))
            else:
                for item in pruned:
                    print(f"pruned {item}")
                if rewrote is not None:
                    print(report_rewrite_notice(repo, rewrote))
                else:
                    print("no orphaned dispositions to prune")
                print_review_tail(payload["review"], full=False)
            return 0
        if args.reaffirm_stale:
            if (
                args.clear or args.status or args.note or args.item
                or args.items_from or args.items_file or args.prune
            ):
                fail("--reaffirm-stale takes no --item, --items-from, --items-file, --status, --note, --clear, or --prune")
            selected_report = selection.get("report")
            if not isinstance(selected_report, dict):
                fail(f"no report with id {args.report!r}")
            change, context = resolve_scope(repo, model, args.scope, args.report, None)
            payload, reaffirmed = reaffirm_dispositions(repo, model, selected_report, change)
            finalize_impact(payload, change, context)
            rewrote = report_source(model, selected_report) if reaffirmed else None
            if args.json:
                payload = {**payload, "reaffirmed": reaffirmed}
                if rewrote is not None:
                    payload["rewrote"] = display_path(rewrote, repo)
                print(json.dumps(payload, indent=2, default=str))
            else:
                for item in reaffirmed:
                    print(f"reaffirmed {item}")
                if rewrote is not None:
                    print(report_rewrite_notice(repo, rewrote))
                else:
                    print("no stale answers to reaffirm")
                print_review_tail(payload["review"], full=False)
            return 0
        # C-138/C-153: a repeated --status/--note either repeats one value
        # (a group answer), pairs by position, or comes from --items-file;
        # any other shape fails before the report is read or written.
        answers = disposition_answers(args)
        if answers is None:
            statuses = [str(value) for value in (args.status or [])]
            notes = [str(value) for value in (args.note or [])]
            args.status = statuses[0] if statuses else None
            args.note = notes[0] if notes else ""
            if args.clear and args.status is not None:
                fail("use --clear or --status, not both")
            if not args.clear and args.status is None:
                fail("--status is required unless --clear")
        selected_report = selection.get("report")
        if not isinstance(selected_report, dict):
            fail(f"no report with id {args.report!r}")
        change, context = resolve_scope(repo, model, args.scope, args.report, None)
        if answers is not None:
            selected_items = [key for key in answers if key]
        else:
            items = list(args.item or [])
            if args.items_from is not None:
                items.extend(read_answer_lines(args.items_from, "--items-from"))
            selected_items = list(dict.fromkeys(
                item for item in (str(raw).strip() for raw in items) if item
            ))
        payload = record_disposition(
            repo, model, selected_report, change,
            selected_items, args.status, args.note, args.clear, answers,
        )
        finalize_impact(payload, change, context)
        rewrote = report_source(model, selected_report)
        if args.json:
            payload["rewrote"] = display_path(rewrote, repo)
            print(json.dumps(payload, indent=2, default=str))
        else:
            if answers is not None:
                print(f"applied {len(selected_items)} per-item answers")
            elif not args.clear and len(selected_items) > 1:
                # The broadcast is the feature for groups; say it out loud so
                # it is never a silent surprise (C-138).
                print(
                    f"applied status {args.status} to {len(selected_items)} items"
                    + (f" with note {args.note[:80]!r}" if args.note else "")
                )
            for item in selected_items:
                if args.clear:
                    print(f"cleared {item}")
                else:
                    item_status = answers[item][0] if answers is not None else args.status
                    print(f"{item}: {REVIEW_STATUS_LABEL.get(item_status, item_status)}")
            print(report_rewrite_notice(repo, rewrote))
            print_review_tail(payload["review"], full=True)
        return 0

    if command == "snapshot":
        return snapshot_command(repo, model, args)

    if command in {"impact", "affected"}:
        if command == "affected":
            spec = getattr(args, "spec", None)
            replacement = "ariadne impact" + (f" {spec}" if spec else "")
            print(
                f"ariadne: `affected` is deprecated; use `{replacement}`",
                file=sys.stderr,
            )
        requested_scope = getattr(args, "scope", None)
        if requested_scope is None:
            selected_for_default = selection.get("report")
            requested_scope = "task" if report_spec(selected_for_default) else "worktree"
            # A locked report's range is finished work; new code edits are a
            # new task, so the default view follows them (C-080).
            if (
                getattr(args, "report", None) is None
                and isinstance(selected_for_default, dict)
                and selected_for_default.get("head")
                and worktree_has_code_change(repo, model)
            ):
                requested_scope = "worktree"
        change, context = resolve_scope(
            repo, model,
            requested_scope,
            getattr(args, "report", None),
            getattr(args, "spec", None),
        )
        selected_report = (context.get("report") or {}).get("report")
        review_change = task_review_change(repo, model, change, selected_report)
        payload = compute_impact(repo, model, change, selected_report, review_change=review_change)
        finalize_impact(payload, change, context)
        if command == "affected":
            payload["hits"] = payload["behaviors"]
            payload["uncovered"] = payload["unmodeled"]
            payload["uncovered_other"] = payload["unmodeled_other"]
            if not args.json:
                print_affected(change, payload, model)
            else:
                print(json.dumps(payload, indent=2, default=str))
            return 0
        if getattr(args, "required_only", False):
            apply_required_only(payload)
        if getattr(args, "evidence", False):
            if not args.json:
                fail("--evidence requires --json")
            payload["evidence"] = worktree_evidence(repo, model, change, payload)
        if args.json:
            print(json.dumps(payload, indent=2, default=str))
        else:
            print_impact(change, payload, model)
        return 0

    if command == "report":
        report_command = getattr(args, "report_command", None)
        if report_command == "check":
            return report_check(repo, model, selection, args)
        if report_command == "new":
            return report_new(repo, model, args)
        if report_command == "close":
            return report_close(repo, model, args)
        if report_command == "set":
            return report_set(repo, model, args)
        selected = selection.get("report")
        counts = model_counts(model)
        payload = {
            "report": selected,
            "reason": selection.get("reason"),
            "ambiguous": selection.get("ambiguous", False),
            "alternatives": selection.get("alternatives", []),
            "unresolved": selection.get("unresolved", []),
            "task_range": report_spec(selected),
            "counts": counts,
            "reports": [{key: value for key, value in report.items() if not key.startswith("_")} for report in model.reports],
        }
        if args.json:
            print(json.dumps(payload, indent=2, default=str))
        else:
            if selected is None:
                print("no reports in this model")
            else:
                print(f"{selected.get('id')}  {selected.get('kind')}  {selected.get('status')}  {selected.get('title')}")
                print(f"  reason: {selection.get('reason')}")
                print(f"  range:  {report_spec(selected)}")
                survey = selected.get("survey") if isinstance(selected, dict) else None
                if isinstance(survey, dict):
                    areas = [area for area in survey.get("areas") or [] if isinstance(area, dict)]
                    status_counts = Counter(str(area.get("status")) for area in areas)
                    detail = ", ".join(f"{count} {status}" for status, count in status_counts.items())
                    print(
                        f"  survey: coverage {survey.get('coverage') or 'unstated'}, "
                        f"{len(areas)} area(s)" + (f" ({detail})" if detail else "")
                    )
                if selection.get("ambiguous"):
                    print(f"  also on this base: {', '.join(selection.get('alternatives') or [])}")
            print(
                f"  model:  {counts['nodes']} nodes, {counts['claims']} claims, {counts['anchors']} anchors, "
                f"{counts['surfaces']} surfaces, {counts['findings']} findings ({counts['findings_open']} open), "
                f"{counts['decisions']} decisions ({counts['decisions_open']} open), {counts['reports']} reports"
            )
            for report in model.reports:
                if report is not selected:
                    print(f"  - {report.get('id')}  {report.get('status')}  {report.get('title')}")
        return 0

    if command == "render":
        report = verify_model(repo, model)
        out = Path(args.out) if args.out else repo / "build" / "ariadne" / "index.html"
        render_html(repo, model, report, out)
        print(f"wrote {out}")
        return 0

    if command == "prompt":
        print(prompt_for(repo, model, args.subsystem))
        return 0

    fail(f"unknown command: {command}")


if __name__ == "__main__":
    raise SystemExit(main())
