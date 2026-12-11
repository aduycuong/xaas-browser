"""XAAS Browser: a desktop agent that pairs with a `browser` connection of XAAS."""

import os

# browser-use reports anonymous usage to its makers by default; tasks here run on the person's own pages.
os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")

__version__ = "0.1.6"
