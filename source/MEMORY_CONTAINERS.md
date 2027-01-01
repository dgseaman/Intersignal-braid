# Memory containers in Braid 2.3 Preview

A capsule is a short, editable mission handover: title, mission, decisions, constraints, and next steps. A container is a named collection of capsules in one Channel. Use one for a project, client, or stage of work. Containers organize memory; they do not include their contents in chat automatically.

## Organize and find

Open a Channel's **Memory** view. Create a container, then create capsules inside it or move existing capsules into it. Filter by container or unfiled capsules, and search the saved text. The selection count and context meter show the exact serialized memory supplied when chat inclusion is enabled. Search and filters do not change inclusion; review selections across the whole Channel before sending. Clear the selection to exclude every capsule at once.

Rename a container or edit its description without rewriting its capsules. Removing a container keeps its capsules as unfiled memory and clears their inclusion. Moving a capsule changes its revision and clears its inclusion. Editing capsule text also clears inclusion. Review and select the current revision again before using it in chat.

There may be 100 containers and 1,000 capsules per profile, with at most 50 capsules in a container. Each capsule has a 6,000 UTF-8 byte text limit. A Channel can include at most four capsules and 12,000 serialized context bytes. The meter includes the prompt record metadata, so it can exceed the sum of the field text sizes. These limits keep memory compact and inspectable.

## Use memory in chat

All three controls must be enabled: select a capsule in Memory, allow the Channel's notes and selected memory in local chat through Channel settings, and enable **Include Channel context** for the request. Archived Channels supply no memory.

Changing selection starts fresh model context on the next turn. Earlier turns remain visible. A receipt reports the exact revisions supplied; it does not prove that the model used or understood them. Turning inclusion off cannot retract text already sent to the selected chat server or erase exported files.

Memory text is untrusted context. It cannot authorize a tool, approve a handoff, change permissions, or grant access to an MCP client. Saving or organizing memory does not invoke a model, send a note, synchronize another rig, or publish through Folio.

## Carry a mission between Channels or rigs

**Export container** saves a `.braidcontainer` JSON file containing its name, description, and every capsule in that container, including capsules excluded from chat. Review the contents before sharing. The file is readable text and is not encrypted. Its checksum detects accidental changes; it is not an author signature.

On the destination, open the intended Channel and import the file. The review shows the container and every capsule's exact fields. Nothing is saved until you confirm. Import creates a new local container and new capsule identities, with inclusion off and no imported permissions. The whole import succeeds together or saves nothing. Container files are limited to 1,000,000 bytes and 50 capsules; oversized, damaged, or unsupported files are rejected.

Individual `.braidmemory` files from 2.1 remain supported. They import as local capsules with inclusion off. Container organization is not part of the single-capsule format. Imported provenance records the source identity, revision, and checksum without authenticating the writer.

## Protect unfinished work

Switching Channels retains unsent chat drafts in the current page. Sending clears that Channel's draft. Reloading or closing the page does not preserve these unsent drafts. The memory editor asks before discarding changed fields with Cancel, Close, or Escape. Save capsules locally to keep them across restarts.

## Existing profiles

The 2.2 app defaults to its own data folder. It does not automatically migrate 2.1. To continue an existing profile, close the old app, back up the complete profile including identity files, and explicitly choose it when launching 2.2. Older capsules remain unfiled with their existing contents and inclusion settings; the new grouping tables are added without replacing them. Keep the backup and old build available if you need to return to 2.1.
