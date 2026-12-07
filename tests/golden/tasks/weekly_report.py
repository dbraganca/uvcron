# /// script
# dependencies = ["httpx", "anthropic"]
#
# [tool.uvcron]
# schedule = "0 16 * * 5"
# timezone = "Europe/Lisbon"
# target = "github"
# timeout = 20
# on_failure = { issue = true }
#
# [tool.uvcron.secrets]
# SLACK_TOKEN = { help = "Slack bot token with chat:write", pattern = "^xoxb-" }
# ANTHROPIC_API_KEY = { help = "Anthropic API key" }
# ///
import os

print(len(os.environ["SLACK_TOKEN"]))
