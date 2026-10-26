# Dead Code, Redundant Methods and Cleanup Audit

**Audit Date:** 2026-10-26  
**Target:** `Xbox-Account-Manager` (`src/xbox_manager/`)  
**Scope:** AST analysis, symbol reference count, interface adherence, and performance risks.

---

## 1. Executive Summary

Following the removal of unpaginated methods (`list_accounts`, `search_accounts`) from `AccountService`, the codebase was thoroughly audited across `core/`, `services/`, and `infrastructure/`.

The system exhibits high cohesion and strict typing. However, several redundant aliases, backward-compatibility pass-throughs, and protocol remnants were identified.

---

## 2. Findings by Category

### Category A: Duplicate & Alias Methods (Safe to Consolidate)

| Symbol | Location | Status | Assessment & Recommendation |
|---|---|---|---|
| `get_country_summary()` | `src/xbox_manager/services/account_service.py:94` | **Redundant Alias** | Calls `self._repo.list_distinct_countries()`. Exact duplicate of `list_distinct_countries()`. **Recommendation:** Deprecate or remove `get_country_summary()`, use `list_distinct_countries()` uniformly. |
| `search_and_filter()` | `src/xbox_manager/core/protocols.py:72` & `sqlite_account_repo.py:331` | **Unused Unpaginated Query** | Now that `search_accounts()` was removed from `AccountService`, `search_and_filter()` in `SqliteAccountRepository` is only called by integration tests. It returns unpaginated `list[Account]` with secret blobs. **Recommendation:** Keep for testing or remove from protocol. |

### Category B: Unused DTO Fields & Claims (Dead Attributes)

| Symbol | Location | Status | Assessment & Recommendation |
|---|---|---|---|
| `MicrosoftProfileData.birthdate` | `src/xbox_manager/infrastructure/microsoft/profile_parser.py:16` | **Unused Claim** | Parsed from `AMCSecAuthJWT` but not stored in `Account` entity or SQLite schema. |
| `MicrosoftProfileData.puid` | `src/xbox_manager/infrastructure/microsoft/profile_parser.py:17` | **Unused Claim** | Parsed from JWT but not stored in database. |
| `MicrosoftProfileData.age_group` | `src/xbox_manager/infrastructure/microsoft/profile_parser.py:18` | **Unused Claim** | Parsed from JWT but not mapped to `Account`. |

*Note on Category B:* Keeping these claims in `MicrosoftProfileData` has zero runtime cost and provides valuable domain context if Microsoft identity features expand. Safe to retain as optional fields.

### Category C: Unused Helpers & Utility Functions

| Symbol | Location | Status | Assessment & Recommendation |
|---|---|---|---|
| `parse_iso8601_utc` | `src/xbox_manager/utils/time_utils.py:19` | **Low Usage** | Used only in test suites; application layer relies on SQLite datetime adapter and `datetime.now(UTC)`. |
| `is_fresh` | `src/xbox_manager/utils/time_utils.py:33` | **Low Usage** | Domain view state logic uses `evaluate_view_state()` directly. |

---

## 3. Recommended Actions

1. **Keep `list_distinct_countries()` as canonical**: Remove or alias `get_country_summary()` in `AccountService`.
2. **Repository Protocol Cleanliness**: `search_and_filter_rows()` is the canonical paginated query engine. Consider deprecating `search_and_filter()` in `AccountRepositoryProtocol` to prevent future misuse.
