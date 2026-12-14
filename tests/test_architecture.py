"""Dependency rules for the layered modular monolith."""

import ast
from pathlib import Path


PACKAGE = Path(__file__).parents[1] / "src" / "clinical_warrant"
BUSINESS_MODULES = {"interview", "interview_evaluation", "knowledge_base"}
LEGACY_MODULES = {"classification", "context_intake", "decision", "evaluation", "window_period_poc"}
LEGACY_ROOT_MODULES = {"catalog", "classifier", "cli", "contracts", "evaluation", "warrant"}


def _imports_from_source(source: str, current_module: str):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, ()
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                package = current_module.split(".")[:-1]
                base = package[: len(package) - node.level + 1]
                module = ".".join([*base, *((node.module or "").split("."))]).rstrip(".")
            else:
                module = node.module or ""
            yield module, tuple(alias.name for alias in node.names)


def _imports(path: Path):
    relative = path.relative_to(PACKAGE).with_suffix("")
    current_module = ".".join(["clinical_warrant", *relative.parts])
    yield from _imports_from_source(path.read_text(encoding="utf-8"), current_module)


def _public_api(module: str) -> set[str]:
    path = PACKAGE / "modules" / module / "__init__.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets
        ):
            return set(ast.literal_eval(node.value))
    raise AssertionError(f"{module} has no literal __all__ public API")


def _is_public_cross_import(target: str, imported: str, names: tuple[str, ...]) -> bool:
    return imported == f"clinical_warrant.modules.{target}" and set(names).issubset(_public_api(target))


def _is_own_domain_import(path: Path, imported: str) -> bool:
    relative = path.relative_to(PACKAGE)
    if relative.parts[0] != "modules":
        return False
    own_domain = f"clinical_warrant.modules.{relative.parts[1]}.domain"
    return imported == own_domain or imported.startswith(own_domain + ".")


def test_business_module_set_contains_only_current_modules() -> None:
    actual = {
        path.name for path in (PACKAGE / "modules").iterdir()
        if path.is_dir() and (path / "__init__.py").is_file()
    }
    assert actual == BUSINESS_MODULES


def test_shared_domain_does_not_depend_on_application_or_infrastructure() -> None:
    forbidden = ("clinical_warrant.modules", "clinical_warrant.infrastructure",
                 "clinical_warrant.interfaces", "clinical_warrant.bootstrap")
    domain_packages = [PACKAGE / "shared" / "domain", *((PACKAGE / "modules").glob("*"))]
    domain_files = [
        path
        for package in domain_packages
        for path in (package.rglob("*.py") if package.name != "domain" else package.glob("*.py"))
        if "domain" in path.parts
    ]
    for path in domain_files:
        for imported, _names in _imports(path):
            if not _is_own_domain_import(path, imported):
                assert not imported.startswith(forbidden), f"{path.name} imports {imported}"


def test_interview_domain_does_not_depend_on_http_or_model_sdk() -> None:
    roots = [PACKAGE / "shared" / "domain", PACKAGE / "modules" / "interview" / "domain"]
    forbidden = {"fastapi", "starlette", "httpx", "openai", "uvicorn"}
    for root in roots:
        for path in root.rglob("*.py"):
            for imported, _names in _imports(path):
                assert imported.split(".", 1)[0] not in forbidden, f"{path} imports {imported}"


def test_knowledge_base_domain_exception_is_scoped_to_its_domain() -> None:
    path = PACKAGE / "modules" / "knowledge_base" / "domain" / "policies.py"
    assert _is_own_domain_import(path, "clinical_warrant.modules.knowledge_base.domain.contracts")
    for imported in (
        "clinical_warrant.modules.knowledge_base.domainx",
        "clinical_warrant.modules.knowledge_base.application.preparation",
        "clinical_warrant.modules.knowledge_base.infrastructure.cleaning",
        "clinical_warrant.modules.interview.domain.policy",
    ):
        assert not _is_own_domain_import(path, imported)
    shared = PACKAGE / "shared" / "domain" / "interview_contracts.py"
    assert not _is_own_domain_import(shared, "clinical_warrant.modules.knowledge_base.domain.contracts")


def test_application_does_not_depend_on_infrastructure_or_interfaces() -> None:
    forbidden = ("clinical_warrant.infrastructure", "clinical_warrant.interfaces",
                 "clinical_warrant.bootstrap")
    for module in BUSINESS_MODULES:
        application = PACKAGE / "modules" / module / "application"
        for path in application.rglob("*.py"):
            for imported, _names in _imports(path):
                assert not imported.startswith(forbidden), (
                    f"{module} application {path.name} imports {imported}"
                )


def test_business_modules_do_not_import_each_others_internals() -> None:
    for module in BUSINESS_MODULES:
        root = PACKAGE / "modules" / module
        for path in root.rglob("*.py"):
            for imported, names in _imports(path):
                prefix = "clinical_warrant.modules."
                if not imported.startswith(prefix):
                    continue
                target = imported[len(prefix):].split(".", 1)[0]
                if target != module and target in BUSINESS_MODULES:
                    assert _is_public_cross_import(target, imported, names), (
                        f"{module} imports private path or names from {imported}: {names}"
                    )


def test_source_and_tests_do_not_import_removed_legacy_modules() -> None:
    roots = [PACKAGE, Path(__file__).parent]
    for root in roots:
        for path in root.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            if path == Path(__file__):
                continue
            if root == PACKAGE:
                imports = _imports(path)
            else:
                imports = _imports_from_source(path.read_text(encoding="utf-8"), "tests")
            for imported, _names in imports:
                assert not any(
                    imported == f"clinical_warrant.modules.{name}"
                    or imported.startswith(f"clinical_warrant.modules.{name}.")
                    for name in LEGACY_MODULES
                ), f"{path} imports removed module {imported}"
                assert not any(
                    imported == f"clinical_warrant.{name}"
                    or imported.startswith(f"clinical_warrant.{name}.")
                    for name in LEGACY_ROOT_MODULES
                ), f"{path} imports removed root module {imported}"


def test_import_checker_accepts_public_and_rejects_private_cross_module_imports() -> None:
    allowed = list(_imports_from_source(
        "from clinical_warrant.modules.knowledge_base import KnowledgeDocument",
        "clinical_warrant.modules.interview.application.fake",
    ))
    deep = list(_imports_from_source(
        "from clinical_warrant.modules.knowledge_base.domain.contracts import KnowledgeDocument",
        "clinical_warrant.modules.interview.application.fake",
    ))
    assert allowed == [("clinical_warrant.modules.knowledge_base", ("KnowledgeDocument",))]
    assert _is_public_cross_import("knowledge_base", *allowed[0])
    assert not _is_public_cross_import("knowledge_base", *deep[0])
    private_name = list(_imports_from_source(
        "from clinical_warrant.modules.knowledge_base import private_helper",
        "clinical_warrant.modules.interview.application.fake",
    ))[0]
    assert not _is_public_cross_import("knowledge_base", *private_name)


def test_import_checker_resolves_relative_imports() -> None:
    imports = list(_imports_from_source(
        "from ...knowledge_base import KnowledgeDocument",
        "clinical_warrant.modules.interview.application.fake",
    ))
    assert imports == [("clinical_warrant.modules.knowledge_base", ("KnowledgeDocument",))]
    assert _is_public_cross_import("knowledge_base", *imports[0])
