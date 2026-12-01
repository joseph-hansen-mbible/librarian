# Project and Blender File Workflow Parity

## Purpose and boundaries

This is the completion checklist for restoring the pre-rewrite project and Blender-file workflows on the Git metadata architecture. The behavior baseline is commit `ad1235e` (the rewrite began at `d24c9c8`). This document tracks user-visible capabilities, not the old database, worker, or SMB-locking implementation.

The target architecture is:

- Git stores shared project, checkout, and file metadata.
- Fossa sends commands and coordinates metadata; it must not read, create, copy, rename, or save `.blend` files on the network share.
- Blender alone opens and saves asset files and reports success or failure to Fossa through the workstation-local bridge.
- The existing project and file GUI, including its popups, tables, status bar, settings, and theme, remains the user interface.

“Present” below means code exists, not that the workflow has passed production validation. A workflow is complete only after its acceptance tests pass, including the three-client and macOS/Blender checks near the end of this document.

## Current state at a glance

Already present:

- The original Main, Projects, and All Files interface is composed in `gui/fossa.py`.
- Git-backed project creation, project-structure proposals, approval/rejection transactions, withdrawal, checkout, increment metadata, and check-in metadata exist.
- A local SQLite bridge carries Blender requests and Fossa-to-Blender file-creation commands.
- The Main-tab command bar can ask Blender to create a new file without Git. Blender refuses to overwrite an existing target.
- Checklist and notes values are stored in the `.blend` file and can be synchronized as metadata.
- Existing local tests exercise a three-clone Git remote, project approvals, checkout conflicts, metadata updates, and mocked Blender file creation.

Known incomplete or regressed behavior:

- Fossa still checks whether network-share paths exist before enabling/opening files. Opening and reporting failures must be owned by Blender.
- Blender's `open_failure` bridge action is not connected to a supported Blender error-reporting path.
- SSOT unlock proposals, their two-person approval flow, and the final Blender-side SSOT file operation are not implemented in Git.
- Safe stale-checkout recovery and reliable Blender file-close detection are not implemented. Check-in must not depend on Blender's removed `exit_pre` hook.
- The All Files table currently displays a generic action, checklist count without the old denominator, and no recent-open date.
- The visible Approval Log cannot currently show a complete approval/rejection history because the Git transaction service does not archive every completed decision.
- Existing menu and callback paths still include migration TODOs. Each must be either wired to Git or removed without dropping the corresponding user-facing feature.
- Real Blender 4.4, macOS, mounted-share, and GitHub testing remains outstanding.

## Project workflow parity

| Capability | Pre-rewrite behavior to preserve | Current implementation | Remaining work and acceptance |
|---|---|---|---|
| Create a project | Create a project with name, status, project code, and directory; reject invalid or duplicate values. | Git-backed project creation is present in the Projects dialog and metadata service. | Test all fields, validation errors, duplicate IDs, and a newly created project being visible from all three clients after refresh. The path is metadata only; Fossa must not create the share directory. |
| Browse and inspect projects | List projects; select one to inspect status, code, directory, characters, levels, shots, props, and settings. | Project records are loaded from Git into the preserved Projects UI. | Verify remote refresh and selection behavior with empty and populated structures, including nested level data and status. Test invalid/missing metadata without silently presenting a misleading project. |
| Edit project structure | Edit characters, props, levels/scenes, level subtitles, shots, settings, status, and project code. Add, bulk-add where offered, rename, remove, and retain the established validation and ordering rules. | The original structure editor and its local draft handling remain. Git-backed submission is present. | Add interaction tests for every editor operation, bulk input, validation, draft save/reopen/discard, and project selection changes. Compare normalized structures and validation behavior with the baseline. |
| Submit a change | Submit a proposal against the structure on which the draft was based; reject stale proposals and a second simultaneous pending proposal. | `transact_submit_project_change` checks the base structure and pending request. | Test two clients editing from the same base: only the first valid proposal may become pending; the other must receive a clear conflict and retain or recover its draft. |
| Approve a change | Require two distinct non-requester approvals; prevent duplicate votes and requester self-approval. Apply the proposal only at the approval threshold. | Git approval transactions enforce distinct reviewers and apply the proposal at the configured threshold. | Test one approval leaves the old structure active, the second applies it, duplicate/self approvals fail, and concurrent votes are both retained. Confirm each client refreshes to the same committed result. |
| Reject a change | A non-requester can reject; the rejected proposal must not modify the project structure. | Git rejection transaction is present. | Test rejection against concurrent approval and verify the project remains unchanged, the requester can submit a later proposal, and the rejection remains visible in the history. |
| Withdraw/discard | A requester can withdraw their own pending proposal; local drafts can be discarded. Other users cannot withdraw it. | Git withdrawal and local draft discard paths are present. | Test requester authorization, refusal for other users, withdrawal racing with approval/rejection, and recovery after a failed push. Ensure the dialog and project status refresh correctly. |
| Approval dialog lifecycle | Eligible reviewers see the proposal details and can approve, reject, or close the dialog without deciding. | The original approval dialog is present and wired to Git transactions. | Closing a dialog currently leaves the request ID in `_shown_approval_requests`; remove that marker when the dialog is dismissed so the reviewer can reopen and decide later. Test dismiss/reopen, failed decision retry, and refresh. |
| Approval results and audit log | Preserve requester, proposal, status, reviewers, approval/rejection decisions, and the decision history shown by the Approval Log. | The UI reads `change_history`; the service archives withdrawn and superseded requests, but completed approval/rejection decisions are not consistently added. | Archive every terminal request (approved, rejected, withdrawn) with its proposal, requester, reviewer names, result, and timestamps. Make the Approval Log complete across restart and clients; test that no decision disappears when the next proposal is submitted. |
| Legacy callbacks | Keep each original project action reachable and functional. | Some preserved GUI callbacks still have old database/worker fallback code or migration TODOs. | Audit menu commands and callbacks; route supported operations through Git/bridge services and delete obsolete fallback branches. No clickable control may fail because a deleted database/worker module is imported. |

### Project acceptance criteria

- The complete project structure survives clone, refresh, application restart, proposal submission, approval, rejection, and withdrawal.
- The two-approval rule is enforced by metadata transactions, not only by GUI state.
- Conflicting or failed Git operations are explicit to the user and do not report success or discard local work.
- The project-structure editor, approval dialog, and Approval Log are usable from the restored GUI.

### Project data and validation contract

Preserve the six project statuses exactly: `Not Started`, `Active`, `Postponed`, `Completed`, `Post Launch`, and `Canceled`. Project codes are 2-5 letters with no spaces. Levels are numbered `01` through `99` and sorted numerically; shots use `XX` or `XXY`, where `XX` is `01`-`99` and `Y`, if present, is uppercase. A level retains its subtitle, shots, and settings. Character, prop, setting, and shot names must be non-empty and unique within their existing scope; character/prop/setting name uniqueness is case-insensitive. Preserve the existing normalization and error behavior when moving these rules to Git-backed paths.

## Blender file workflow parity

| Capability | Pre-rewrite behavior to preserve | Current implementation | Remaining work and acceptance |
|---|---|---|---|
| Command-bar path generation | Generate the established filename and project/scene directory for each Blender action; preserve version numbering and sanitization. | `BlenderFile` path generation is unchanged from the baseline and the Main-tab creation command reaches Blender. | Add table-driven tests for all eight actions, required selections, output filenames, paths, sanitization, and version formatting against baseline examples. |
| Create a new asset | Create the target with Blender, never overwrite an existing file, and initialize the action-specific checklist. Fossa must not create directories or write the asset. | Fossa queues a `create_file` command; Blender validates the target and saves it. A mocked Blender test covers initial checklist persistence and overwrite refusal. | Verify project-directory validation, every action's checklist, target collision, save failure, timeout, Blender not running, duplicate command delivery, and Fossa restart. Ensure Fossa only sends a command and consumes a result. |
| Open an existing/recent asset | Open the selected file in Blender and reserve the checkout for the selected artist. | Git checkout and Blender launch paths exist for All Files and Recent Files. | Remove Fossa's `Path.is_file()`/share-stat checks, send an open command to Blender, and use Blender's result to confirm success or report failure. A failed open must release the reservation; a failed release must be shown explicitly. |
| Checkout exclusivity | Only one artist may own a checkout at a time; checkout state is visible in Fossa and released by check-in. | Git transactions prevent competing checkouts; a three-client conflict test exists. | Test simultaneous attempts, stale local clones, offline remotes, lost push acknowledgements, process restart, and duplicate requests. A losing client must not open/edit the file. |
| Stale checkout recovery | Clear a reservation only when the owner is no longer editing the asset; never silently steal an active checkout. | Safe stale-checkout release is a TODO. | Implement a confirmation/recovery protocol that distinguishes an active Blender session from a crashed or closed one. Test active, closed, crashed, offline, and ambiguous cases. Preserve the lock on ambiguity. |
| Checklist and notes | Preserve checklist values and notes across Blender saves, increments, synchronization, check-in, and reopening. Changes must be saved before Fossa or Blender closes. | Blender stores local metadata in the `.blend` file and queues metadata updates; tests cover a mocked save and one bridge lifecycle. | Test every checklist item and notes through save/reopen, offline queueing, retry, increment, check-in, and Blender/Fossa restart. A failed Git sync must remain visibly unsynced and retryable; it must not erase the local `.blend` values. |
| Increment | Select the next version, reserve it, save it with Blender, and move the checkout only when the save succeeds. Preserve checklist/notes and update file lists. | Git metadata increment and Blender save-request paths exist; metadata-level increment tests exist. | Test actual Blender-side save success/failure, target collision, rapid repeated increments, save ordering, retry after Git failure, and check-in racing with an increment. Do not mark the new version current before Blender confirms the save. |
| Check-in | Persist the latest checklist/notes, then release the checkout. Failed persistence must not falsely release a checkout or lose retryable data. | Explicit Blender “Check In and Close” request and Git check-in metadata transaction exist. | Test save-before-check-in ordering and failures at each boundary. Verify Fossa and other clients see the latest metadata only after a successful transaction. Do not promise automatic close check-in until a supported and tested close signal exists. |
| SSOT checklist completion | An asset may request SSOT only after every item in its action-specific checklist is complete. | The checklist data and old `BlenderFile` readiness logic exist; the Git-backed SSOT workflow does not. | Add Git metadata state for SSOT requests and decisions, enforce checklist completion in the transaction service, and reject self/duplicate decisions. |
| SSOT approval and file transition | Require two distinct approvals for an SSOT unlock/transition. Preserve the file's SSOT status and approval count. The Blender file operation must succeed before metadata claims the transition completed. | SSOT unlock currently displays an “unavailable” message. The Git service has no SSOT transition. | Implement proposal, approve, reject, and result UI. Send the actual rename/copy/save operation to Blender; Fossa must never copy or rename the `.blend` file. Test failed Blender operations, concurrent approvals, retries, and consistency of the source/target metadata. |
| All Files inventory | Show known assets with project, scene/shot/character/setting/prop, version, action, WIP/SSOT status, checklist completion, and unlock approvals. | Rows are assembled from Git file metadata, recent files, and active checkouts. New/legacy files are not discovered by scanning the share. Current rows use a generic “Blender” action and only a checklist count. | Define and implement metadata registration/migration for all known assets without Fossa scanning the share. Persist the complete legacy metadata payload when a file is created/opened. Restore the action label, labeled details, checklist `complete/total`, status, and SSOT approval fields. |
| Recent Files | Show recent path, artist, open date, and status; reopen with a fresh checkout. | Recent paths are recorded and the table is present. | Persist an open timestamp and display it; the current row date is blank. Test sorting, multiple artists opening the same asset, unavailable assets, and metadata after check-in. |
| File metadata popup | View the selected file's checklist and notes, with the original status and metadata context. | A popup exists for checklist and notes. | Compare fields and presentation with the baseline; test empty/malformed records and ensure viewing does not write to the share. |
| Open/save failure reporting | Blender reports missing files, permission errors, load errors, and save errors to Fossa with enough context to recover checkout state. | `report_open_failure` exists but is not connected to Blender's supported open-error path. | Wire supported Blender error reporting and add explicit bridge handling. Test missing path, inaccessible share, corrupt/unloadable file, save failure, and lost response. Fossa must display actionable errors and must not infer success from a launched process. |
| Close and command recovery | Handle Blender file switching/closing and Fossa/Blender restarts without losing unsynced work or permanently stranding queue entries. | The add-on uses load/save handlers; safe close detection, a command processing lease, and terminal-command retention cleanup remain TODOs. | Implement recoverable command leases and bounded retention. Use supported Blender 4.4 lifecycle behavior; test crashes at each command state and ensure a recovered command cannot save twice or overwrite a target. |

### Checklist compatibility contract

The `SSOT_CHECKLISTS` mapping in `gui/objects/BlenderFile.py` is identical to the pre-rewrite baseline. Its eight action mappings currently contain 65 items total, all initially `False`. Keep the action-to-list mapping, exact labels, insertion order, defaults, and values unchanged. Add a regression test with an explicit expected mapping; do not make a test depend on historical Git objects being present.

The exact current labels are:

- **Work on a character model (18):** Both object and data blocks are properly named; Faces the -Y direction; Has correct pivot placement; Transforms are applied; Geometry is manifold; Has proper edge flow; Mostly quads; Topology is even; No n-gons; Has few poles; No 6+ poles; Has appropriate normal directions; Has appropriate poly count; Is UV-unwrapped; Only one UV map; No overlapping UVs per material; Minimal UV stretch; Model has at most two materials.
- **Work on a character rig (10):** Rig is properly named through ARP; All parts of character are rigged; Rest pose is T-Pose; All Eye shape keys are present; All Eyebrow shape keys are present; All Nose & Mouth shape keys are present; All Expression shape keys are present; All deformations are believable; Eyes and jawbone move correctly with bones; All rig tests have passed.
- **Work on a prop (18):** Both object and data blocks are properly named; Faces the -Y direction; Has correct pivot placement; Transforms are applied; Geometry is manifold; Has proper edge flow; Mostly quads; Topology is even; No n-gons; Has few poles; No 6+ poles; Has appropriate normal directions; Has appropriate poly count; Is UV-unwrapped; Only one UV map; No overlapping UVs per material; Minimal UV stretch; Model has at most two materials.
- **Graybox (2):** Layout matches animatic; Cameras match animatic.
- **Animate characters with graybox (7):** Characters move believably in space; Characters follow the animatic; No hairs or clothes clipping; No rigs have been scaled in any way; All rig motion is done on the rig using c_traj; Animation layers are baked to one layer; Goo Physics are baked.
- **Work on a set (7):** Set looks good; Set includes extras as needed; Set extras are animated; Set extras are parented to empties; Set is combined into minimal materials; Set has one UV map per object; Set has no overlapping UV islands per material.
- **Test character materials on set (2):** Materials look good with the set; Materials make sense with the lighting.
- **Composite a shot (1):** Composite matches the visual style.

## Explicit migration TODOs to close

These are tracked both here and by source comments where applicable:

- Port or remove remaining legacy GUI callbacks so they no longer depend on deleted database/worker modules.
- Move all share-path checks and file-open attempts from Fossa to Blender; connect `open_failure` to a supported Blender error path.
- Implement Git-backed SSOT request, approval, rejection, and final status transitions, with Blender performing any asset-file operation.
- Design safe stale-checkout recovery and supported Blender close/file-switch behavior.
- Add processing leases for commands interrupted by a Blender/Fossa crash, plus retention cleanup for completed/failed commands.
- Make the Fossa relaunch action actually relaunch the current command rather than only closing the window.
- Complete local command/result recovery so a timeout or restart cannot strand or replay a file operation unsafely.
- Add macOS/Blender 4.4 tests and concurrent create/checkout tests against a mounted test share.
- Restore the missing All Files action/checklist/date fields and complete metadata registration for previously unknown files.
- Complete approval-history persistence and make dismissed approval dialogs reopenable.

## Required automated validation

### Project tests

- Create and read projects from three independent clones.
- Exercise all structure editor fields and add/bulk-add/rename/remove operations.
- Save, reopen, and discard local drafts; reject stale-base submissions.
- Submit a proposal from User A; confirm User B and User C can review it, User A cannot review it, one approval is insufficient, and two distinct approvals apply it.
- Test duplicate approval, rejection, competing approval/rejection, withdrawal, failed push, retry, and durable terminal history.
- Dismiss an approval popup and verify it can be reopened later.

### File and Blender tests

- Verify exact checklist mapping against a checked-in expected fixture and verify every action starts with all items unchecked.
- Test all eight command-bar path/action combinations and file creation without Git.
- Test refusal to overwrite, invalid/missing project directory, Blender save failure, missing/inaccessible source, and Blender-reported open failure.
- Exercise checkout, metadata update, increment, check-in, and SSOT transitions with success and failure injected before and after each Git/Blender boundary.
- Verify checklist/notes persistence across save, reload, offline retry, increment, and check-in.
- Verify file-list metadata, dates, status, action, checklist ratio, SSOT approvals, and notes for both new and pre-existing records.
- Assert Fossa never reads or writes network-share asset paths; only Blender performs asset file I/O.
- Test command/request idempotency, interruption recovery, Fossa restart, Blender restart, and absence of duplicate or stale command execution.

### Three-user scenario suite

Use three independent local clones connected to one temporary bare Git remote. Keep the `.blend` test assets outside the repositories to prove metadata operations do not modify asset contents.

1. **Project edit and approval:** User A edits project structure/status; Users B and C receive the proposal; one approval leaves the original state unchanged; the second applies the proposal on all clients.
2. **Project rejection and withdrawal:** User B rejects A's proposal and the structure remains unchanged; A can start a new proposal; A can withdraw it; other users cannot withdraw it.
3. **Competing checkout:** Users B and C attempt the same file concurrently; exactly one reservation succeeds and only that user may open/edit. Test successful check-in and failed check-in.
4. **Increment and check-in:** A checks out a file, changes checklist/notes, increments, saves with Blender, and checks in. B and C see the correct owner, version, checklist, notes, and released checkout.
5. **Create and open failures:** Run creation without Git and with Git; test an existing target, missing share path, Blender launch/open/save failure, timeout, and rollback. Verify Fossa never creates or removes the asset.
6. **Offline/restart:** Disconnect the remote while Blender edits checklist/notes; save, restart Fossa, reconnect, retry, and verify data is neither lost nor duplicated.
7. **SSOT:** Complete the exact checklist, request approval, approve/reject with two users, and test Blender success/failure during the SSOT file transition.

## macOS production-readiness gate

Before calling parity complete, run the three-user scenarios on the supported macOS setup with Blender 4.4, a disposable GitHub metadata repository, and a mounted test share. Confirm actual Blender handler behavior, `open -a` launch arguments, share permissions, file-open/save failures, and synchronization after application restarts. Keep the test repository and assets disposable. Do not test by modifying production assets.

## Deliberate non-goals

- Recreating the old shared JSON database, SMB file locking, database workers, or their recovery mechanics.
- Letting Fossa scan or directly manipulate the network share to populate metadata.
- Making Git store Blender asset bytes.

These mechanisms are replaced by Git transactions for metadata and Blender-owned asset I/O. User-visible project/file behavior and the exact checklist contract are not optional.
