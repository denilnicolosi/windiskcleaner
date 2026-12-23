# Adding a cleanup rule

A rule is one entry in `RULES` in [`src/windiskcleaner/rules.py`](../src/windiskcleaner/rules.py). No
other code changes are needed: the scanner sizes the folder, the advisor turns it into a
recommendation, the UI shows it.

```python
Rule(
    "poetry_cache",                         # unique id
    "dev",                                  # category: a `cat.*` key of strings.py
    (rf"{L}\pypoetry\Cache",),              # paths: %VARIABLES% and * wildcards allowed
    Safety.SAFE, Action.DELETE,
    "Poetry cache",                         # title: a string, or (english, italian)
    (
        "Downloaded packages kept to speed up installs. Downloaded again when needed.",
        "Pacchetti scaricati per velocizzare le installazioni. Si riscaricano quando servono.",
    ),
),
```

## Choosing safety and action

| If removing it… | Use |
|---|---|
| loses nothing: the program rebuilds it by itself | `Safety.SAFE`, `Action.DELETE` |
| costs a long re-download, a reconfiguration, or could hold user work | `Safety.CAUTION`, `Action.REVIEW` |
| should be done with the program's own command | `Safety.CAUTION`, `Action.GUIDE` + `commands=` |
| is Windows' own business | `Safety.SYSTEM`, `Action.GUIDE` + `commands=` and/or `tool=` |

When unsure, choose `CAUTION`. A `SAFE` rule must be safe on every machine, not just yours.

- `Action.DELETE` on a folder empties it and keeps the folder. On a file pattern
  (`%USERPROFILE%\*.hprof`) it removes the matching files.
- `Action.REVIEW` opens the guided check. For a catalogue rule it asks about each thing
  *inside* the rule's folders (each emulator, each extension…). Give it a question in
  `QUESTIONS` at the bottom of `rules.py`, in both languages; the buttons are always
  Delete / Keep, so phrase it so that either answer makes sense ("Do you still use this
  emulator?").
- `whole=True` (with `REVIEW`) asks about each path the rule finds instead, and skips those
  under 50 MB. Use it when the paths end in `*` and each match is one thing: a program, a
  version, a virtual disk.
- `keep_newest=True` (with `whole=True`) is for folders that hold one entry per version
  (`...\versions\2.1.303`): the newest of each folder is never proposed, nor is a name that is
  not a plain version number. Do not use it when programs ask for a specific old version, as
  games do with DLSS.
- `commands` are buttons. Each is a `Command`:

  ```python
  Command(("List models", "Elenca modelli"), ("ollama", "list")),
  Command(("Remove a model…", "Rimuovi un modello…"), ("ollama", "rm", "{value}"),
          changes=True, ask=("Model name", "Nome del modello")),
  ```

  `argv` is a tuple of arguments, never a shell line: no pipes, no `&&`. `changes=True`
  if it modifies anything (the user confirms first). `admin=True` if it needs an elevated
  prompt. `ask` prompts for `{value}`, which must be a plain name; a command with `ask`
  must be `changes=True`. Prefer offering a read-only command (list, analyse) next to a
  destructive one. Never add a command that deletes user data without saying so in its
  label. When the tool can list what `{value}` may be, add `options_from=` (a read-only
  command) and `options_pattern=` (a regex with one group, tried on each output line):
  the user then ticks items in a list instead of typing, and the command runs once per
  ticked item.
- `tool` is opened on request: an executable name, a `shell:` folder or an `ms-settings:`
  URI. For a program installed in different places write the candidates separated by
  `|` (see `lmstudio`). If a program has its own way of removing things and deleting its
  folders by hand breaks it, use `Action.GUIDE` with `tool=` rather than `REVIEW`.
- `process` is the executable to close first (`"chrome.exe"`, or `"a.exe|b.exe"`). If one is
  running, the UI warns before cleaning or opening the guided check.
- A wildcard never matches through a junction or symlink (`Rule.resolve` drops those
  matches), so `%LOCALAPPDATA%\*\...` does not also walk the legacy `Dati applicazioni` /
  `Application Data` junction. For Chromium-style `User Data` folders (browsers, WebView2,
  Electron) build the paths with `_chromium(base)`: it lists only caches, never site data.
- `permanent=True` (skip the Recycle Bin) is reserved for the `temp` category.
- Never point a rule inside `C:\Windows` (other than `Temp`) or `Program Files`:
  `actions.is_protected` would refuse to delete there anyway.

## Another Windows on the scanned drive

When the scanned drive holds a Windows that is not the running one, `DELETE` and `REVIEW`
rules apply to each of its users with no extra work. `GUIDE` rules do not: their commands and
tools act on the running Windows. What only makes sense there goes in `OFFLINE_RULES`, always
`CAUTION` + `REVIEW`, without `commands` or `tool`. The advisor drops from them what the running
Windows uses on that drive. `%PROGRAMFILES%` and `%PROGRAMFILES(X86)%` are only for these rules.

The advice about the Recycle Bin depends on the scanned drive, so it is a function,
`recycle_bin(root)`, instead of an entry in `RULES`.

## The explanation

Say what the data is, what happens after removal, and what the user should do first
(“Close the browser first”). Two or three sentences, both languages.

## Checklist

- [ ] Verified on a real installation where the folder is and that the program recovers.
- [ ] A command without `changes=True` changes nothing, not even the first time it runs.
- [ ] `uv run pytest` passes (`test_catalogue_is_well_formed` checks every rule).
- [ ] Line added under *Unreleased* in `CHANGELOG.md`.
