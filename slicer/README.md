# Slicer worker (placeholder)

This directory will hold the slicer worker image: a pinned OrcaSlicer CLI
running headless, processing one slice job at a time (PRD §4, F6).

Nothing is built here yet:

- **HS-08** (Docker Compose stack) adds the image and wires it into the stack.
- **HS-18** (Slicer worker) adds the job worker that drives the CLI.

Both are based on the findings of the **HS-01** spike (`spikes/orca-cli/`),
which works out how to run the OrcaSlicer CLI headless in Docker.
