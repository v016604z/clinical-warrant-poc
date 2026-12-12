# Interview source and fact transport contract

## Summary transport (prompt version v4)

Finalize output uses `summary_claims` as an object with exactly seven required keys: `basic_data`, `main_needs`, `known_facts`, `education`, `information_status`, `handoff`, and `end_reason`. Each value is an array containing zero or one claim. A claim contains `claim_id`, `text`, and `source_refs`; the model does not supply a section field. The parser projects each claim under its key back into the existing summary claim domain type. Empty arrays represent sections with no supported content.

For B, each non-empty claim in the first six sections still requires at least one explicit visible source reference; `end_reason` retains its existing exception. A, A+, and B use the same summary transport shape, while their strategy prompts and source validation remain unchanged. The strict schema constrains the response format but does not guarantee model or API success.

## Temporal precision

`time_precision` is nullable and, when present, is restricted to `year`, `month`, `day`, `relative`, `unknown`, or `datetime`, matching the existing local parser. This does not alter temporal fact validation or stored values.

## B temporal facts

For a B fact with a non-null `time_text`, the model transport must set `value` to null. The parser first validates every source reference, then checks that `time_text` is a non-empty substring of a cited visible dialogue quote. Only after those checks, a KNOWN fact's stored `value` is derived from that exact `time_text`. A non-null transported value is rejected, even when it equals `time_text`; it is never silently overwritten. The original model output remains available through the existing raw-output retention path.

When `time_text` is null, generic scalar fact handling remains unchanged. UNKNOWN and other non-KNOWN statuses keep their existing null value behavior. The system does not infer that an unmarked field is temporal from a case or profile.

Example: if the visible source says `11/10`, send `time_text="11/10"` and `value=null`. The stored KNOWN fact value becomes `11/10`; no year, ISO date, or translation is added.

## B source references

A B dialogue `SourceRef` uses the exact full text of its cited visible turn as `quote`, with the matching visible `turn_id`. Metadata references use an exact non-empty string value from an allowed public metadata field. Knowledge reference quote behavior remains unchanged. These schema constraints make citations reproducible; they do not establish that a generated claim is true or clinically appropriate. Human review remains required.

The schema and local validator still enforce visible source identity and quote checks. This transport change does not establish that any model run will succeed.
