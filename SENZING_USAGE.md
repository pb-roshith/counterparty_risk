# Senzing Usage in the Counterparty Risk Platform

This note covers which attributes we send to Senzing for entity matching, and which Senzing classes and functions the backend calls. All code references are under `backend/app`.

## 1) Attributes sent to Senzing for matching

Senzing decides matches itself, using its own feature scoring. Our code does not set weights or thresholds. It only supplies the attributes below.

| Senzing feature | Fields                                                                                                                                  | Role                                               |
| --------------- | --------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| Name            | `NAME_ORG` (organizations), `NAME_FULL` (persons), `NAME_TYPE`                                                                    | Fuzzy name match                                   |
| Address         | `ADDR_TYPE`, `ADDR_LINE1`, `ADDR_LINE2`, `ADDR_CITY`, `ADDR_STATE`, `ADDR_POSTAL_CODE`, `ADDR_COUNTRY` (or `ADDR_FULL`) | Shared address gives a relationship                |
| National ID     | `NATIONAL_ID_NUMBER`, `NATIONAL_ID_COUNTRY`, `NATIONAL_ID_TYPE` (company registration)                                            | Strong identity attribute                          |
| LEI             | `LEI_NUMBER`                                                                                                                          | Strong identity attribute                          |
| Tax ID          | `TAX_ID_TYPE`, `TAX_ID_NUMBER`, `TAX_ID_COUNTRY` (GSTIN, UEN, VAT, TRN)                                                           | Strong identity attribute                          |
| DUNS            | `DUNS_NUMBER`                                                                                                                         | Identifier                                         |
| Contact         | `PHONE_NUMBER`, `EMAIL_ADDRESS`, `WEBSITE_ADDRESS`, `LINKEDIN`                                                                  | Shared contact gives a link                        |
| Registration    | `REGISTRATION_DATE`, `REGISTRATION_COUNTRY`                                                                                         | Supporting evidence                                |
| Account         | `ACCOUNT_DOMAIN`, `ACCOUNT_NUMBER`                                                                                                  | Account link                                       |
| Other ID        | `OTHER_ID_TYPE`, `OTHER_ID_NUMBER`                                                                                                  | Customer reference and the OpenSanctions record ID |
| Record meta     | `DATA_SOURCE`, `RECORD_ID`, `RECORD_TYPE` (`ORGANIZATION` or `PERSON`)                                                        | Identity of the record                             |

The generic mapped-source path in `entity_resolution/providers.py` (`_mapped_record`) sends `NAME_FULL`, `LEI`, `REGISTRATION_NUMBER` and `COUNTRY`, plus any fields in `SENZING_SOURCE_MAPPINGS_JSON`. The last three are not standard Senzing feature names, so they may not be indexed unless the Senzing config maps them.

### How Senzing's result is used

Senzing returns a match outcome as `MATCH_LEVEL_CODE`. The three codes mean different things:

| Code                 | Meaning                                                                                                                                                                    | What it implies                                                                                                              | Typical evidence                                                                                                                                         |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `RESOLVED`         | Senzing is confident the records describe the **same real-world entity**, so it merges them into one resolved entity.                                                | One legal entity appearing in more than one record, such as a branch or a duplicate listing.                                 | Matching or very similar name together with the same strong identifiers (registration number, LEI, tax ID, DUNS) and usually the same address.           |
| `POSSIBLY_SAME`    | The records **may be the same entity**, but something is missing or conflicts, so Senzing does not merge them. It keeps them separate and flags the pair for review. | A likely duplicate that needs an analyst's judgement.                                                                        | A similar name plus some agreeing attributes (the same office or phone) while another attribute disagrees (for example a different registration number). |
| `POSSIBLY_RELATED` | The records are **different entities that share something**. They are linked, not merged.                                                                            | A real-world connection, such as shared premises, contact or account. This is the main source of relationships in the graph. | Different names with a shared address, phone, website, account or business ID.                                                                           |

Reading the three together: `RESOLVED` is an identity decision (same entity), `POSSIBLY_SAME` is an identity question (maybe the same entity), and `POSSIBLY_RELATED` is a connection (different entities that are linked). The platform treats all three as evidence that Senzing relates the pair. A stronger level gives the relationship a higher confidence (factors 1.0, 0.95 and 0.9 in `relationship_discovery/rules.py`).

Senzing also returns a `MATCH_KEY` and an `ERRULE_CODE`:

- `MATCH_KEY` lists what agreed and what conflicted. `+` means the feature agreed and `-` means it conflicted. For example, `+NAME+ADDRESS-DOB` means the names and addresses agreed and the dates of birth conflicted.
- `ERRULE_CODE` is the entity-resolution rule that produced the match.

`relationship_discovery/discovery.py` maps match-key tokens to relationship types:

| Token      | Code |
| ---------- | ---- |
| ADDRESS    | A-01 |
| PHONE      | A-03 |
| WEBSITE    | A-04 |
| EMAIL      | A-05 |
| TAX_ID     | A-06 |
| LEI_NUMBER | A-07 |
| ACCT_NUM   | A-08 |

Senzing says that two entities are related and why. It cannot say what the relationship is. The rules in `relationship_discovery/rules.py` read the stored source evidence for each Senzing-confirmed pair and decide the relationship type.

## 2) Senzing classes and functions used

### Setup (`main.py`)

- `senzing_core.SzAbstractFactoryCore("CounterpartyRisk", config_json)`
- `factory.create_engine()`, which returns an `SzEngine`
- Config calls: `config.get_data_source_registry()` and `config.register_data_source(source)`

The provider is chosen with the `SENZING_PROVIDER` environment variable. When it is not `senzing`, a mock provider is used.

### Engine calls (`entity_resolution/providers.py`)

| Method                                                                                  | Purpose                                                |
| --------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `add_record(data_source, record_id, json)`                                            | Load or resolve a record                               |
| `get_record(data_source, record_id)`                                                  | Fetch the stored record, or check whether it exists    |
| `delete_record(data_source, record_id)`                                               | Remove a record                                        |
| `get_entity_by_record_id(ds, rid, flags)`                                             | Look up the resolved entity for a record               |
| `get_entity_by_entity_id(id)`                                                         | Fetch the entity, its records and `RELATED_ENTITIES` |
| `search_by_attributes(json, flags)`                                                   | Search by attributes                                   |
| `find_network_by_record_id([(ds, rid)], max_degrees, build_out, max_entities, flags)` | Find related record pairs around a record              |

### Flags and errors

- `SzEngineFlags`:
  - `SZ_SEARCH_INCLUDE_RESOLVED`
  - `SZ_SEARCH_INCLUDE_POSSIBLY_SAME`
  - `SZ_SEARCH_INCLUDE_NAME_ONLY`
  - `SZ_ENTITY_INCLUDE_RECORD_DATA`
  - `SZ_ENTITY_INCLUDE_ENTITY_NAME`
  - `SZ_ENTITY_INCLUDE_RECORD_MATCHING_INFO`
  - `SZ_FIND_NETWORK_DEFAULT_FLAGS`
- `SzError` and `SzNotFoundError`

### Wrapper methods in `SenzingEntityResolutionProvider`

All of these go through the engine calls above:

- `get_entity`
- `get_entity_records`
- `search_organizations`
- `manufactured_organization_id`
- `load_sanctions_dataset`
- `save_manufactured_organization`

### Match explanations

- `engine.why_entities(entity_id_1, entity_id_2)` explains why two entities are related. It returns the match level, the why key, the rule and the per-feature scores. Exposed as `GET /api/senzing/why?a=&b=`.

The detail drawer shows a collapsible "Why entity" section from this endpoint when a relationship is opened. It shows the match level, the match-key chips (green for agreeing features, red for conflicting ones), the rule, and a scored bar for each compared feature.
