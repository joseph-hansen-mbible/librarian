# Quality of Life Improvements and UI Papercuts
## Bugs
_Fix bugs first!!!!_
## Features
_P1: Do first, P2: once P1 is done, P3: nice-to-have_
- [ ] **P3** Auto-reconnect to network drive if disconnected. Not sure about feasibility- needs to work on MacOS for sure, other OS don't matter as much. Is it even possible? Will need to research. What if the Settings have fields for the SMB fields (location, username, password)? Settings are only saved locally, but I should probably still encrypt that in storage, at least username/password
- [ ] **P2** Add to a project (in Edit Project) fields for some files: Script, Storyboard. Paths must point to shared drive. Buttons to set this in Edit Project. Requires two approvals. Buttons in Project View to open these files. Types: .pdf, .ai, .fadein 
- [ ] **P3** Project Reports: Status Report- printable table, WIP/SSOT status of everything, characters, levels, settings, props. No files exist for that thing- Not Started status. Generate as PDF.

## UI Improvements
### General
- [ ] **P3** Add a font-selection option to Appearance menu
- [ ] **P2** On larger font sizes, approval popups are slightly too short, buttons are cut off
### All Files table

- [ ] **P2** Project column is way too wide by default, make same default width as Status
- [ ] **P2** Alternating row colors- subtle. Needs to respect the SSOT rows and 100% not-requested rows.
- [ ] **P2** Files with notes need some kind of visual indication.  


--------

# Changelog
## Fossa 2.4 (Jan 2)
### Features
- [x] If it's not already open, open Pending Approvals window every morning at {time} - choosable between 7-9 AM. Probably need a time-zone selection in settings also. 

### UI Improvements
#### All Files table
- [x] Checklist tooltips: "Is it possible to do tooltips? It ’d be nice if when you hover over the “15/18” you could see a bullet list of the outstanding items"

## Fossa 2.3 (Dec 2)
### Bugs
- [x] PowerSaving works in Blender, but Fossa does NOT handle it correctly. Fossa only shows _01, doesn't add the new _02 or _03 files, and, when someone closes the _03 file, the _01 checkout doesn't checkin. _01 checkout never updates to _02 or _03. Major high-priority bug.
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