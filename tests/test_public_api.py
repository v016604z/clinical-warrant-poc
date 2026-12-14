"""Public module APIs and supported command-line entry points."""

from importlib.util import find_spec

from clinical_warrant.interfaces.cli import build_parser, main
from clinical_warrant.modules.knowledge_base import (
    CdcQaAdapter,
    CleanedContent,
    GenericJsonlAdapter,
    KnowledgeBaseValidationError,
    KnowledgeChunk,
    KnowledgeDocument,
    PreparationResult,
    QualityIssue,
    QualityPolicy,
    SourceRecord,
    TextCleaner,
    clean_source_record,
    parse_json_object,
    prepare_document,
)


def test_business_module_public_apis_are_available() -> None:
    assert issubclass(KnowledgeBaseValidationError, ValueError)
    assert SourceRecord is not None
    assert CdcQaAdapter is not None
    assert GenericJsonlAdapter is not None
    assert KnowledgeDocument is not None
    assert KnowledgeChunk is not None
    assert CleanedContent is not None
    assert PreparationResult is not None
    assert QualityIssue is not None
    assert QualityPolicy is not None
    assert TextCleaner is not None
    assert callable(clean_source_record) and callable(prepare_document)
    assert parse_json_object('{"kind":"fixture"}') == {"kind": "fixture"}


def test_only_current_business_modules_are_packaged() -> None:
    for module in ("interview", "interview_evaluation", "knowledge_base"):
        assert find_spec(f"clinical_warrant.modules.{module}") is not None
    for module in ("classification", "context_intake", "decision", "evaluation", "window_period_poc"):
        assert find_spec(f"clinical_warrant.modules.{module}") is None


def test_legacy_root_modules_are_removed() -> None:
    for module in ("catalog", "classifier", "cli", "contracts", "evaluation", "warrant"):
        assert find_spec(f"clinical_warrant.{module}") is None


def test_cli_interface_exposes_help_and_version_commands() -> None:
    parser = build_parser()
    assert callable(main)
    assert "--version" in parser.format_help()
    assert "clinical-warrant" in parser.prog
