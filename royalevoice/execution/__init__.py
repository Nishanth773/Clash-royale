"""Phase 3: execution of validated commands INSIDE the RoyaleVoice Training Simulator only.

Mode B (execution) lives here and nowhere else. Recommendation-only code
(royalevoice.integration, vision, game) never imports this package.
Execution is disabled unless the user enables it (``run --execute`` or
``"enabled": true`` in execution.json).
"""

SIMULATOR_WINDOW_TITLE = "RoyaleVoice Training Simulator"
