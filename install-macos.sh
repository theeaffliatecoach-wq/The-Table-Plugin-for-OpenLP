#!/bin/bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
VERSION_FILE="$ROOT/VERSION"
PLUGIN_SOURCE="$ROOT/plugin/thetable"
DATABASE_SOURCE="$ROOT/database/thetable.sqlite"
CHECKSUM_FILE="$ROOT/checksums/SHA256SUMS"

if [[ ! -f "$VERSION_FILE" ]]; then
    printf 'ERROR: VERSION file is missing.\n' >&2
    exit 1
fi

VERSION="$(tr -d '\r\n' < "$VERSION_FILE")"
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    printf 'ERROR: Invalid installer version.\n' >&2
    exit 1
fi

DATA_DIR=""
YES=0
REPLACE_DATABASE=0
INTERACTIVE=1

usage() {
    cat <<EOF
The Table for OpenLP - macOS Installer $VERSION

Usage:
  ./install-macos.sh [options]

Options:
  --help                Display this help.
  --version             Display installer version.
  --data-dir PATH       Specify the OpenLP data directory.
  --yes                 Run without routine confirmations.
  --replace-database    Authorise replacement of The Table database.

Running without arguments starts the guided installation.

Safety:
  OpenLP must be closed before installation.
  Existing compatible databases are preserved by default.
  --yes does not authorise database replacement.
  --replace-database applies only to The Table database.
  The Custom Slides database is never modified.
EOF
}

while (($#)); do
    case "$1" in
        --help)
            usage
            exit 0
            ;;
        --version)
            printf '%s\n' "$VERSION"
            exit 0
            ;;
        --yes)
            YES=1
            INTERACTIVE=0
            shift
            ;;
        --replace-database)
            REPLACE_DATABASE=1
            shift
            ;;
        --data-dir)
            if [[ -n "$DATA_DIR" || $# -lt 2 || -z "$2" || "$2" == --* ]]; then
                printf 'ERROR: --data-dir requires one directory path and may only be used once.\n' >&2
                exit 2
            fi
            DATA_DIR="$2"
            shift 2
            ;;
        *)
            printf 'ERROR: Unknown argument: %s\n' "$1" >&2
            printf 'Use --help to see supported options.\n' >&2
            exit 2
            ;;
    esac
done

confirm() {
    local prompt="$1"
    local answer
    if ((YES)); then
        return 0
    fi
    if ((!INTERACTIVE)) || [[ ! -t 0 ]]; then
        return 1
    fi
    printf '%s [y/N]: ' "$prompt"
    IFS= read -r answer || return 1
    [[ "$answer" == "y" || "$answer" == "Y" || "$answer" == "yes" || "$answer" == "YES" ]]
}

canonical_dir() {
    (cd "$1" 2>/dev/null && pwd -P)
}

resolve_data_dir() {
    if [[ -n "$DATA_DIR" ]]; then
        DATA_DIR="$(canonical_dir "$DATA_DIR")" || {
            printf 'ERROR: The specified data directory does not exist: %s\n' "$DATA_DIR" >&2
            return 1
        }
    else
        local candidate=""
        if command -v python3 >/dev/null 2>&1; then
            candidate="$(python3 -c \
                'from pathlib import Path; from platformdirs import PlatformDirs; print(Path(PlatformDirs("openlp", multipath=True).user_data_dir) / "Data")' \
                2>/dev/null || true)"
        fi

        if [[ -n "$candidate" && -d "$candidate/contrib/plugins" ]]; then
            DATA_DIR="$(canonical_dir "$candidate")"
        elif [[ -d "$HOME/Library/Application Support/openlp/Data/contrib/plugins" ]]; then
            DATA_DIR="$(canonical_dir "$HOME/Library/Application Support/openlp/Data")"
        elif ((INTERACTIVE)) && [[ -t 0 ]]; then
            printf 'Could not safely detect the OpenLP data directory.\n'
            printf 'Enter the full path to the OpenLP data directory: '
            IFS= read -r DATA_DIR
            DATA_DIR="$(canonical_dir "$DATA_DIR")" || {
                printf 'ERROR: The supplied directory does not exist.\n' >&2
                return 1
            }
        else
            printf 'ERROR: Could not detect the OpenLP data directory. Use --data-dir PATH.\n' >&2
            return 1
        fi
    fi

    if [[ ! -d "$DATA_DIR/contrib" || ! -d "$DATA_DIR/contrib/plugins" ]]; then
        printf 'ERROR: Not a valid OpenLP data directory: %s\n' "$DATA_DIR" >&2
        return 1
    fi
}

check_openlp_closed() {
    local matches
    if ! matches="$(ps -axo pid=,comm=,args= | awk '
        {
            pid=$1
            comm=$2
            args=$0
            sub(/^[[:space:]]*[0-9]+[[:space:]]+[^[:space:]]+[[:space:]]*/, "", args)
            n=split(comm, parts, "/")
            executable=parts[n]
            if (executable == "OpenLP" || executable == "OpenLP.app" ||
                executable == "OpenLP.exe") {
                print pid " " comm
                next
            }
            if (args ~ /(^|[[:space:]])-m[[:space:]]+openlp([.]__main__)?([[:space:]]|$)/) {
                print pid " " args
            }
        }
    ')"; then
        printf 'ERROR: Could not reliably check running processes. Close OpenLP and try again.\n' >&2
        return 1
    fi
    if [[ -n "$matches" ]]; then
        printf 'ERROR: OpenLP appears to be running. Close it normally before installation.\n%s\n' "$matches" >&2
        return 1
    fi
}

validate_plugin() {
    local root="$1"
    local relative
    local required=(
        "__init__.py"
        "thetableplugin.py"
        "display/search_highlight.js"
        "lib/__init__.py"
        "lib/db.py"
        "lib/fts.py"
        "lib/indexer.py"
        "lib/mediaitem.py"
        "lib/normalization.py"
        "lib/search.py"
        "lib/search_mode.py"
        "lib/source.py"
        "lib/virtual_library.py"
    )

    for relative in "${required[@]}"; do
        if [[ ! -f "$root/$relative" ]]; then
            printf 'ERROR: Plugin package is missing: %s\n' "$relative" >&2
            return 1
        fi
        if [[ "$relative" != "__init__.py" && "$relative" != "lib/__init__.py" &&
              ! -s "$root/$relative" ]]; then
            printf 'ERROR: Plugin file is empty: %s\n' "$relative" >&2
            return 1
        fi
    done
}

validate_database() {
    local db="$1"
    python3 - "$db" <<'PY'
import sqlite3
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.is_file():
    raise SystemExit("Database file does not exist.")

try:
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.execute("PRAGMA query_only = ON")
    quick_check = connection.execute("PRAGMA quick_check").fetchall()
    if quick_check != [("ok",)]:
        raise ValueError("SQLite quick_check failed.")

    expected = {
        "thetable_document": {
            "columns": {
                "id", "source_custom_slide_id", "title", "theme_name",
                "category", "reference", "credits", "normalized_search_text"
            },
            "count": {8},
        },
        "thetable_slide": {
            "columns": {
                "id", "document_id", "source_slide_number", "label",
                "verse_type", "content", "normalized_content"
            },
            "count": {7},
        },
        "thetable_index_state": {
            "columns": {
                "id", "schema_version", "index_version", "fts_version",
                "is_complete", "last_full_sync_at"
            },
            "count": {6, 7},
        },
    }

    for table, spec in expected.items():
        rows = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
        if not rows:
            raise ValueError(f"Missing required table: {table}")
        names = {row[1] for row in rows}
        if not spec["columns"].issubset(names) or len(rows) not in spec["count"]:
            raise ValueError(f"Unexpected columns in {table}.")
        id_rows = [row for row in rows if row[1] == "id"]
        if len(id_rows) != 1 or id_rows[0][5] != 1:
            raise ValueError(f"{table}.id is not the primary key.")

    def has_unique_index(table, columns):
        for index in connection.execute(f'PRAGMA index_list("{table}")'):
            if index[2]:
                names = [
                    row[2] for row in
                    connection.execute(f'PRAGMA index_info("{index[1]}")')
                ]
                if names == columns:
                    return True
        return False

    if not has_unique_index("thetable_document", ["source_custom_slide_id"]):
        raise ValueError("Missing unique document source_custom_slide_id index.")
    if not has_unique_index("thetable_slide", ["document_id", "source_slide_number"]):
        raise ValueError("Missing unique slide document/number index.")

    foreign_keys = connection.execute(
        'PRAGMA foreign_key_list("thetable_slide")'
    ).fetchall()
    if not any(
        row[2] == "thetable_document" and row[3] == "document_id"
        and row[4] == "id" and row[6].upper() == "CASCADE"
        for row in foreign_keys
    ):
        raise ValueError("Missing document foreign key with ON DELETE CASCADE.")

    slide_sql = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='thetable_slide'"
    ).fetchone()[0]
    normalized_sql = "".join(slide_sql.upper().split())
    if "CHECK(SOURCE_SLIDE_NUMBER>=0)" not in normalized_sql:
        raise ValueError("Missing nonnegative source_slide_number constraint.")

    state_rows = connection.execute(
        "SELECT id, schema_version, index_version, fts_version, is_complete "
        "FROM thetable_index_state"
    ).fetchall()

    if len(state_rows) != 1:
        raise ValueError("Expected exactly one index state row.")

    state_id, schema_version, index_version, fts_version, is_complete = state_rows[0]

    if (
        not all(type(value) is int for value in (
            state_id, schema_version, index_version,
            fts_version, is_complete
        ))
        or state_id != 1
        or schema_version != 1
        or index_version < 0
        or fts_version < 0
        or is_complete not in (0, 1)
    ):
        raise ValueError("Unsupported or invalid index state.")

    foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_key_errors:
        raise ValueError("Database foreign key check failed.")

    connection.close()
except (sqlite3.Error, OSError, ValueError, TypeError) as error:
    raise SystemExit(f"Database validation failed: {error}")

print(f"Database validation passed: {path}")
PY
}

sha256_file() {
    shasum -a 256 "$1" | awk '{print tolower($1)}'
}

verify_release_database() {
    local expected_name="thetable-database-$VERSION.sqlite"
    local manifest_count
    local manifest_hash
    local manifest_name
    local actual_hash

    [[ -f "$DATABASE_SOURCE" ]] || {
        printf 'ERROR: Release database is missing: %s\n' "$DATABASE_SOURCE" >&2
        return 1
    }
    [[ -f "$CHECKSUM_FILE" ]] || {
        printf 'ERROR: SHA256 manifest is missing.\n' >&2
        return 1
    }

    manifest_count="$(awk 'NF { count++ } END { print count+0 }' "$CHECKSUM_FILE")"
    if [[ "$manifest_count" != "1" ]]; then
        printf 'ERROR: Checksum manifest must contain exactly one entry.\n' >&2
        return 1
    fi

    read -r manifest_hash manifest_name _ < "$CHECKSUM_FILE"
    manifest_hash="$(printf '%s' "$manifest_hash" | tr '[:upper:]' '[:lower:]')"
    manifest_name="${manifest_name%$'\r'}"

    if [[ ! "$manifest_hash" =~ ^[0-9a-fA-F]{64}$ ||
          "$manifest_name" != "$expected_name" ]]; then
        printf 'ERROR: Checksum manifest entry is invalid.\n' >&2
        return 1
    fi

    actual_hash="$(sha256_file "$DATABASE_SOURCE")"
    if [[ "$actual_hash" != "$manifest_hash" ]]; then
        printf 'ERROR: Release database SHA256 verification failed.\n' >&2
        return 1
    fi

    validate_database "$DATABASE_SOURCE"
}

PLUGIN_DESTINATION=""
DATABASE_DESTINATION=""
WORK_DIR=""
STAGED_PLUGIN=""
STAGED_DATABASE=""
PLUGIN_BACKUP=""
DATABASE_BACKUP=""
DATABASE_ROLLBACK=""
PLUGIN_DEPLOYED=0
DATABASE_INSTALLED=0
DATABASE_ORIGINAL_MOVED=0
DATABASE_CREATED=0
PLUGIN_ORIGINAL_MOVED=0
TRANSACTION_COMPLETE=0
COMMIT_IN_PROGRESS=0
COMMIT_SIGNAL=""
COMMIT_SIGNAL_STATUS=0
COMMIT_OUTCOME_UNCERTAIN=0
PRESERVE_WORK_DIR=0

# Last successfully persisted transaction journal state.
JOURNAL_PHASE=""
JOURNAL_OPERATION=""
JOURNAL_OPERATION_STATUS=""

# Populated only after a stale journal has been strictly validated.
RECOVERY_MODE=0
RECOVERY_PHASE=""
RECOVERY_OPERATION=""
RECOVERY_OPERATION_STATUS=""

write_transaction_journal() {
    local phase="$1"
    local operation="$2"
    local operation_status="$3"
    local journal_file="$WORK_DIR/transaction.json"

    python3 - "$journal_file" "$VERSION" "$phase" "$operation" \
        "$operation_status" "$PLUGIN_DESTINATION" "$DATABASE_DESTINATION" \
        "$STAGED_PLUGIN" "$STAGED_DATABASE" \
        "$PLUGIN_BACKUP" "$DATABASE_BACKUP" "$DATABASE_ROLLBACK" \
        "$WORK_DIR" <<'PY'
import json
import os
import sys
import tempfile

(
    journal_file,
    version,
    phase,
    operation,
    operation_status,
    plugin_destination,
    database_destination,
    staged_plugin,
    staged_database,
    plugin_backup,
    database_backup,
    database_rollback,
    work_dir,
) = sys.argv[1:]

record = {
    "format_version": 1,
    "installer_version": version,
    "phase": phase,
    "operation": operation,
    "operation_status": operation_status,
    "plugin_destination": plugin_destination,
    "database_destination": database_destination,
    "staged_plugin": staged_plugin,
    "staged_database": staged_database,
    "plugin_backup": plugin_backup,
    "database_backup": database_backup,
    "database_rollback": database_rollback,
    "workspace": work_dir,
}

directory = os.path.dirname(journal_file)
fd, temporary_file = tempfile.mkstemp(
    prefix=".transaction.",
    suffix=".tmp",
    dir=directory,
)

try:
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(record, stream, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())

    os.replace(temporary_file, journal_file)

    if os.name != "nt":
        directory_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
except BaseException:
    try:
        os.unlink(temporary_file)
    except FileNotFoundError:
        pass
    raise
PY
    local journal_status=$?

    if ((journal_status == 0)); then
        JOURNAL_PHASE="$phase"
        JOURNAL_OPERATION="$operation"
        JOURNAL_OPERATION_STATUS="$operation_status"
    fi

    return "$journal_status"
}

record_rollback_journal() {
    local phase="$1"
    local operation="$2"
    local operation_status="$3"

    if [[ -n "$WORK_DIR" && -L "$WORK_DIR" ]]; then
        journal_failed=1
        PRESERVE_WORK_DIR=1
        printf 'WARNING: Recovery workspace is a symbolic link; refusing journal update: %s\n' "$WORK_DIR" >&2
        return 1
    fi

    if [[ -z "$WORK_DIR" || ! -d "$WORK_DIR" ]]; then
        journal_failed=1
        if [[ -n "$WORK_DIR" ]]; then
            PRESERVE_WORK_DIR=1
        fi
        printf 'WARNING: Recovery workspace is unavailable; refusing journal update for %s.\n' "$operation" >&2
        return 1
    fi

    if ! write_transaction_journal "$phase" "$operation" "$operation_status"; then
        journal_failed=1
        PRESERVE_WORK_DIR=1
        printf 'WARNING: Could not update the transaction journal for %s; preserving recovery workspace.\n' "$operation" >&2
        return 1
    fi

    return 0
}
rollback() {
    local status="$1"
    local rollback_failed=0
    local journal_failed=0

    if [[ -n "$WORK_DIR" && -L "$WORK_DIR" ]]; then
        PRESERVE_WORK_DIR=1
        printf 'CRITICAL: Recovery workspace is a symbolic link; refusing rollback operations: %s\n' "$WORK_DIR" >&2
        return "$status"
    fi

    if ((status != 0 && COMMIT_OUTCOME_UNCERTAIN)); then
        PRESERVE_WORK_DIR=1
        printf '\nCRITICAL: Commit outcome could not be confirmed; automatic rollback was not attempted.\n' >&2
        printf 'CRITICAL: Recovery workspace retained: %s\n' "$WORK_DIR" >&2
        if [[ -n "$DATABASE_BACKUP" && -f "$DATABASE_BACKUP" ]]; then
            printf 'Verified database backup retained: %s\n' "$DATABASE_BACKUP" >&2
        fi
        if [[ -n "$PLUGIN_BACKUP" && -d "$PLUGIN_BACKUP" ]]; then
            printf 'Previous plugin backup retained: %s\n' "$PLUGIN_BACKUP" >&2
        fi
    fi

    if ((status != 0 && !TRANSACTION_COMPLETE && !COMMIT_OUTCOME_UNCERTAIN)); then
        printf '\nInstallation failed. Attempting rollback...\n' >&2

        if [[ -z "$WORK_DIR" ]]; then
            printf 'WARNING: No recovery workspace was created; no rollback changes were made.\n' >&2
            return "$status"
        fi

        if [[ ! -d "$WORK_DIR" ]]; then
            PRESERVE_WORK_DIR=1
            printf 'CRITICAL: Recovery workspace is unavailable; refusing all rollback mutations: %s\n' "$WORK_DIR" >&2
            if [[ -n "$PLUGIN_BACKUP" && ( -d "$PLUGIN_BACKUP" || -L "$PLUGIN_BACKUP" ) ]]; then
                printf 'CRITICAL: Previous plugin backup retained: %s\n' "$PLUGIN_BACKUP" >&2
            fi
            if [[ -n "$DATABASE_BACKUP" && -f "$DATABASE_BACKUP" ]]; then
                printf 'CRITICAL: Verified database backup retained: %s\n' "$DATABASE_BACKUP" >&2
            fi
            return "$status"
        fi

        if ! write_transaction_journal "rolling_back" "rollback" "intent"; then
            journal_failed=1
            PRESERVE_WORK_DIR=1
            printf 'CRITICAL: Could not record rollback start; stopping rollback and preserving recovery workspace.\n' >&2
            return "$status"
        fi

        # Reconcile in-memory state with filesystem changes that may
        # have completed immediately before an interruption.
        if [[ -n "$PLUGIN_BACKUP" && ( -d "$PLUGIN_BACKUP" || -L "$PLUGIN_BACKUP" ) ]]; then
            PLUGIN_ORIGINAL_MOVED=1
        fi

        if [[ -n "$DATABASE_ROLLBACK" && ( -f "$DATABASE_ROLLBACK" || -L "$DATABASE_ROLLBACK" ) ]]; then
            DATABASE_ORIGINAL_MOVED=1
        fi

        if [[ -n "$STAGED_PLUGIN" &&
              ! -d "$STAGED_PLUGIN" &&
              ( -d "$PLUGIN_DESTINATION" || -L "$PLUGIN_DESTINATION" ) ]]; then
            PLUGIN_DEPLOYED=1
        fi

        if [[ -n "$STAGED_DATABASE" &&
              ! -f "$STAGED_DATABASE" &&
              ( -f "$DATABASE_DESTINATION" || -L "$DATABASE_DESTINATION" ) ]]; then
            DATABASE_INSTALLED=1
        fi

        if [[ -n "$STAGED_DATABASE" &&
              ! -f "$STAGED_DATABASE" &&
              -f "$DATABASE_DESTINATION" && ! -L "$DATABASE_DESTINATION" &&
              ! -e "$DATABASE_ROLLBACK" && ! -L "$DATABASE_ROLLBACK" ]]; then
            DATABASE_CREATED=1
        fi

        if ((PLUGIN_DEPLOYED)); then
            if [[ -z "$WORK_DIR" || ! -d "$WORK_DIR" ]]; then
                rollback_failed=1
                printf 'CRITICAL: Recovery workspace is unavailable; cannot move failed plugin.\n' >&2
                printf 'CRITICAL: Plugin destination: %s\n' "$PLUGIN_DESTINATION" >&2
            elif [[ ! -d "$PLUGIN_DESTINATION" || -L "$PLUGIN_DESTINATION" ]]; then
                rollback_failed=1
                printf 'CRITICAL: Deployed plugin destination is missing or invalid: %s\n' "$PLUGIN_DESTINATION" >&2
            elif [[ -e "$WORK_DIR/failed-plugin" || -L "$WORK_DIR/failed-plugin" ]]; then
                rollback_failed=1
                printf 'CRITICAL: Failed-plugin recovery target is occupied: %s\n' "$WORK_DIR/failed-plugin" >&2
                printf 'CRITICAL: Plugin destination retained: %s\n' "$PLUGIN_DESTINATION" >&2
            else
                if ! record_rollback_journal "rolling_back" "move_failed_plugin" "intent"; then
                    printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                    return "$status"
                fi

                if mv "$PLUGIN_DESTINATION" "$WORK_DIR/failed-plugin" &&
                   [[ -d "$WORK_DIR/failed-plugin" &&
                      ! -e "$PLUGIN_DESTINATION" &&
                      ! -L "$PLUGIN_DESTINATION" ]]; then
                    if ! record_rollback_journal "rolling_back" "move_failed_plugin" "completed"; then
                        printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                        return "$status"
                    fi
                else
                    rollback_failed=1
                    printf 'CRITICAL: Failed plugin move could not be verified.\n' >&2
                    printf 'CRITICAL: Inspect source: %s\n' "$PLUGIN_DESTINATION" >&2
                    printf 'CRITICAL: Inspect recovery target: %s\n' "$WORK_DIR/failed-plugin" >&2
                fi
            fi
        fi

        if ((PLUGIN_ORIGINAL_MOVED)); then
            if [[ ! -d "$PLUGIN_BACKUP" || -L "$PLUGIN_BACKUP" ]]; then
                rollback_failed=1
                printf 'CRITICAL: Previous plugin backup is missing: %s\n' "$PLUGIN_BACKUP" >&2
            elif [[ -e "$PLUGIN_DESTINATION" || -L "$PLUGIN_DESTINATION" ]]; then
                rollback_failed=1
                printf 'CRITICAL: Plugin restore destination is occupied: %s\n' "$PLUGIN_DESTINATION" >&2
                printf 'CRITICAL: Original plugin backup retained at: %s\n' "$PLUGIN_BACKUP" >&2
            else
                if ! record_rollback_journal "rolling_back" "restore_original_plugin" "intent"; then
                    printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                    return "$status"
                fi

                if mv "$PLUGIN_BACKUP" "$PLUGIN_DESTINATION" &&
                   [[ -d "$PLUGIN_DESTINATION" &&
                      ! -e "$PLUGIN_BACKUP" &&
                      ! -L "$PLUGIN_BACKUP" ]]; then
                    if ! record_rollback_journal "rolling_back" "restore_original_plugin" "completed"; then
                        printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                        return "$status"
                    fi
                    PLUGIN_ORIGINAL_MOVED=0
                else
                    rollback_failed=1
                    printf 'CRITICAL: Previous plugin restore could not be verified.\n' >&2
                    printf 'CRITICAL: Inspect destination: %s\n' "$PLUGIN_DESTINATION" >&2
                    printf 'CRITICAL: Inspect backup: %s\n' "$PLUGIN_BACKUP" >&2
                fi
            fi
        fi

        if ((DATABASE_ORIGINAL_MOVED)); then
            if [[ -f "$DATABASE_ROLLBACK" && ! -L "$DATABASE_ROLLBACK" ]]; then
                if ((DATABASE_INSTALLED)) && [[ -e "$DATABASE_DESTINATION" || -L "$DATABASE_DESTINATION" ]]; then
                    if ! record_rollback_journal "rolling_back" "remove_failed_database" "intent"; then
                        printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                        return "$status"
                    fi

                    if rm -f "$DATABASE_DESTINATION" &&
                       [[ ! -e "$DATABASE_DESTINATION" && ! -L "$DATABASE_DESTINATION" ]]; then
                        if ! record_rollback_journal "rolling_back" "remove_failed_database" "completed"; then
                            printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                            return "$status"
                        fi
                    else
                        rollback_failed=1
                        printf 'CRITICAL: Failed database removal could not be verified: %s\n' "$DATABASE_DESTINATION" >&2
                    fi
                fi

                if [[ ! -e "$DATABASE_DESTINATION" && ! -L "$DATABASE_DESTINATION" ]]; then
                    if ! record_rollback_journal "rolling_back" "restore_original_database" "intent"; then
                        printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                        return "$status"
                    fi

                    if mv "$DATABASE_ROLLBACK" "$DATABASE_DESTINATION" &&
                       [[ -f "$DATABASE_DESTINATION" &&
                          ! -e "$DATABASE_ROLLBACK" &&
                          ! -L "$DATABASE_ROLLBACK" ]]; then
                        if ! record_rollback_journal "rolling_back" "restore_original_database" "completed"; then
                            printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                            return "$status"
                        fi
                        DATABASE_ORIGINAL_MOVED=0
                    else
                        rollback_failed=1
                        printf 'CRITICAL: Original database restore could not be verified.\n' >&2
                        printf 'CRITICAL: Inspect destination: %s\n' "$DATABASE_DESTINATION" >&2
                        printf 'CRITICAL: Inspect rollback file: %s\n' "$DATABASE_ROLLBACK" >&2
                    fi
                else
                    rollback_failed=1
                    printf 'CRITICAL: Database destination still exists: %s\n' "$DATABASE_DESTINATION" >&2
                fi
            else
                rollback_failed=1
                printf 'CRITICAL: Original database rollback file is missing: %s\n' "$DATABASE_ROLLBACK" >&2
                printf 'CRITICAL: Verified backup, if present, remains at: %s\n' "$DATABASE_BACKUP" >&2
            fi
        elif ((DATABASE_CREATED)) && [[ -f "$DATABASE_DESTINATION" && ! -L "$DATABASE_DESTINATION" ]]; then
            if ! record_rollback_journal "rolling_back" "remove_created_database" "intent"; then
                printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                return "$status"
            fi

            if rm -f "$DATABASE_DESTINATION" &&
               [[ ! -e "$DATABASE_DESTINATION" && ! -L "$DATABASE_DESTINATION" ]]; then
                if ! record_rollback_journal "rolling_back" "remove_created_database" "completed"; then
                    printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                    return "$status"
                fi
            else
                rollback_failed=1
                printf 'CRITICAL: Newly installed database removal could not be verified: %s\n' "$DATABASE_DESTINATION" >&2
            fi
        fi

        if [[ -n "$DATABASE_BACKUP" && -f "$DATABASE_BACKUP" ]]; then
            printf 'Verified database backup retained: %s\n' "$DATABASE_BACKUP" >&2
        fi
        if [[ -n "$PLUGIN_BACKUP" && -d "$PLUGIN_BACKUP" ]]; then
            printf 'Plugin backup retained: %s\n' "$PLUGIN_BACKUP" >&2
        fi

        if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
            if ((rollback_failed || journal_failed)); then
                if ! record_rollback_journal "rollback_failed" "rollback" "failed"; then
                    printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                    return "$status"
                fi
            else
                if ! record_rollback_journal "rolled_back" "rollback" "completed"; then
                    printf 'CRITICAL: Journal update failed; stopping rollback and preserving recovery workspace: %s\n' "$WORK_DIR" >&2
                    return "$status"
                fi
            fi
        fi

        if ((rollback_failed || journal_failed)); then
            PRESERVE_WORK_DIR=1
            printf 'CRITICAL: Recovery workspace retained: %s\n' "$WORK_DIR" >&2
        fi
    fi

    if [[ -n "$WORK_DIR" &&
          ( -e "$WORK_DIR/failed-plugin" ||
            -L "$WORK_DIR/failed-plugin" ) ]]; then
        PRESERVE_WORK_DIR=1
        printf 'Failed deployment retained for recovery: %s\n' \
            "$WORK_DIR/failed-plugin" >&2
        printf 'Recovery workspace retained: %s\n' "$WORK_DIR" >&2
    fi

    if ((!PRESERVE_WORK_DIR)) && [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
        if ! rm -rf "$WORK_DIR"; then
            printf 'WARNING: Could not remove temporary workspace: %s\n' "$WORK_DIR" >&2
        fi
    fi

    return "$status"
}
trap 'rollback $?' EXIT

handle_signal() {
    local signal="$1"
    local status="$2"

    # Prevent repeated signals from interrupting rollback.
    trap ':' INT TERM HUP

    printf '\nWARNING: Installation interrupted by %s.\n' "$signal" >&2

    if ((COMMIT_OUTCOME_UNCERTAIN)); then
        printf 'Commit outcome is uncertain; preserving recovery state.\n' >&2
    else
        printf 'Attempting rollback before exiting...\n' >&2
    fi

    exit "$status"
}

capture_commit_signal() {
    local signal="$1"
    local status="$2"

    if ((COMMIT_IN_PROGRESS || TRANSACTION_COMPLETE)); then
        if [[ -z "$COMMIT_SIGNAL" ]]; then
            COMMIT_SIGNAL="$signal"
            COMMIT_SIGNAL_STATUS="$status"
        fi
        return 0
    fi

    handle_signal "$signal" "$status"
}

trap 'handle_signal INT 130' INT
trap 'handle_signal TERM 143' TERM
trap 'handle_signal HUP 129' HUP

main() {
    resolve_data_dir || return 1

    local TABLE_DATA_DIR="$DATA_DIR/thetable"

    if [[ -L "$TABLE_DATA_DIR" ]]; then
        printf 'ERROR: The Table data directory must not be a symbolic link: %s\n' "$TABLE_DATA_DIR" >&2
        return 1
    fi

    if [[ ! -e "$TABLE_DATA_DIR" ]]; then
        mkdir -p "$TABLE_DATA_DIR" || {
            printf 'ERROR: Could not create The Table data directory.\n' >&2
            return 1
        }
    fi

    if [[ ! -d "$TABLE_DATA_DIR" || -L "$TABLE_DATA_DIR" ]]; then
        printf 'ERROR: The Table data path is not a valid real directory: %s\n' "$TABLE_DATA_DIR" >&2
        return 1
    fi

    TABLE_DATA_DIR="$(canonical_dir "$TABLE_DATA_DIR")" || return 1

    PLUGIN_DESTINATION="$DATA_DIR/contrib/plugins/thetable"
    DATABASE_DESTINATION="$TABLE_DATA_DIR/thetable.sqlite"
    local stale_work_dir
    local journal_file

    for stale_work_dir in "$TABLE_DATA_DIR"/.thetable-install.*; do
        if [[ -e "$stale_work_dir" || -L "$stale_work_dir" ]]; then
            journal_file="$stale_work_dir/transaction.json"

            printf 'ERROR: An unfinished or retained installation workspace was found.\n' >&2
            printf 'Workspace: %s\n' "$stale_work_dir" >&2

            if [[ ! -f "$journal_file" ]]; then
                printf 'Journal: missing; workspace requires manual inspection.\n' >&2
            elif ! command -v python3 >/dev/null 2>&1; then
                printf 'Journal: present, but Python 3 is unavailable for inspection.\n' >&2
            else
                python3 - "$journal_file" "$stale_work_dir" <<'PY'
import json
import os
import sys

journal_file, actual_workspace = sys.argv[1:]

required_strings = (
    "installer_version",
    "phase",
    "operation",
    "operation_status",
    "plugin_destination",
    "database_destination",
    "staged_plugin",
    "staged_database",
    "plugin_backup",
    "database_backup",
    "database_rollback",
    "workspace",
)

try:
    if os.path.getsize(journal_file) > 1024 * 1024:
        raise ValueError("journal exceeds the 1 MiB inspection limit")

    with open(journal_file, "r", encoding="utf-8") as stream:
        record = json.load(stream)

    if not isinstance(record, dict):
        raise ValueError("journal root must be an object")

    if type(record.get("format_version")) is not int or record["format_version"] != 1:
        raise ValueError("unsupported journal format version")

    for field in required_strings:
        if not isinstance(record.get(field), str):
            raise ValueError("missing or invalid field: " + field)
    allowed_phases = {
        "staging",
        "installing",
        "rolling_back",
        "rollback_failed",
        "rolled_back",
        "completed",
    }

    allowed_operations = {
        "prepare",
        "create_database_backup",
        "move_database_to_rollback",
        "install_replacement_database",
        "move_plugin_to_backup",
        "deploy_plugin",
        "commit",
        "rollback",
        "move_failed_plugin",
        "restore_original_plugin",
        "remove_failed_database",
        "restore_original_database",
        "remove_created_database",
    }

    allowed_operation_statuses = {
        "intent",
        "completed",
        "failed",
    }

    if record["phase"] not in allowed_phases:
        raise ValueError("unsupported journal phase")

    if record["operation"] not in allowed_operations:
        raise ValueError("unsupported journal operation")

    if record["operation_status"] not in allowed_operation_statuses:
        raise ValueError("unsupported journal operation status")

    valid_states = {
        ("staging", "prepare"): {"intent", "completed"},
        ("installing", "create_database_backup"): {"intent", "completed"},
        ("installing", "move_database_to_rollback"): {"intent", "completed"},
        ("installing", "install_replacement_database"): {"intent", "completed"},
        ("installing", "move_plugin_to_backup"): {"intent", "completed"},
        ("installing", "deploy_plugin"): {"intent", "completed"},
        ("completed", "commit"): {"completed"},
        ("rolling_back", "rollback"): {"intent"},
        ("rolling_back", "move_failed_plugin"): {"intent", "completed"},
        ("rolling_back", "restore_original_plugin"): {"intent", "completed"},
        ("rolling_back", "remove_failed_database"): {"intent", "completed"},
        ("rolling_back", "restore_original_database"): {"intent", "completed"},
        ("rolling_back", "remove_created_database"): {"intent", "completed"},
        ("rollback_failed", "rollback"): {"failed"},
        ("rolled_back", "rollback"): {"completed"},
    }

    state = (record["phase"], record["operation"])

    if state not in valid_states:
        raise ValueError("unsupported journal phase and operation combination")

    if record["operation_status"] not in valid_states[state]:
        raise ValueError("unsupported journal status for phase and operation")
    recorded_workspace = os.path.abspath(record["workspace"])
    expected_workspace = os.path.abspath(actual_workspace)

    if recorded_workspace != expected_workspace:
        raise ValueError("recorded workspace does not match actual workspace")

    print("Journal: valid (format version 1)")
    def display_value(value):
        rendered = repr(value)
        if len(rendered) > 500:
            return rendered[:497] + "..."
        return rendered

    print("Installer version: " + display_value(record["installer_version"]))
    print("Phase: " + display_value(record["phase"]))
    print("Operation: " + display_value(record["operation"]))
    print("Operation status: " + display_value(record["operation_status"]))

    for field in (
        "plugin_destination",
        "database_destination",
        "staged_plugin",
        "staged_database",
        "plugin_backup",
        "database_backup",
        "database_rollback",
    ):
        print(field + ": " + display_value(record[field]))

except Exception as exc:
    print("Journal: invalid or unreadable: " + str(exc))
    sys.exit(1)
PY
                if [[ $? -ne 0 ]]; then
                    printf 'Do not rely on this journal for recovery.\n' >&2
                fi
            fi

            printf 'Inspect and recover this workspace manually before running the installer again.\n' >&2
            return 1
        fi
    done

    command -v python3 >/dev/null 2>&1 || {
        printf 'ERROR: Python 3 is required for database validation.\n' >&2
        return 1
    }
    command -v shasum >/dev/null 2>&1 || {
        printf 'ERROR: shasum is required.\n' >&2
        return 1
    }

    local python_version
    python_version="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    local python_major="${python_version%%.*}"
    local python_minor="${python_version#*.}"
    if ((python_major < 3 || (python_major == 3 && python_minor < 8))); then
        printf 'ERROR: Python 3.8 or newer is required.\n' >&2
        return 1
    fi

    check_openlp_closed
    verify_release_database
    validate_plugin "$PLUGIN_SOURCE"
    if [[ -e "$PLUGIN_DESTINATION" && ! -d "$PLUGIN_DESTINATION" ]]; then
        printf 'ERROR: Plugin destination exists but is not a directory.\n' >&2
        return 1
    fi
    if [[ -e "$DATABASE_DESTINATION" && ! -f "$DATABASE_DESTINATION" ]]; then
        printf 'ERROR: Database destination exists but is not a regular file.\n' >&2
        return 1
    fi

    if [[ -d "$PLUGIN_DESTINATION" ]] && ((!YES)); then
        if ! confirm "Replace the existing The Table plugin?"; then
            printf 'Installation cancelled. No changes made.\n'
            return 1
        fi
    fi

    WORK_DIR="$(mktemp -d "$TABLE_DATA_DIR/.thetable-install.XXXXXX")"
    STAGED_PLUGIN="$WORK_DIR/plugin"
    STAGED_DATABASE="$WORK_DIR/thetable.sqlite"

    write_transaction_journal "staging" "prepare" "intent"

    cp -R "$PLUGIN_SOURCE" "$STAGED_PLUGIN"
    validate_plugin "$STAGED_PLUGIN"

    cp "$DATABASE_SOURCE" "$STAGED_DATABASE"
    validate_database "$STAGED_DATABASE"

    write_transaction_journal "staging" "prepare" "completed"

    if [[ -e "$DATABASE_DESTINATION" ]]; then
        local replace=0
        if ((REPLACE_DATABASE)); then
            replace=1
        elif validate_database "$DATABASE_DESTINATION" >/dev/null 2>&1; then
            printf 'Existing compatible The Table database will be preserved.\n'
        elif ((YES)); then
            printf 'ERROR: Existing database is incompatible. Use --replace-database to authorise replacement.\n' >&2
            return 1
        elif confirm "The existing The Table database is incompatible. Replace it?"; then
            replace=1
        else
            printf 'Installation cancelled. No changes made.\n'
            return 1
        fi

        if ((replace)); then
            local sidecar
            for sidecar in "$DATABASE_DESTINATION-wal" "$DATABASE_DESTINATION-shm" "$DATABASE_DESTINATION-journal"; do
                if [[ -e "$sidecar" ]]; then
                    printf 'ERROR: Database replacement refused; SQLite sidecar exists: %s\n' "$sidecar" >&2
                    return 1
                fi
            done

            DATABASE_BACKUP="$DATABASE_DESTINATION.backup-$(date '+%Y%m%d-%H%M%S')-$$"
            local backup_hash backup_staging
            backup_staging="$WORK_DIR/database-backup.tmp"

            if [[ -e "$DATABASE_BACKUP" || -L "$DATABASE_BACKUP" ]]; then
                printf 'ERROR: Database backup destination already exists: %s\n' "$DATABASE_BACKUP" >&2
                return 1
            fi

            if [[ -e "$backup_staging" || -L "$backup_staging" ]]; then
                printf 'ERROR: Database backup staging path already exists: %s\n' "$backup_staging" >&2
                return 1
            fi

            write_transaction_journal "installing" "create_database_backup" "intent"

            if ! python3 - "$DATABASE_DESTINATION" "$backup_staging" <<'PY'
import sqlite3
import sys
from pathlib import Path

source_path = Path(sys.argv[1])
backup_path = Path(sys.argv[2])

source = None
destination = None

try:
    source_uri = source_path.resolve().as_uri() + "?mode=ro"
    source = sqlite3.connect(source_uri, uri=True)
    destination = sqlite3.connect(str(backup_path))
    source.backup(destination, pages=4096)
    destination.commit()
except Exception as error:
    print(f"SQLite online backup failed: {error}", file=sys.stderr)
    raise SystemExit(1)
finally:
    if destination is not None:
        destination.close()
    if source is not None:
        source.close()
PY
            then
                rm -f "$backup_staging"
                DATABASE_BACKUP=""
                printf 'ERROR: Could not create a consistent SQLite database backup.\n' >&2
                return 1
            fi

            if ! validate_database "$backup_staging"; then
                rm -f "$backup_staging"
                DATABASE_BACKUP=""
                printf 'ERROR: SQLite database backup validation failed.\n' >&2
                return 1
            fi

            backup_hash="$(sha256_file "$backup_staging")"

            if ! mv -n "$backup_staging" "$DATABASE_BACKUP"; then
                printf 'ERROR: Could not create permanent database backup.\n' >&2
                return 1
            fi

            if [[ ! -f "$DATABASE_BACKUP" ||
                  -L "$DATABASE_BACKUP" ||
                  -e "$backup_staging" ||
                  -L "$backup_staging" ]]; then
                printf 'ERROR: Permanent database backup move could not be verified.\n' >&2
                return 1
            fi

            local permanent_backup_hash
            permanent_backup_hash="$(sha256_file "$DATABASE_BACKUP")"

            if [[ "$backup_hash" != "$permanent_backup_hash" ]]; then
                printf 'ERROR: Permanent database backup verification failed.\n' >&2
                return 1
            fi

            write_transaction_journal "installing" "create_database_backup" "completed"

            rm -f "$backup_staging"
            DATABASE_ROLLBACK="$WORK_DIR/original-thetable.sqlite"

            write_transaction_journal "installing" "move_database_to_rollback" "intent"

            if ! check_openlp_closed; then
                printf 'ERROR: OpenLP started during installation; refusing to move the existing database.\n' >&2
                return 1
            fi

            local sidecar
            for sidecar in "$DATABASE_DESTINATION-wal" "$DATABASE_DESTINATION-shm" "$DATABASE_DESTINATION-journal"; do
                if [[ -e "$sidecar" || -L "$sidecar" ]]; then
                    printf 'ERROR: Database replacement refused; SQLite sidecar appeared during installation: %s\n' "$sidecar" >&2
                    return 1
                fi
            done

            mv "$DATABASE_DESTINATION" "$DATABASE_ROLLBACK"

            if [[ ! -f "$DATABASE_ROLLBACK" || -e "$DATABASE_DESTINATION" ]]; then
                printf 'ERROR: Original database move could not be verified.\n' >&2
                return 1
            fi

            DATABASE_ORIGINAL_MOVED=1

            write_transaction_journal "installing" "move_database_to_rollback" "completed"
        fi
    fi

    if [[ ! -e "$DATABASE_DESTINATION" || "$DATABASE_ORIGINAL_MOVED" == "1" ]]; then
        write_transaction_journal "installing" "install_replacement_database" "intent"

        mv "$STAGED_DATABASE" "$DATABASE_DESTINATION"
        DATABASE_INSTALLED=1

        if [[ ! -f "$DATABASE_DESTINATION" || -e "$STAGED_DATABASE" ]]; then
            printf 'ERROR: Replacement database move could not be verified.\n' >&2
            return 1
        fi

        if ((!DATABASE_ORIGINAL_MOVED)); then
            DATABASE_CREATED=1
        fi

        validate_database "$DATABASE_DESTINATION"

        write_transaction_journal "installing" "install_replacement_database" "completed"
    fi

    if [[ -d "$PLUGIN_DESTINATION" ]]; then
        PLUGIN_BACKUP="$DATA_DIR/contrib/plugins/thetable.backup-$(date '+%Y%m%d-%H%M%S')-$$"

        if [[ -e "$PLUGIN_BACKUP" || -L "$PLUGIN_BACKUP" ]]; then
            printf 'ERROR: Plugin backup destination already exists.\n' >&2
            return 1
        fi

        write_transaction_journal "installing" "move_plugin_to_backup" "intent"

        if ! check_openlp_closed; then
            printf 'ERROR: OpenLP started during installation; refusing to move the existing plugin.\n' >&2
            return 1
        fi

        mv "$PLUGIN_DESTINATION" "$PLUGIN_BACKUP"

        if [[ ! -d "$PLUGIN_BACKUP" || -e "$PLUGIN_DESTINATION" ]]; then
            printf 'ERROR: Original plugin move could not be verified.\n' >&2
            return 1
        fi

        PLUGIN_ORIGINAL_MOVED=1

        write_transaction_journal "installing" "move_plugin_to_backup" "completed"
    fi

    write_transaction_journal "installing" "deploy_plugin" "intent"

    mv "$STAGED_PLUGIN" "$PLUGIN_DESTINATION"
    PLUGIN_DEPLOYED=1

    if [[ ! -d "$PLUGIN_DESTINATION" || -e "$STAGED_PLUGIN" ]]; then
        printf 'ERROR: Plugin deployment move could not be verified.\n' >&2
        return 1
    fi

    validate_plugin "$PLUGIN_DESTINATION"

    write_transaction_journal "installing" "deploy_plugin" "completed"

    # Capture signals while the durable commit transition is in progress.
    COMMIT_IN_PROGRESS=1
    trap 'capture_commit_signal INT 130' INT
    trap 'capture_commit_signal TERM 143' TERM
    trap 'capture_commit_signal HUP 129' HUP

    if write_transaction_journal "completed" "commit" "completed"; then
        TRANSACTION_COMPLETE=1
        COMMIT_IN_PROGRESS=0
    else
        local commit_status=$?
        COMMIT_OUTCOME_UNCERTAIN=1
        PRESERVE_WORK_DIR=1
        COMMIT_IN_PROGRESS=0

        trap 'handle_signal INT 130' INT
        trap 'handle_signal TERM 143' TERM
        trap 'handle_signal HUP 129' HUP

        if [[ -n "$COMMIT_SIGNAL" ]]; then
            handle_signal "$COMMIT_SIGNAL" "$COMMIT_SIGNAL_STATUS"
        fi

        return "$commit_status"
    fi

    # Keep signal capture active through post-commit cleanup.
    # The transaction is committed, so signals must not trigger rollback.

    if ((DATABASE_ORIGINAL_MOVED)); then
        if rm -f "$DATABASE_ROLLBACK"; then
            DATABASE_ORIGINAL_MOVED=0
        else
            PRESERVE_WORK_DIR=1
            printf 'WARNING: Could not remove temporary database rollback file.\n' >&2
            printf 'Original database: %s\n' "$DATABASE_ROLLBACK" >&2
            printf 'Recovery workspace retained: %s\n' "$WORK_DIR" >&2
        fi
    fi
    printf "\nThe Table %s installation completed successfully.\n" "$VERSION"
    printf 'Plugin: %s\n' "$PLUGIN_DESTINATION"
    printf 'Database: %s\n' "$DATABASE_DESTINATION"
    if [[ -n "$DATABASE_BACKUP" ]]; then
        printf 'Verified database backup: %s\n' "$DATABASE_BACKUP"
    fi
    if [[ -n "$PLUGIN_BACKUP" ]]; then
        printf 'Previous plugin backup: %s\n' "$PLUGIN_BACKUP"
    fi

    if [[ -n "$COMMIT_SIGNAL" ]]; then
        printf '\nWARNING: Received %s during the commit or post-commit cleanup. The installation was committed successfully.\n' \
            "$COMMIT_SIGNAL" >&2
    fi
}

main