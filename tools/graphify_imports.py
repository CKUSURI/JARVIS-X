"""Graphify symbol_resolution.py subset, modified for indexed Python blobs only."""
import ast
from dataclasses import dataclass
from pathlib import Path
import subprocess

@dataclass(frozen=True)
class ImportedSymbol:
    """A Python imported name that can be used as deterministic resolution evidence."""

    local_name: str
    imported_name: str
    module_stem: str
    source_file: str
    source_location: str

def _module_stem(module_name: str | None) -> str:
    """Return the final module component used to match Graphify source stems."""

    if not module_name:
        return ""
    return module_name.strip(".").split(".")[-1]


def parse_python_import_aliases(path: Path, source: bytes) -> dict[str, ImportedSymbol]:
    """Parse deterministic Python import aliases from one source file.

    Supported forms:
        from helper import transform
        from helper import transform as tx
        from .helper import transform

    The function deliberately does not resolve plain ``import helper`` member
    calls because current raw call records do not preserve the receiver name from
    ``helper.transform()``. That can be added later only after raw call facts are
    extended to include the receiver expression.
    """

    try:
        tree = ast.parse(source)
    except (OSError, SyntaxError):
        return {}

    aliases: dict[str, ImportedSymbol] = {}
    source_file = str(path)

    # Only top-level `from ... import ...` statements count as file-wide
    # evidence. Nested/function-local imports do NOT — they're only valid
    # inside their lexical scope, and our raw-call records don't currently
    # carry enough scope info to match the import site safely. Walking
    # ast.walk(tree) would incorrectly justify calls in other scopes.
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        module_stem = _module_stem(node.module)
        if not module_stem:
            continue
        for alias in node.names:
            if alias.name == "*":
                continue
            local_name = alias.asname or alias.name
            aliases[local_name] = ImportedSymbol(
                local_name=local_name,
                imported_name=alias.name,
                module_stem=module_stem,
                source_file=source_file,
                source_location=f"L{getattr(node, 'lineno', 1)}",
            )

    return aliases


if __name__ == "__main__":
    files = "assistant.py dialogue.py hud.py image_probe.py text_close.py text_plan.py voice_runtime.py voice_activity.py"
    entries = subprocess.check_output(["git", "ls-files", "-s", "-z", "--", *files.split()])
    edges = set()
    for entry in entries.rstrip(b"\0").split(b"\0"):
        metadata, name = entry.decode().split("\t")
        mode, oid, stage = metadata.split()
        if mode not in ("100644", "100755") or stage != "0":
            raise SystemExit("Expected regular indexed sources")
        blob = subprocess.check_output(["git", "cat-file", "blob", oid])
        imports = parse_python_import_aliases(Path(name), blob)
        edges.update((name, item.module_stem) for item in imports.values())
    print("Distinct file/module pairs:", len(edges))
