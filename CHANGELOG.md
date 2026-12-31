# Changelog

## Fossa 2.5.1 (in dev)

### Features
- [x] Add a persistent Light / Dark theme selector under Appearance
- [x] Format Approval Log to be readable
- [x] UI speedups:
  - File rows rebuild about 75% faster (22 ms to 5 ms in testing) and no longer re-check the network drive on every refresh
  - The Project tab and the rest of the window no longer pause while Fossa checks GitHub every 5 seconds
  - The Checklists tab also refreshes without re-checking the network drive

### Bug Fixes
- [x] Open the latest increment when using the command bar (#50)
- [x] Allow scrolling long file checklists
- [x] Recognize tracked Blender files opened through filesystem path aliases
- [x] Fix Fossa.spec for About > About Fossa menu on MacOS
- [x] Show SSOT unlocks in Pending Approvals and preserve a recoverable backup until unlock metadata is saved
- [x] A disconnected network drive could give a false positive for SSOT unlock success
- [x] SSOT unlocks weren't showing in Pending Approvals
- [x] Release the pending increment checkout when switching to a local copy

----------

## Fossa 2.5
### Features
- [x] Help menu
- [x] Read-only Outstanding Approvals view for approvals awaiting another reviewer
- [x] Project-specific character rig checklists with a project filter and two-approval gating, editable SSOT checklists, and requester withdrawal of pending checklist changes (https://github.com/joseph-hansen-mbible/librarian/issues/42)
- [x] Outstanding Approvals Button (https://github.com/joseph-hansen-mbible/librarian/issues/46)


### UI Improvements
#### General
- [x] Files with notes have icon (choosable)
- [x] Split command row into four on very large text sizes 
    - _This works up to 16pt, which is **massive**. Anything larger than that will probably break the layout in different ways._

#### Recent Files
- [x] Remove redundant Status column
----------

## Fossa 2.4.7

### Bug Fixes
- [x] SSOT Files aren't created after approvals
- [x] Shots aren't sorted alphabetically
- [x] Fixed evil permanent banana problem

### UI Improvements
#### General
- [x] Fix widths of Currently Checked Out and Recent Files: 1:2 instead of 1:1 

#### All Files
- [x] Hide WIP files if there's a SSOT version (#36). Checkbox- on by default
- [x] Remove useless label

-------

## Fossa 2.4.6

### Bug Fixes

- [x] "Show Only Mine" checkbox for recent files wasn't being used on updates, just first population
- [x] Discard Pending SSOT Copies for edge cases where the SSOT file was deleted pre-2.4.5
- [x] Fixed shot numbering convention
---

## Fossa 2.4.5

### Features

- [x] SSOT unlock (and remove existing SSOT approvals)

### UI Improvements

#### All Files

- [x] Alternating row colors
- [x] Combine Status and Approvals into one

---

## Fossa 2.4

### Features

- [x] Mechanism for local, non-prod copies. Ideally automatic, saving outside the shared drive is considered a local copy, not checked-in or checked-out, must not break incremental flow (see https://github.com/joseph-hansen-mbible/librarian/issues/2)
- [x] Publish References.FOSSA_VERSION to each user's git metadata. If User A is on 240, and User B and User C are on 250, User A is locked out from Fossa until they update. Opening Fossa shows only "You must update to the latest version!" If only one user is ahead of other users, that's fine (testing)- but if two or more are ahead, must update.
- [x] If it's not already open, open Pending Approvals window every morning at {time} - choosable between 7-9 AM. Probably need a time-zone selection in settings also.
- [x] Add to a project (in Edit Project) fields for some files: Script, Storyboard. Paths must point to shared drive. Buttons to set this in Edit Project. Requires two approvals. Buttons in Project View to open these files. Types: .pdf, .ai, .fadein
- [x] Project Reports: CSV status report for characters, levels, shots, settings, and props. Prefer SSOT; otherwise choose the latest WIP version. Assets without files are Not Started.
- [x] Can't request SSOT Approval if the WIP file is still open. If you do, you'll get a popup with a "Check-In and Request SSOT" action.
- [x] Font Selection in Appearance menu

### UI Improvements

#### General

- [x] Clean up Tools menu, add Fixes and Diagnostics submenus
- [x] On larger font sizes, approval popups are slightly too short, buttons are cut off

#### All Files table

- [x] Checklist tooltips: "Is it possible to do tooltips? It ’d be nice if when you hover over the “15/18” you could see a bullet list of the outstanding items"
- [x] Project column is way too wide by default, make same default width as Status
- [x] Moved Details column to first position
- [x] On populate or update, sort by Details so versions are grouped together
- [x] Increased row spacing
- [x] Items in SSOT approval should also have yellow background until approved https://github.com/joseph-hansen-mbible/librarian/issues/7
- [x] Default "Show only latest version of each file" on

#### Currently Checked-Out table

- [x] Highlight this user's checkout, if exists- dark blue background

#### Recent Files table

- [x] Highlight mine with dark blue background
- [x] Fix note section height
- [x] Increased row spacing
- [x] Limit recent files to 8, sort by recently opened https://github.com/joseph-hansen-mbible/librarian/issues/9
- [x] Prettify date
- [x] Show Only Mine filter

---

## Fossa 2.3 (Dec 2)

### Bugs

- [x] PowerSaving works in Blender, but Fossa does NOT handle it correctly. Fossa only shows \_01, doesn't add the new \_02 or \_03 files, and, when someone closes the \_03 file, the \_01 checkout doesn't checkin. \_01 checkout never updates to \_02 or \_03. Major high-priority bug.
- [x] Add a manual "Fix Missing Incrementals" tool to find existing numbered Blender files on the network share and register them in Fossa without changing active checkouts.

### Features

- [x] If any file remains checked out without a checkin by the same person for more than 12 hours, give them a popup: {file} has been checked out for more than 12 hours. Are you still working on this file? Yes/No

### UI Improvements

#### All Files table

- [x] Add file notes over on right sidebar
- [x] Color rows that are SSOT differently. dark green background
- [x] Change checklist from "X/Y" to a percentage? Nobody likes this idea but me, roll it back. Add a checkbox to Appearance menu, default off, for Show Checklist As Percentages, so I can still have it how I like it
- [x] Checkbox with filtering stuff: "Show only latest version of each file"
- [x] Any files that have 100% checklist but haven't been SSOT requested, yellow background with black text
- [x] Add a dropdown filter for Type under the search bar. These show up as eg "prop" for "work on a prop"- dropdown is visually more concise, but this doesn't change the actual type data. The Type column also visually needs to show more concise labels
