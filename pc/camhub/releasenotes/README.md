# Release notes

Settings > What's new reads these files. Add one with every pull request that changes something
a person would notice, named `<PR number>-<a few words>.json`:

```json
{
  "pr": 86,
  "version": "next",
  "date": "2026-12-08",
  "kind": "new",
  "title": "Release notes in Settings",
  "text": "One or two plain sentences on what it does for you.",
  "where": "Settings › Updates and look"
}
```

- `kind` is `new` (a new feature), `better` (an improvement) or `fix`.
- `where` (optional) says where to find it in the app.
- Leave `version` as `"next"`. The build fills in its own version number, and after a main
  build is published the workflow writes that number back here, so the note keeps the version it
  first came out in.
- Write for the person using the app, not for developers.
