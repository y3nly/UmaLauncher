# Maintaining the public launcher

- Treat `main` and `dev` as public, including their history. Branch from `dev`
  for public changes. Never merge a private branch into a public branch, even
  if the final diff removes private files. Reimplement only reviewed shared changes.
- Keep the browser, GlobalSim race and skill simulation, Grand Live lessons,
  and base helper UI shared. Optional integrations belong behind the generic
  hooks in `runtime_extensions.py`. Do not put restricted logic, weights,
  scripts, settings or UI in shared files, even behind a disabled flag.
- A saved preset can contain unknown rows from a different build. Skip those
  rows; do not register them in the public defaults just to silence a log.
- Before publishing, inspect the outgoing commits and staged paths, including
  docs, fixtures and binaries. Run `python scripts/check_public_boundary.py`
  in the public checkout and, after packaging, run it again with
  `--archive umalauncher/dist/UmaLauncher-Global.exe`. The checks inspect
  tracked files and the built executable, not prior commits or arbitrary archives.
- Keep the GlobalSim binary and its matching source distribution together.
  Do not commit personal settings, captured packets, credentials or build output.
