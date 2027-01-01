# Recoverable memory — Braid 2.3 Preview milestone 2

Capsule edits, moves, container removal, import, deletion and restoration now
preserve immutable local revision records. Open **Memory → History & restore**
to inspect exact fields, saved provenance, and changes from the current version.

**Move to Trash** removes a capsule from active memory and model context while
preserving its text for recovery. Open **Trash → Inspect & restore** to review it.
Restore always creates a new, increasing revision. Chat inclusion starts off;
review and select the restored revision before supplying it again. Restoration
does not reinstate permissions, change a prior prompt, retract an export, or
claim that a model remembered anything.

Restore normally uses the historical container. If that container is gone, the
interface explicitly offers Unfiled. You may choose an existing container in
the same Channel. Capacity or stale-revision failures save nothing. Archived
Channels remain inspectable; restore the Channel before changing memory.

Upgrading preserves the exact current surviving capsule, its selection and
container membership. Its history begins at that surviving revision; earlier
versions already overwritten or deleted by 2.2 cannot be invented or recovered.
Keep a complete profile backup, including identity files, before testing an
upgrade. Use a disposable copied profile and keep the old app/build and backup.
Do not run older builds against an upgraded live profile.

History and Trash increase local storage and remain until deliberately managed.
This milestone has no permanent-purge operation or automatic retention pruning.
Exports retain the existing portable format and current selected version; full
historical export and lineage remain separate future work. No cloud service,
synchronization, telemetry or new runtime package is required.
