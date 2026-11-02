from __future__ import annotations

import ast
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1] / "researchapp"
MIXINS = {
    "BookRepositoryMixin": REPOSITORY_ROOT / "book_repository.py",
    "LearningRepositoryMixin": REPOSITORY_ROOT / "learning_repository.py",
    "ProductRepositoryMixin": REPOSITORY_ROOT / "product_repository.py",
}


def _class_node(path: Path, class_name: str) -> ast.ClassDef:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )


def _method_lines(path: Path, class_name: str) -> dict[str, int]:
    return {
        node.name: node.lineno
        for node in _class_node(path, class_name).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def test_repository_mixins_have_disjoint_public_method_surfaces() -> None:
    owners: dict[str, list[str]] = {}
    for class_name, path in MIXINS.items():
        for method_name, line in _method_lines(path, class_name).items():
            if method_name.startswith("_"):
                continue
            owners.setdefault(method_name, []).append(f"{class_name}:{line}")

    collisions = {
        method_name: locations
        for method_name, locations in owners.items()
        if len(locations) > 1
    }
    assert collisions == {}, (
        "Repository mixins must not silently shadow public methods; move each "
        f"domain method to one authoritative mixin. Collisions: {collisions}"
    )


def test_repository_mro_keeps_specialized_domains_before_shared_product_services() -> None:
    repository = _class_node(REPOSITORY_ROOT / "repository.py", "Repository")
    bases = [
        base.id if isinstance(base, ast.Name) else ast.unparse(base)
        for base in repository.bases
    ]
    assert bases == [
        "BookRepositoryMixin",
        "LearningRepositoryMixin",
        "ProductRepositoryMixin",
    ]


def test_product_mixin_retains_unique_version_and_cross_module_boundaries() -> None:
    methods = _method_lines(
        MIXINS["ProductRepositoryMixin"], "ProductRepositoryMixin"
    )
    required = {
        "_resolve_asset_ref",
        "list_notebook_record_versions",
        "get_notebook_record_version",
        "list_question_versions",
        "get_question_version",
        "resolve_document_asset_context",
        "list_page_chat",
        "queue_page_chat",
        "prepare_page_chat_job",
        "finish_page_chat_job",
        "list_assets",
        "global_search",
    }
    assert required <= methods.keys()
