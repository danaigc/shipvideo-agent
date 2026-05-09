# shipvideo-agent

ShipVideo Agent is a local Codex workflow workspace for producing short vertical videos with APIMart image/video generation, structured project folders, and reusable workflow skills.

## Repository Layout

- `agent.md`: workspace rules for video production.
- `skills/shipvideo-workflow/`: reusable Codex skill, references, and APIMart pipeline script.
- `project/<project-slug>/`: one folder per video project.

## Project Rule

All video project materials must stay under `project/<project-slug>/`. The repository root is reserved for workflow rules, reusable skills, documentation, and configuration examples.

Generated resources are intentionally excluded from GitHub, including API response records, generated image assets, video segments, audio files, edit intermediates, and final exports.
