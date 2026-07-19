import re


FULL_GIT_COMMIT = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
GITHUB_SHA1_COMMIT = re.compile(r"^[0-9a-f]{40}$")
