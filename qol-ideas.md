# Quality of Life Improvements and UI Papercuts

## Bugs

_Fix bugs first!!!!_

## Features

_P1: Do first, P2: once P1 is done, P3: nice-to-have_

- [ ] **P3** Auto-reconnect to network drive if disconnected. Not sure about feasibility- needs to work on MacOS for sure, other OS don't matter as much. Is it even possible? Will need to research. What if the Settings have fields for the SMB fields (location, username, password)? Settings are only saved locally, but I should probably still encrypt that in storage, at least username/password
- [ ] **P3** Project Reports: Status Report- printable table, WIP/SSOT status of everything, characters, levels, settings, props. No files exist for that thing- Not Started status. Generate as PDF.

## UI Improvements

### General

- [ ] **P3** Add a font-selection option to Appearance menu
- [ ] **P2** On larger font sizes, approval popups are slightly too short, buttons are cut off
- [ ] **P2** Add a light theme

### All Files table

- [ ] **P2** Alternating row colors- subtle. Needs to respect the SSOT rows and 100% not-requested rows. However, alternating row colors shouldn't be per row, they should be per file versions. So A_01 and A_02 are both "light", then the next chunk of B_01 and B_02 are both "dark"
- [ ] **P3** Files with notes need some kind of visual indication. Can we put emojis in the row? They're Unicode, so it should work (depending on font)
- [ ] **P3** Combine Status and Approvals into one? Status is "WIP", "0/2 ✓", "1/2 ✓", "SSOT"? Get team input on this before testing

### Recent Files table

- [ ] **P2** "Show Only Mine" checkbox
- [ ] **P2** Pretty format date- relative (10 min ago, 9 hours ago, 3 days ago, etc). Use https://github.com/django/django/blob/main/django/utils/timesince.py as reference. Make date column less wide
