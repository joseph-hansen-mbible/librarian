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
- Git metadata is rooted at `fossa-data/metadata.json` in the hardcoded `museumofthebible/blender-tools` repository; Blender shutdown and native incremental-save outcomes use the custom Blender handlers when available.
- Each user's latest `FOSSA_VERSION` is published to Git metadata; Fossa requires an update when at least two other recorded users are running a newer version.
- Saving a managed file outside the configured network folder creates a local, unmanaged copy and checks in the shared source; local copies do not enter shared file lists or checkout state.
- Project and SSOT decisions are archived in Git metadata; dismissed project-approval dialogs can be reopened.
- All Files shows action, parsed asset details, checklist ratio, and SSOT approval count; an All Files entry without file metadata is initialized from its filename on checkout.
- Blender owns file opening, creation, and SSOT-copy operations. Only paths listed in All Files (file metadata, current files, or recent files) are checkout-managed; project-folder location alone is not enough. Blender closes a listed file only after Fossa confirms the checkout is denied. Unlisted or unverified files remain open.

Known incomplete or regressed behavior:

- “Fix Crashed Checkouts” is an explicit, audited manual release; it cannot verify that another artist's Blender process has actually stopped.
- Blender commands stuck in `processing` have no recovery lease, and completed/failed command records have no retention cleanup.
- File inventory is not generally discovered by scanning the share. Managed files enter the inventory when created in Fossa or first checked out; recognized filenames seed their action details and checklist. The manual “Fix Missing Incrementals” scan can recover unregistered sibling versions even when the newest known version is SSOT.
- Increment target preflight and Git reservation are not atomic with the network-share save; a physical target collision racing the preflight needs production validation.
- The configured Blender 4.4.3 build exposes `exit_pre` and `save_incremental_post`, but not `save_incremental_fail`; the latter handler is therefore optional and was not exercised in this build.
- Real Blender 4.4, macOS, mounted-share, and GitHub testing remains outstanding.

## Project workflow parity

| Capability | Pre-rewrite behavior to preserve | Current implementation | Remaining work and acceptance |
|---|---|---|---|
| Create a project | Create a project with name, status, and project code; derive its folder from the configured network root and project name. | The Projects dialog records project metadata and creates `<Network Folder>/<Project Name>` when it does not exist. It can reuse an existing directory; a missing network root or invalid folder name is reported. If metadata creation fails, Fossa removes only the newly created empty directory. | Test all fields, validation errors, duplicate IDs, directory permission failures, cleanup after metadata failure, and a newly created project and folder being visible from all three clients after refresh. |
| Browse and inspect projects | List projects; select one to inspect status, code, directory, characters, levels, shots, props, and settings. | Project records are loaded from Git into the preserved Projects UI. | Verify remote refresh and selection behavior with empty and populated structures, including nested level data and status. Test invalid/missing metadata without silently presenting a misleading project. |
| Edit project structure | Edit characters, props, levels/scenes, level subtitles, shots, settings, status, and project code. Add, bulk-add where offered, rename, remove, and retain the established validation and ordering rules. | The original structure editor and its local draft handling remain. Git-backed submission is present. | Add interaction tests for every editor operation, bulk input, validation, draft save/reopen/discard, and project selection changes. Compare normalized structures and validation behavior with the baseline. |
| Submit a change | Submit a proposal against the structure on which the draft was based; reject stale proposals and a second simultaneous pending proposal. | `transact_submit_project_change` checks the base structure and pending request. | Test two clients editing from the same base: only the first valid proposal may become pending; the other must receive a clear conflict and retain or recover its draft. |
| Approve a change | Require two distinct non-requester approvals; prevent duplicate votes and requester self-approval. Apply the proposal only at the approval threshold. | Git approval transactions enforce distinct reviewers and apply the proposal at the configured threshold. | Test one approval leaves the old structure active, the second applies it, duplicate/self approvals fail, and concurrent votes are both retained. Confirm each client refreshes to the same committed result. |
| Reject a change | A non-requester can reject; the rejected proposal must not modify the project structure. | Git rejection transaction is present. | Test rejection against concurrent approval and verify the project remains unchanged, the requester can submit a later proposal, and the rejection remains visible in the history. |
| Withdraw/discard | A requester can withdraw their own pending proposal; local drafts can be discarded. Other users cannot withdraw it. | Git withdrawal and local draft discard paths are present. | Test requester authorization, refusal for other users, withdrawal racing with approval/rejection, and recovery after a failed push. Ensure the dialog and project status refresh correctly. |
| Approval dialog lifecycle | Eligible reviewers see the proposal details and can approve, reject, or close the dialog without deciding. | The close callback is forwarded through the Projects wrapper, clearing the shown-request marker so the dialog can be reopened. | Test the real wrapper-to-dialog callback path, dismiss/reopen, failed decision retry, and refresh in the live GUI. |
| Approval results and audit log | Preserve requester, proposal, status, reviewers, approval/rejection decisions, and the decision history shown by the Approval Log. | Project decisions are archived with proposal and timestamps; SSOT decisions are retained in per-file history and shown in the Approval Log. | Exercise every terminal decision through the live GUI and verify history after restart and from multiple clones. |
| Legacy callbacks | Keep each original project action reachable and functional. | The active entry point routes project creation, editing, approval, file actions, and menu commands through Git and the local bridge; older helper modules retain fallback branches. | Verify each visible project action from the active GUI while connected and disconnected; isolate any fallback that can still be reached and fails unexpectedly. |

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
| Create a new asset | Create the target with Blender, never overwrite an existing file, and initialize the action-specific checklist. Fossa must not write or otherwise manipulate the `.blend` asset. | Fossa queues a `create_file` command; Blender validates the target, creates required asset subdirectories, and saves it. A mocked Blender test covers initial checklist persistence and overwrite refusal. | Verify project-directory validation, every action's checklist, target collision, save failure, timeout, Blender not running, duplicate command delivery, and Fossa restart. Ensure Fossa only sends a command and consumes a result. |
| Open an existing/recent asset | Open the selected file in Blender and reserve the checkout for the selected artist. | Git checkout and Blender launch paths exist for All Files and Recent Files. Fossa does not stat the share path; Blender owns the open attempt. Failed commands release the matching checkout and show release errors. | Verify real Blender open success, missing/inaccessible/corrupt files, restart, and failed rollback against the custom build and mounted test share. |
| Checkout exclusivity | Only one artist may own a checkout at a time; checkout state is visible in Fossa and released by check-in. | Git transactions prevent competing checkouts for All Files entries. Blender closes a listed file when Fossa confirms checkout denial; an unlisted file, or one whose membership cannot be verified because the bridge is unavailable, remains open with a warning. | Test simultaneous attempts, stale local clones, offline remotes, lost push acknowledgements, process restart, duplicate requests, and late checkout responses. A losing client must not remain in the file; late reservations must be released. |
| Stale checkout recovery | Clear a reservation only when the owner is no longer editing the asset; never silently steal an active checkout. | “Fix Crashed Checkouts” lists reservations and releases only one selected checkout after a strong warning and confirmation; release is actor/time audited. The checked-out artist is prompted after 12 hours to keep working or check in. Neither path independently detects whether the remote Blender process is alive. | Test confirmation, targeting, audit record, reminder timing, and offline failure. Keep recovery manual and explicit; preserve the lock unless an operator confirms it is safe to release. |
| Checklist and notes | Preserve checklist values and notes across Blender saves, increments, synchronization, check-in, and reopening. Checking in on exit is separate from saving the `.blend` file; choosing “Don't Save” still releases the checkout. | Blender stores local metadata in the `.blend` file and queues metadata updates; an orderly file switch or exit queues the latest checklist/notes for check-in even when the asset has unsaved changes. | Test every checklist item and notes through save/reopen, offline queueing, retry, increment, check-in, and Blender/Fossa restart. A failed Git sync must remain visibly unsynced and retryable; it must not erase the local `.blend` values. |
| Increment | Select the next version, reserve it, save it with Blender, and move the checkout only when the save succeeds. Preserve checklist/notes and update file lists. | When the source is checked out, PowerSave passes its unique selected target to Fossa's reserve-before-save increment operator; sequential increments and skipped occupied version numbers are supported. Direct next-version Save As operations are also recognized in `save_post` and migrate the checkout without a second save. Completed increment requests are cleared so later saves can advance again. | Verify real save success/failure and target collision. Cover the race between target preflight, Git reservation, and physical save, plus retries and check-in concurrency. |
| Check-in | Persist the latest checklist/notes, then release the checkout. Failed persistence must not falsely release a checkout or lose retryable data. | Blender queues check-in when switching away from a checked-out file and on orderly shutdown, regardless of save state; the bridge polling timer stops during shutdown to prevent a late re-checkout. A Blender crash still requires explicit stale-checkout recovery because no exit handler can run. | Test switch ordering, “Don't Save,” shutdown, check-in failure visibility, and Git failure boundaries on the custom build. Confirm queued check-ins are processed after Fossa restart and completion for an old file cannot close a newly opened file. |
| SSOT checklist completion | An asset may request SSOT only after every item in its action-specific checklist is complete. | The Git transaction rejects missing or incomplete checklists and requests while another artist has the file checked out; a completed checked-in file can be submitted without reopening it. | Test eligibility and rejection paths in the live GUI as well as metadata transactions. |
| SSOT approval and file transition | Require two distinct approvals. Preserve the WIP file and its history; claim SSOT only after Blender creates the copy successfully. | Git tracks requests, distinct approvals/rejections, and history. After two approvals, the second approver launches their configured Blender to save an `_ssot_` copy; Git promotes metadata only after Blender reports success. | Validate real Blender copy/open/save behavior, failed copy/retry, target collisions, and concurrent clients. The WIP remains in place. |
| All Files inventory | Show known assets with project, scene/shot/character/setting/prop, version, action, WIP/SSOT status, checklist completion, and unlock approvals. | Git file metadata is registered for Blender-created files and inferred from recognized filenames on first checkout; rows show concise action labels, details, checklist fractions by default (with an Appearance option for percentages), status, and approval count. Type and text filters work together; SSOT rows are green and complete, unrequested WIP rows are yellow. Selected-file notes are shown in the sidebar. The Tools menu has a manual scan to register missing numbered Blender versions from the mounted share without moving existing checkouts. | Test registration of all command-bar actions and older records, malformed optional metadata, sorting/filtering/selection preservation, and status refresh across clients. |
| Recent Files | Show recent path, artist, open date, and status; reopen with a fresh checkout. | Git records per-artist recent paths and timestamps; the table displays dates and reopens through checkout plus Blender command. | Test sorting, multiple artists opening one asset, unavailable assets, date formatting, and metadata after check-in. |
| File metadata popup | View the selected file's checklist and notes, with status and asset context. | The popup displays path, project/action/context fields, version, status, SSOT approval count, checklist, and notes. | Test empty/malformed records and long checklists; ensure viewing does not write to the share. |
| Open/save failure reporting | Blender reports missing files, permission errors, load errors, and save errors to Fossa with enough context to recover checkout state. | Open commands carry Blender's completed/failed result to Fossa; failed opens trigger checkout rollback. Increment and explicit check-in save failures retain or mark checkout state rather than reporting success. | Verify real permission, corrupt-file, save, lost-response, and rollback failures. The old standalone `open_failure` bridge action is not the active command path. |
| Close and command recovery | Handle Blender file switching/closing and Fossa/Blender restarts without losing unsynced work or permanently stranding queue entries. | Startup handlers check in files on orderly switch/exit regardless of save state. Only confirmed All Files checkout denials force a blank file; unverified checkouts remain open with a warning. A crash can leave a stale checkout for explicit recovery. Stale checkout responses trigger cleanup without affecting the currently open file. Command leases and terminal-record cleanup are not implemented. | Validate the custom Blender process behavior, Fossa/Blender restarts, file-switch save prompts, and pending queue recovery. Do not replay an interrupted file operation without a safe lease/idempotency design. |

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

Remaining implementation and validation work:

- Add processing leases for commands interrupted by a Blender/Fossa crash, plus retention cleanup for completed/failed commands.
- Persist and recover the in-memory command-to-checkout/SSOT mapping across Fossa restarts; avoid ambiguous replay after a timeout.
- Test file actions, malformed/legacy metadata, and the physical increment-target race.
- Validate the active GUI's project, file, approval, and recovery workflows end to end on the supported workstation.
- Validate custom Blender shutdown, file-switch, open, increment, check-in, and SSOT-copy behavior with a mounted test share.
- Add macOS tests with the custom Blender build, concurrent create/checkout tests, and a disposable GitHub metadata repository.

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
