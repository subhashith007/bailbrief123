#!/usr/bin/env bash
# Render build step: install dependencies, then fetch the model and build the real
# judgment index so the deployed app never falls back to the 5 demo cases.
set -euo pipefail
pip install -r bailbrief-backend/BailBrief/requirements.txt
cd bailbrief-backend/BailBrief
python -m bailbrief.prepare_deploy
