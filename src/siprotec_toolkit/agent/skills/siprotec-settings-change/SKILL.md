---
name: siprotec-settings-change
description: Review or prepare a SIPROTEC 5 settings change safely - compare TEA-X exports, edit only a copy, and prove after import that nothing else changed.
---

# Settings change on a copy, proven by diff

Hard rules: never write to a live relay; never overwrite a source file; the engineer imports into a DIGSI project
COPY and approves every import. You prepare files and prove results.

Review a change someone made:
1. `diff_teax` before vs after export. Group the differences by function and explain each in plain words.
2. `check_supervision` on the same pair (or the station SCDs) to catch GOOSE/SV supervision references an import
   cleared.
3. Look up why a setting matters with `search_manuals` and cite document and page.

Prepare a change:
1. `find_settings` to get the DIGSI uid of each setting (never guess a uid).
2. `edit_teax_copy` from the source export to a NEW output path with {uid: raw value}. It returns the verified diff;
   check it shows only the intended settings.
3. Hand the file to the engineer to import into a project copy. Do not do the import yourself unless the engineer
   explicitly asks, and never into the live project.
4. After the engineer re-exports: `diff_teax` source vs re-export and `check_supervision`, and report any change
   that was not intended.
