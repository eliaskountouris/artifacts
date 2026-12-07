# workspace/: local artifact storage (not version controlled)

This is where the viewer keeps everything it shows: `projects/<project>/<artifact-id>/` with each artifact's
views, the user's drawings (`sketch/`), model runs, LaTeX and notes, plus `events.jsonl`, `shares.json`,
`.editor-key` (a secret) and `.trash/`.

**Everything in here except this README is gitignored, on purpose.** It is the user's personal data, it is
created on first run, and it never belongs in this repo or on GitHub.

For agents:

- Do not `git add` / commit / push anything from `workspace/`, and do not remove it from `.gitignore`.
- Do not copy artifacts into this repo (or any repo) to "save" them. They are saved the moment you write them here.
- Create and find artifacts with the CLI (`artifacts new`, `artifacts path ID`), not by hand-making folders.
- If the user wants a project's artifacts versioned with *their own code*, they opt in per project:
  `artifacts project new NAME --link <their-repo>/artifacts` (that project's folder becomes a symlink into
  their repo, and committing there is their call). Never do this unprompted.
- Elsewhere: set `ARTIFACTS_WORKSPACE=/some/dir` to keep the workspace outside this checkout.
