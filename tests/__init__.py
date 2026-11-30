"""fresh-web tests."""

import logging

# Library log records must not reach the root "last resort" handler, which prints warnings into test output
# (tests that care use assertLogs, which installs its own handler).
logging.getLogger("fresh_web").addHandler(logging.NullHandler())
