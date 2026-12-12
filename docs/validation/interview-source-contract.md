# Interview source and fact transport contract

## B temporal facts

For a B fact with a non-null `time_text`, the model transport must set `value` to null. The parser first validates every source reference, then checks that `time_text` is a non-empty substring of a cited visible dialogue quote. Only after those checks, a KNOWN fact's stored `value` is derived from that exact `time_text`. A non-null transported value is rejected, even when it equals `time_text`; it is never silently overwritten. The original model output remains available through the existing raw-output retention path.

When `time_text` is null, generic scalar fact handling remains unchanged. UNKNOWN and other non-KNOWN statuses keep their existing null value behavior. The system does not infer that an unmarked field is temporal from a case or profile.

Example: if the visible source says `11/10`, send `time_text="11/10"` and `value=null`. The stored KNOWN fact value becomes `11/10`; no year, ISO date, or translation is added.

## B source references

A B dialogue `SourceRef` uses the exact full text of its cited visible turn as `quote`, with the matching visible `turn_id`. Metadata references use an exact non-empty string value from an allowed public metadata field. Knowledge reference quote behavior remains unchanged. These schema constraints make citations reproducible; they do not establish that a generated claim is true or clinically appropriate. Human review remains required.

The schema and local validator still enforce visible source identity and quote checks. This transport change does not establish that any model run will succeed.
